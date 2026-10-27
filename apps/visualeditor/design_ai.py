"""The assistant on the design system of an AI site: its design tokens (colours, fonts, radius, widths, the spacing
scale, shadows, the header's, cards' and footer's layouts) changed as the operator asks, for every page at once. A run
of the AI Editor (EditRun, engine "design": its budget, usage, idempotency, job and audit) on the tokens as the site
shows them; Claude answers only the tokens to change, checked as the operator's own change is (allowlisted names and
values, headings readable on the background), one more try with the problems. The proposal is never the site's on its
own: applied, it is the design's next revision (set_design), and the site's release is approved again.

    start(site, prompt, user, key)   a run on the design as it is now
    apply(run, user)                 the proposal as the design's next revision (refused when it changed since)
"""

import hashlib
import json

from django.core.exceptions import ValidationError
from django.utils import timezone

from apps.aieditor import services as runs
from apps.aieditor.models import EditRun
from apps.aieditor.planner import ATTEMPTS, check_budget, model, prompt_version, usd_of
from apps.aigen import prompts as aigen_prompts
from apps.aigen.providers import Request
from apps.aigen.runtime import call
from apps.core.models import AuditLog

from . import services

ENGINE = "design"
PURPOSE = "design_edit"
MAX_TOKENS = 2_000

SYSTEM = """You change the design system of a website as its operator asks: its design tokens, which every page \
follows at once (colours, fonts, corner radius, the container's width, text size, line height, heading weight, the \
spacing scale's unit, the depth of shadows, and the layouts of the header, the home page, the cards and the footer).

You answer only the tokens to change, each with a value it takes (the schema lists them); a token you leave out stays \
as it is. Never anything else: no CSS, no page's text, no images.

Rules:
- Do what the instruction asks and nothing else.
- Headings (primary_color) must stay readable on the background (contrast 4.5:1 or more); so must the text.
- Fonts are the keys the schema lists (serif-…, sans-…), not font names.
- When the instruction cannot be done with these tokens (a page's content, one block's look, images, new elements), \
change nothing and say in clarification what is needed (one block's or one page's look is the Visual Editor's \
assistant on that block or page), in the operator's language.
- summary: one sentence in the operator's language saying what changes. warnings: what to check in the preview."""

TEMPLATE = """Site: {site}
Instruction: {instruction}

Its design tokens now (each as the site shows it; "set" are the ones its design sets, the rest are its look's own):
{tokens}

What each may be:
{choices}"""

DEFAULTS = {PURPOSE: ("design-edit", "Visual Editor: the design system (the site's tokens) changed as the operator "
                      "asks", SYSTEM, TEMPLATE)}  # fmt: skip


def schema() -> dict:
    from apps.aigen.validation import tokens_schema

    changes = {**tokens_schema(), "required": []}  # only those to change
    return {
        "type": "object",
        "properties": {"summary": {"type": "string"}, "changes": changes,
                       "warnings": {"type": "array", "items": {"type": "string"}},
                       "clarification": {"type": "string"}},
        "required": ["summary", "changes", "warnings", "clarification"],
        "additionalProperties": False,
    }  # fmt: skip


def start(site, prompt: str, user, *, key: str = "") -> EditRun:
    from apps.aigen.runtime import ensure_editable

    ensure_editable(services.source(site).run)
    prompt, key = runs.checked_prompt(prompt), (key or "")[:64]
    if same := runs.repeated(site, user, key):
        return same
    d = services.design(site)
    base = {"shown": d["shown"], "set": d["set"], "tokens": d["tokens"]}
    return runs.create_run(site, "/", prompt, user, key=key, base=base, base_revision=d["revision"],
                           source_kind="ai", engine=ENGINE, scope={"level": "design"})  # fmt: skip


def check(run: EditRun, changes) -> tuple[dict, list[str]]:
    """The changes that differ from what the site shows, and what is wrong with them on the design as it was."""
    from apps.aigen.validation import TOKENS

    if not isinstance(changes, dict):
        return {}, ["changes: an object of tokens"]
    unknown = sorted(set(changes) - set(TOKENS))
    if unknown:
        return {}, [f"{name}: not a design token" for name in unknown]
    shown = run.base["shown"]
    changes = {k: v for k, v in services.merged_tokens({}, changes).items() if v != shown.get(k)}
    return changes, services.design_problems(run.site, services.merged_tokens(run.base["set"], changes))


