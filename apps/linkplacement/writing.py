"""The request to Claude for a placement, its answer checked, and the change spec made from it.

The call goes through the AI Generator's provider and ledger (apps.aigen.runtime.call): the platform's key and
model, the shared rate limit, the monthly Claude budget, and an answer recorded under its key, so a step re-run
after a crash reuses what was already paid for. Claude only ever returns data: nothing it says reaches a page
unescaped, and nothing it says is acted on.
"""

import json
from decimal import Decimal

from django.db.models import Sum

from apps.aigen import prompts as aigen_prompts
from apps.aigen.models import PromptPreset, PromptVersion, UsageRecord
from apps.aigen.providers import Request
from apps.aigen.runtime import call, claude_month_spend, claude_quota

from . import answers, markup
from .donors import site_name, site_topic
from .models import LinkPlacementSettings, Placement
from .prompts import EDITORIAL_RULES, PAID_RULES, PURPOSE

T = Placement.Type
LABELS = {
    "sponsored": {"en": "Sponsored", "uk": "Спонсорський матеріал", "ru": "Спонсорский материал",
                  "pl": "Materiał sponsorowany", "de": "Gesponsert", "es": "Patrocinado", "fr": "Sponsorisé",
                  "it": "Sponsorizzato", "pt": "Patrocinado", "cs": "Sponzorováno"},
    "advertisement": {"en": "Advertisement", "uk": "Реклама", "ru": "Реклама", "pl": "Reklama", "de": "Anzeige",
                      "es": "Publicidad", "fr": "Publicité", "it": "Pubblicità", "pt": "Publicidade", "cs": "Reklama"},
    "partner": {"en": "Partner material", "uk": "Партнерський матеріал", "ru": "Партнёрский материал",
                "pl": "Materiał partnerski", "de": "Partnerinhalt", "es": "Contenido de socio",
                "fr": "Contenu partenaire", "it": "Contenuto partner", "pt": "Conteúdo de parceiro",
                "cs": "Partnerský obsah"},
}  # fmt: skip


class BudgetExceeded(Exception):
    pass


def site_locale(site) -> str:
    spec = getattr(site, "ai_spec", None)
    return spec.primary_locale if spec is not None else site.locale


def disclosure_label(kind: str, locale: str, cfg: LinkPlacementSettings | None = None) -> str:
    """The reader-facing label: the admin's own wording if set, else the built-in one in the site's language."""
    cfg = cfg or LinkPlacementSettings.current()
    lang = locale.split("-")[0].lower()
    own = (cfg.disclosure_labels or {}).get(kind) or {}
    return own.get(lang) or own.get("en") or LABELS[kind].get(lang) or LABELS[kind]["en"]


def prompt_version(placement: Placement) -> PromptVersion:
    purpose = PURPOSE[placement.placement_type]
    preset = PromptPreset.objects.filter(purpose=purpose, is_active=True).first()
    version = preset.published() if preset else None
    if version is None:
        raise ValueError(f"No published prompt for {purpose}: AI prompts")
    return version


def model_for(cfg: LinkPlacementSettings) -> str:
    from apps.ai.models import ClaudeAccount

    return cfg.model or ClaudeAccount.current().model


def _sections_text(sections: list[dict]) -> str:
    """Each section, then the places inside it: after one of its paragraphs (given by its start)."""
    if not sections:
        return '(no sections: the passage goes at the end of the text, section_id "end")'
    lines = []
    for s in sections:
        lines.append(f"[{s['id']}] {s['heading'] or '(before the first heading)'} ({s['words']} words): "
                     f"{s['excerpt'][:400]}")  # fmt: skip
        lines += [f"    [{s['id']}:{p['after']}] after the paragraph «{p['excerpt']}»" for p in s.get("points") or []]
    return "\n".join(lines)


