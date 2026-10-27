"""Claude's plan for one Visual Editor run (EditRun, engine "visual"): the editor's document as it was when asked,
within its scope; the answer checked (contract.check) and given one more try with the problems when it is refused;
then the proposal checked the way a save would check it, and the AI Editor's quality gates on its text.

The call, the budget, the usage and the job are the AI Editor's (apps.aieditor.planner, pipeline): the same runs.
"""

import hashlib
import json

from django.core.exceptions import ValidationError

from apps.aieditor import checks
from apps.aieditor.models import EditRun
from apps.aieditor.planner import ATTEMPTS, MAX_PAGE_CHARS, MAX_TOKENS, check_budget, model, prompt_version, usd_of
from apps.aigen import prompts as aigen_prompts
from apps.aigen.builder import render_blocks
from apps.aigen.providers import Request
from apps.aigen.runtime import call
from apps.aigen.validation import check_content
from apps.builder import blockstyle

from .. import components, document, services
from . import contract
from .prompts import PURPOSE


def _style_help() -> str:
    return "; ".join(f"{name} ({p[2].lower()})" for name, p in blockstyle.PROPERTIES.items()) + (
        ". Margins, paddings and gap take a length or a step of the site's spacing scale, s1 (the smallest) to s8: "
        "prefer a step, so the page keeps the site's rhythm; box_shadow none, sm, md or lg, as deep as the site's "
        "shadows are")  # fmt: skip


def shown(run: EditRun, comps: dict) -> dict:
    """The page as Claude is shown it: the document, each instance's component and what it leaves open, and which
    blocks have formatting a rewrite drops."""

    def block(b: dict) -> dict:
        out = {k: v for k, v in b.items() if k not in ("html", "items_html", "qa", "children", "component")}
        if b.get("qa"):
            out["qa"] = [{"q": x["q"], "a": x["a"]} for x in b["qa"]]
        if b.get("html") or b.get("items_html") or any(x.get("a_html") for x in b.get("qa") or []):
            out["formatted"] = True
        if "component" in b:
            comp = comps.get(b["component"]["ref"])
            opened = None if comp is None else comp.properties
            out["component"] = {"name": comp.name if comp else "?",
                                "open": [k for k in components.PROPERTIES.get(b["type"], {})
                                         if opened is None or k in opened]}  # fmt: skip
        if b.get("children"):
            out["children"] = [block(c) for c in b["children"]]
        return out

    doc = run.base
    return {"title": doc.get("title", ""), "description": doc.get("description", ""),
            "summary": doc.get("summary", ""), "blocks": [block(b) for b in doc["blocks"]],
            "site_pages": site_pages(run.site)}  # fmt: skip


SITE_PAGES = 200  # a site's pages Claude is shown, for its links: more is a list it cannot use anyway


def site_pages(site) -> list[dict]:
    """The site's pages a link may go to (archived ones are not there): path and title."""
    rows, _ = services.source(site).pages(limit=SITE_PAGES)
    return [{"path": r["path"], "title": r["title"]} for r in rows]


def scope_text(scope: dict) -> str:
    if scope["level"] == "page":
        return "page: the whole page"
    text = f"{scope['level']} {scope['target']}: that {scope['level']} only"
    if scope.get("variant"):  # one of three versions side by side: its own direction
        from .services import VARIANTS

        text += f". This is version {scope['variant']} of {len(VARIANTS)}: {VARIANTS[scope['variant'] - 1]}"
    return text


def as_text(doc: dict, look) -> dict:
    """The document as the AI Editor's gates read a page: title, description and the HTML the builder makes."""
    return {"title": doc.get("title", ""), "description": doc.get("description", ""),
            "body": render_blocks(doc["blocks"], look)}  # fmt: skip


def plan(run: EditRun) -> EditRun:
    """The run planned: proposed (with its checks), clarify (Claude asks), or failed (with the reason)."""
    check_budget()
    src = services.source(run.site)
    comps = {c.key: c for c in src.run.components.all()}
    page_text = json.dumps(shown(run, comps), ensure_ascii=False, indent=1)
    if len(page_text) > MAX_PAGE_CHARS:
        raise ValueError(f"The page is too large to edit with AI ({len(page_text):,} characters; at most "
                         f"{MAX_PAGE_CHARS:,})")  # fmt: skip
    version = prompt_version(PURPOSE)
    run.prompt_version, run.model = version, model()
    note, checked = "", contract.Checked()
    for attempt in range(1, ATTEMPTS + 1):
        vals = {"site": run.site.domain.name, "path": run.path, "scope": scope_text(run.scope),
                "instruction": run.prompt + note, "page": page_text, "properties": _style_help()}  # fmt: skip
        content = hashlib.sha256(json.dumps([version.pk, run.base_hash, vals["instruction"],
                                             vals["scope"]]).encode()).hexdigest()  # fmt: skip
        req = Request(kind=PURPOSE, model=run.model, system=aigen_prompts.fill(version.system, vals),
                      prompt=aigen_prompts.fill(version.template, vals), schema=contract.SCHEMA,
                      max_tokens=MAX_TOKENS, context={"instruction": run.prompt, "scope": run.scope,
                                                      "page": run.base})  # fmt: skip
        answer = call(None, req, key=f"edit{run.pk}:{content[:32]}:a{attempt}", step=PURPOSE, site=run.site)
        ctx = contract.Context(scope=run.scope, properties={k: c.properties for k, c in comps.items()},
                               seed=f"{run.pk}:{attempt}")  # fmt: skip
        checked = contract.check(answer, run.base, ctx)
        if not checked.problems:
            break
        note = ("\n\nYour previous plan was refused, nothing of it was applied. Fix these and answer again:\n- "
                + "\n- ".join(checked.problems[:10]))  # fmt: skip
    run.usd = usd_of(run)
    run.plan = {"schema_version": contract.SCHEMA_VERSION, "summary": checked.summary,
                "operations": checked.operations, "warnings": checked.warnings,
                "clarification": checked.clarification}  # fmt: skip
    if checked.problems:
        run.status = EditRun.Status.FAILED
        run.error = "Claude's plan was refused twice: " + "; ".join(checked.problems[:5])
    elif not checked.operations:
        run.status = EditRun.Status.CLARIFY
        run.error = checked.clarification or "Claude found nothing to change for this request"
    else:
        run.proposed = checked.document
        run.checks = gates(run, src, checked)
        run.changes = contract.diff(run.base, run.proposed)
        run.status, run.error = EditRun.Status.PROPOSED, ""
    return run