def plan(run: EditRun) -> EditRun:
    """The run planned: the tokens to change (checked), a question back, or failed with the reason."""
    check_budget()
    version = prompt_version(PURPOSE)
    run.prompt_version, run.model = version, model()
    note, changes, problems, answer = "", {}, [], {}
    tokens = json.dumps({"shown": run.base["shown"], "set": run.base["set"]}, ensure_ascii=False, default=str)
    choices = "\n".join(f"- {t['name']}: {'#rrggbb' if t['kind'] == 'color' else ', '.join(map(str, t['choices']))}"
                        for t in run.base["tokens"])  # fmt: skip
    for attempt in range(1, ATTEMPTS + 1):
        vals = {"site": run.site.domain.name, "instruction": run.prompt + note, "tokens": tokens, "choices": choices}
        content = hashlib.sha256(json.dumps([version.pk, run.base_hash, vals["instruction"]]).encode()).hexdigest()
        req = Request(kind=PURPOSE, model=run.model, system=aigen_prompts.fill(version.system, vals),
                      prompt=aigen_prompts.fill(version.template, vals), schema=schema(), max_tokens=MAX_TOKENS,
                      context={"instruction": run.prompt, "shown": run.base["shown"]})  # fmt: skip
        answer = call(None, req, key=f"edit{run.pk}:{content[:32]}:a{attempt}", step=PURPOSE, site=run.site)
        changes, problems = check(run, answer.get("changes"))
        if not problems:
            break
        note = ("\n\nYour previous answer was refused, nothing of it was kept. Fix these and answer again:\n- "
                + "\n- ".join(problems[:10]))  # fmt: skip
    run.usd = usd_of(run)
    run.plan = {"summary": answer.get("summary", ""), "warnings": answer.get("warnings") or [],
                "clarification": answer.get("clarification", ""), "operations": []}  # fmt: skip
    if problems:
        run.status, run.error = EditRun.Status.FAILED, "Claude's design was refused twice: " + "; ".join(problems[:5])
    elif not changes:
        run.status = EditRun.Status.CLARIFY
        run.error = answer.get("clarification") or "Claude changed nothing for this request"
    else:
        run.proposed = {"changes": changes}
        run.changes = [{"kind": "token", "name": k, "before": run.base["shown"].get(k), "after": v}
                       for k, v in sorted(changes.items())]  # fmt: skip
        run.checks = [{"level": "warning", "message": w} for w in run.plan["warnings"]]
        run.status, run.error = EditRun.Status.PROPOSED, ""
    return run


def apply(run: EditRun, user) -> dict:
    """The proposal as the design's next revision: on the design it was asked on (one changed since: asked again)."""
    if run.engine != ENGINE or run.status != EditRun.Status.PROPOSED:
        raise ValidationError("Only a proposal of the site's design is applied")
    try:
        state = services.set_design(run.site, run.proposed["changes"], user, base=run.base_revision)
    except ValidationError as exc:
        if "reload" in str(exc):
            EditRun.objects.filter(pk=run.pk).update(status=EditRun.Status.STALE, updated_at=timezone.now())
            raise ValidationError("The design changed since this was asked: ask again on it as it is now") from exc
        raise
    EditRun.objects.filter(pk=run.pk).update(status=EditRun.Status.APPLIED, applied_by=user,
                                             applied_at=timezone.now(), applied_revision=state["revision"],
                                             updated_at=timezone.now())  # fmt: skip
    AuditLog.record(AuditLog.Kind.CONFIG, run.site, actor=user, action="visual_design_ai_applied", run=run.pk)
    return state


def fake_answer(ctx: dict) -> dict:
    """The fake provider's answer (tests, the test stand): "ask" asks back, "pale" answers headings unreadable on
    the background (refused), "css" a token there is none of (refused); anything else rounds the corners more and
    makes the shadows soft."""
    instruction = (ctx.get("instruction") or "").lower()
    out = {"summary": "", "changes": {}, "warnings": [], "clarification": ""}
    if "ask" in instruction:
        return {**out, "clarification": "Which colour do you mean?"}
    if "pale" in instruction:
        return {
            **out,
            "summary": "Pale headings",
            "changes": {"primary_color": "#f4f4f4", "background_color": "#ffffff"},
        }
    if "css" in instruction:
        return {**out, "summary": "Own CSS", "changes": {"custom_css": "body{color:red}"}}
    radius = 14 if (ctx.get("shown") or {}).get("radius") != 14 else 10
    return {
        **out,
        "summary": "Rounder corners, softer shadows",
        "changes": {"radius": radius, "shadow": "soft"},
        "warnings": ["Check the cards on the home page"],
    }