def values(placement: Placement, found: dict, cfg: LinkPlacementSettings, notes: str = "") -> tuple[dict, dict]:
    """(placeholders for the prompt, context for checks and the fake provider)."""
    site, acceptor = placement.donor_site, placement.acceptor
    locale = site_locale(site)
    analysis = found.get("analysis") or {}
    label = disclosure_label(placement.disclosure_type, locale, cfg) if placement.paid else ""
    vals = {
        "placement_type": placement.placement_type,
        "site_name": site_name(site),
        "domain": site.domain.name,
        "site_topic": site_topic(site) or analysis.get("title") or "",
        "locale": locale,
        "disclosure": label,
        "link_rules": PAID_RULES.format(disclosure=label) if placement.paid else EDITORIAL_RULES,
        "disclosure_required": "true" if placement.paid else "false",
        "acceptor_name": acceptor.name,
        "acceptor_url": acceptor.target_url,
        "acceptor_topic": acceptor.topic,
        "acceptor_description": acceptor.description,
        "anchor": placement.anchor_text,
        "operator_notes": notes,
        "page_url": site.base_url + found.get("path", "/"),
        "page_title": analysis.get("title", ""),
        "page_description": analysis.get("description", ""),
        "sections": _sections_text(analysis.get("sections") or []),
        "other_pages": "\n".join(f"- {p['path']} — {p['title']}" for p in found.get("other_pages") or []) or "—",
        "existing_pages": "\n".join(f"- {p['path']} — {p['title']}" for p in found.get("other_pages") or []) or "—",
        "topic": placement.new_page_topic,
        "words": cfg.new_page_words,
    }
    ctx = {
        "placement_type": placement.placement_type,
        "anchor": placement.anchor_text,
        "url": acceptor.target_url,
        "section_ids": [s["id"] for s in analysis.get("sections") or []],
        "place_ids": markup.place_ids(analysis.get("sections") or []),
        "site_topic": vals["site_topic"],
        "acceptor_topic": acceptor.topic,
        "topic": placement.new_page_topic,
        "label": label,
        "paid": placement.paid,
    }
    return vals, ctx


def request(
    placement: Placement, found: dict, cfg: LinkPlacementSettings, notes: str = ""
) -> tuple[Request, dict, PromptVersion]:
    version = prompt_version(placement)
    vals, ctx = values(placement, found, cfg, notes)
    new = placement.placement_type == T.NEW_PAGE
    req = Request(
        kind=PURPOSE[placement.placement_type],
        model=model_for(cfg),
        system=aigen_prompts.fill(version.system, vals),
        prompt=aigen_prompts.fill(version.template, vals),
        schema=answers.NEW_PAGE_SCHEMA if new else answers.INSERT_SCHEMA,
        max_tokens=12000 if new else 3000,
        context=ctx,
    )
    return req, ctx, version


def check(placement: Placement, data: dict | None, ctx: dict) -> list[str]:
    if not isinstance(data, dict):
        return ["the answer is not the JSON asked for"]
    if placement.placement_type == T.NEW_PAGE:
        return answers.check_new_page(data, ctx)
    return answers.check_insert(data, ctx)


def ask(placement: Placement, found: dict, *, key: str, notes: str = "") -> dict:
    """Claude's checked answer: asked once more with the problems listed if the first answer has any.
    {"data", "model", "prompt_version", "ctx"}; raises ValueError if the second answer is still wrong."""
    quota = claude_quota()
    if quota is not None and claude_month_spend() >= quota:
        raise BudgetExceeded(f"The monthly Claude budget (${quota}) is used up: raise it in Costs")
    cfg = LinkPlacementSettings.current()
    problems: list[str] = []
    for attempt in (1, 2):
        extra = notes
        if problems:
            extra = f"{notes}\nYour previous answer was rejected. Fix exactly these problems:\n- " + "\n- ".join(
                problems
            )
        req, ctx, version = request(placement, found, cfg, extra)
        data = call(None, req, key=f"{key}:a{attempt}", step="link_placement", site=placement.donor_site)
        problems = check(placement, data, ctx)
        if not problems:
            break
    record_cost(placement)
    if problems:
        raise ValueError("Claude's answer did not pass the checks: " + "; ".join(problems))
    return {"data": data, "model": req.model, "prompt_version": version.pk, "ctx": ctx}