def gates(run: EditRun, src, checked: contract.Checked) -> list[dict]:
    """What a save of the proposal would refuse (blockers), then the AI Editor's gates on its text."""
    blockers = []
    try:
        blocks = document.checked_blocks(run.proposed["blocks"])
        content = document.content_of(src._find(run.path).current_revision.content, {**run.proposed,
                                                                                     "blocks": blocks})  # fmt: skip
        blockers += check_content(content)
        components.check_refs(src.run, blocks, run.base["blocks"])
    except ValidationError as exc:
        blockers += exc.messages
    if blockers:
        return [{"level": "blocker", "message": m} for m in blockers]
    look = services._look(src)
    _, rows = checks.gate(as_text(run.base, look), as_text(run.proposed, look), normalize=lambda d: d,
                          prompt=run.prompt, ai_warnings=checked.warnings)  # fmt: skip
    return rows + [{"level": "warning", "message": n} for n in checked.notes]


def fake_answer(ctx: dict) -> dict:
    """The fake provider's plan (tests, the test stand), from the instruction's words, on the scope's block (the
    page's first text block when the scope is the page): "style" gives it a margin, "add" puts a paragraph after
    it, "remove" takes it out, "same" sets its text as it is, "title" sets the page's title, "outside" changes a
    block out of the scope, "unknown" asks for an operation there is none of, "ask" asks back; anything else
    rewrites its text."""
    instruction = (ctx.get("instruction") or "").lower()
    scope, doc = ctx.get("scope") or {}, ctx.get("page") or {}
    blocks = list(blockstyle.walk(doc.get("blocks") or []))
    target = scope.get("target") or next((b["id"] for b in blocks if b.get("type") in ("paragraph", "heading")),
                                         blocks[0]["id"] if blocks else "")  # fmt: skip
    plan = {"summary": "Fake visual edit", "operations": [], "warnings": [], "clarification": ""}
    if "ask" in instruction:
        plan["clarification"] = "Which block do you mean?"
    elif "unknown" in instruction:
        plan["operations"] = [{"op": "run_shell", "target": target}]
    elif "outside" in instruction:
        other = next((b["id"] for b in blocks if b["id"] != target), target)
        plan["operations"] = [{"op": "set_style", "target": other, "breakpoint": "base", "property": "margin_top",
                               "value": "8px"}]  # fmt: skip
    elif "style" in instruction:
        plan["operations"] = [{"op": "set_style", "target": target, "breakpoint": "base", "property": "margin_top",
                               "value": "32px"},
                              {"op": "set_style", "target": target, "breakpoint": "mobile_p",
                               "property": "margin_top", "value": "12px"}]  # fmt: skip
    elif "add" in instruction:
        sections = [b for b in doc.get("blocks") or [] if b.get("children")]
        parent = next((s["id"] for s in sections if any(c["id"] == target for c in s["children"])), None)
        plan["operations"] = [{"op": "insert_block", "block": {"type": "paragraph", "text": "Added by AI."},
                               "after": target, "ref": "new1", **({"parent": parent} if parent else {})},
                              {"op": "set_style", "target": "new1", "breakpoint": "base", "property": "margin_top",
                               "value": "16px"}]  # fmt: skip
    elif "remove" in instruction:
        plan["operations"] = [{"op": "remove_block", "target": target}]
    elif "same" in instruction:  # a plan that changes nothing a reader would see
        text = next((b.get("text") for b in blocks if b["id"] == target), "")
        plan["operations"] = [{"op": "set_fields", "target": target, "fields": {"text": text}}]
    elif "title" in instruction:
        plan["operations"] = [{"op": "set_page", "title": "Edited by AI"}]
    else:
        kind = next((b["type"] for b in blocks if b["id"] == target), "paragraph")
        text = "Rewritten by AI." if kind != "heading" else "Rewritten by AI"
        plan["operations"] = [{"op": "set_fields", "target": target, "fields": {"text": text}}]
    return plan
