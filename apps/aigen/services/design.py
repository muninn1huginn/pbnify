"""The site's design: from the operator's description and header buttons, Claude picks the tokens, writes its own
CSS and says what it could not do. Done once with the plan, and again on request: only the design changes.
"""

from django.core.exceptions import ValidationError
from django.db.models import Max

from apps.core.models import AuditLog
from apps.seo.models import SiteResearch

from .. import prompts
from ..builder import button_classes
from ..models import (
    GenerationRun,
    GenerationSpec,
    LookAdaptation,
)
from ..providers import Request
from ..runtime import R, call, common_values, cost, ensure_editable, guard, run_prompt, void_release
from ..validation import (
    design_schema,
    validate_design,
)
from .release import build_preview
from .runs import published_prompts


def adapt_design(run: GenerationRun, *, again: bool = False, user=None) -> dict:
    """With the operator's design instructions, Claude designs the site: tokens, its own CSS for whatever they do
    not cover, header buttons, and a list of what it could not do. Without instructions the site keeps its Look.
    again=True designs anew (the spec's current instructions and the published prompt) and voids the release."""
    spec = run.snapshot["spec"]
    if again:
        current = GenerationSpec.objects.get(site=run.site)
        spec = {**spec, "design_brief": current.design_brief, "header_buttons": current.header_buttons}
    buttons = operator_buttons(spec.get("header_buttons"))
    brief = (spec.get("design_brief") or "").strip()
    if buttons:  # set by the operator: Claude styles them and never invents a link
        fixed = "; ".join(f"{b['label']} → {b['href']} ({b['variant']})" for b in buttons)
        brief = f"{brief or 'A clean design that suits the topic.'}\nHeader buttons (already set; style them): {fixed}"
    if not brief or (run.look_adaptations.exists() and not again):
        return {}
    guard(run, next_cost=cost(run.snapshot["model"], 3000, 4000))
    version = published_prompts()["design"] if again else run_prompt(run, "design")
    revision = (run.look_adaptations.aggregate(n=Max("revision"))["n"] or 0) + 1
    req = Request(
        kind="design",
        model=run.snapshot["model"],
        system=version.system,
        prompt=prompts.fill(
            version.template,
            {
                **common_values({**run.snapshot, "spec": spec}),
                "design_brief": brief,
                "classes": design_classes(run.snapshot["look_seed"]),
                "serp": serp_brief(run),
            },
        ),
        schema=design_schema(),
        max_tokens=8000,
        effort="low",
    )
    data = call(run, req, key=f"run{run.pk}:design:{revision - 1}", step="design") or {}
    design, problems, not_done = validate_design(data)
    design.pop("header_buttons", None)
    if buttons:
        design["header_buttons"] = buttons
    LookAdaptation.objects.create(run=run, revision=revision, tokens=design, problems=problems, not_done=not_done)
    if again:
        void_release(run, "design changed", user)
        AuditLog.record(AuditLog.Kind.CONFIG, run, actor=user, action="aigen_redesign", revision=revision)
    return {"design_tokens": design, "design_rejected": problems, "design_not_done": not_done}


def operator_buttons(items) -> list[dict]:
    """The operator's header buttons as the builder takes them: the first one is the main action."""
    return [
        {"label": str(b["label"]).strip(), "href": str(b["href"]).strip(), "variant": "secondary" if i else "primary"}
        for i, b in enumerate(items or [])
    ]


def redesign(run: GenerationRun, user) -> dict:
    """The design again from the site's current design settings: only the design, the pages stay. A preview is
    built right away when the draft is ready, so the operator sees the result."""
    ensure_editable(run)
    spec = GenerationSpec.objects.get(site=run.site)
    if not (spec.design_brief or "").strip() and not spec.header_buttons:
        raise ValidationError("Describe the design or add header buttons first")
    out = adapt_design(run, again=True, user=user)
    run.refresh_from_db()
    if run.status == R.DRAFT_READY:
        try:
            out["preview"] = build_preview(run, user).pk
        except ValidationError as exc:
            out["preview_error"] = exc.messages[0]
    return out


def design_classes(seed: str) -> str:
    """The site's own class names (they differ per site), for Claude's CSS to target."""
    from apps.builder.look import Look

    look = Look.from_seed(seed) if seed else Look.neutral()
    actions, button = button_classes(seed)
    roles = {**look.cls, "header buttons (wrapper)": actions, "header button": button}
    return "; ".join(f"{role}: .{name}" for role, name in roles.items()) + (
        f"; a button also has .{button}-primary or .{button}-secondary"
    )


def serp_brief(run: GenerationRun) -> str:
    """The top of the search results for the site's keywords: what the operator may want the design to match."""

    research = SiteResearch.objects.filter(spec__site=run.site).first()
    rows = [r for r in (research.serp if research else []) if r.get("domain")][:10]
    return "\n".join(f"- {r['domain']}: {r.get('title') or ''}" for r in rows)