def record_cost(placement: Placement) -> None:
    spent = UsageRecord.objects.filter(idempotency_key__startswith=f"lp{placement.pk}:").aggregate(s=Sum("cost_usd"))
    Placement.objects.filter(pk=placement.pk).update(cost_usd=spent["s"] or Decimal(0))


def change_from(placement: Placement, found: dict, data: dict, ctx: dict, cfg: LinkPlacementSettings) -> dict:
    """The change spec of a checked answer (see PlacementRevision)."""
    common = {"anchor": placement.anchor_text, "url": placement.acceptor.target_url,
              "rel": cfg.link_rel if placement.paid else "", "label": ctx["label"]}  # fmt: skip
    if placement.placement_type == T.NEW_PAGE:
        if placement.new_page_path:  # the address the operator asked for (checked free when the placement was made)
            path = placement.new_page_path
        else:
            path = f"/{answers.clean_slug(data['slug'], data['title'], set(found.get('taken') or []))}/"
        return {
            "kind": "new_page",
            **common,
            "path": path,
            "title": data["title"].strip(),
            "meta_description": data["meta_description"].strip(),
            "nav_label": (data["nav_label"].strip() or data["title"].strip())[:60],
            "nav": placement.nav_placement,
            "blocks": [
                {"type": b["type"], "level": b["level"], "text": b["text"].strip(), "items": b["items"]}
                for b in data["blocks"]
            ],  # fmt: skip
            "template_file": found["template_file"],
            "classes": {"label": found.get("label_class", "")},
        }
    chosen = markup.place_of((found.get("analysis") or {}).get("sections") or [], data["section_id"])
    return {
        "kind": "insert",
        **common,
        "file": found["file"],
        "section": chosen,
        "text": data["suggested_text"].strip(),
        "classes": {"p": (found.get("classes") or {}).get(chosen["id"], ""), "label": found.get("label_class", "")},
    }


def edited_change(placement: Placement, base_change: dict, fields: dict) -> dict:
    """An operator's edit of the current change: the text and the place, or the new page's parts. Checked like
    Claude's answer (ValueError with the problems)."""
    change = json.loads(json.dumps(base_change))
    ctx = {
        "placement_type": placement.placement_type,
        "anchor": placement.anchor_text,
        "url": change["url"],
        "section_ids": fields.get("section_ids") or [],
        "label": change["label"],
        "paid": placement.paid,
    }
    if change["kind"] == "insert":
        if "text" in fields:
            change["text"] = str(fields["text"]).strip()
        if fields.get("section"):
            change["section"] = {"id": str(fields["section"].get("id", "end")),
                                 "heading": str(fields["section"].get("heading", ""))}  # fmt: skip
            if isinstance(fields["section"].get("after"), int):
                change["section"]["after"] = fields["section"]["after"]
        data = {"placement_type": placement.placement_type, "anchor_text": placement.anchor_text,
                "target_url": change["url"], "disclosure_required": placement.paid, "fits": True,
                "suggested_text": change["text"], "section_id": change["section"]["id"]}  # fmt: skip
        ctx["section_ids"] = ctx["section_ids"] or [change["section"]["id"]]
        problems = answers.check_insert(data, ctx)
    else:
        for name in ("title", "meta_description", "nav_label"):
            if name in fields:
                change[name] = str(fields[name]).strip()
        if "blocks" in fields:
            change["blocks"] = [
                {
                    "type": b.get("type", "paragraph"),
                    "level": int(b.get("level") or 0),
                    "text": str(b.get("text", "")).strip(),
                    "items": [str(i) for i in b.get("items") or []],
                }
                for b in fields["blocks"]
            ]
        if fields.get("nav") in Placement.Nav.values:
            change["nav"] = fields["nav"]
        data = {"placement_type": placement.placement_type, "anchor_text": placement.anchor_text,
                "target_url": change["url"], "disclosure_required": placement.paid, "title": change["title"],
                "meta_description": change["meta_description"], "blocks": change["blocks"]}  # fmt: skip
        problems = answers.check_new_page(data, ctx)
    if problems:
        raise ValueError("; ".join(problems))
    return change
