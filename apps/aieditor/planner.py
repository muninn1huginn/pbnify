"""Claude's plan for one run: the page as it was when asked, the instruction, the answer checked (operations.check)
and given one more try with the problems when it is refused; then the proposal and its checks.

The call goes through apps.aigen.runtime.call: paid once per key (a retried step reuses the answer), recorded as
usage of the site, under the monthly Claude budget.
"""

import hashlib
import json

from django.db.models import Sum

from apps.aigen import prompts as aigen_prompts
from apps.aigen.models import PromptPreset, PromptVersion, UsageRecord
from apps.aigen.providers import Request
from apps.aigen.runtime import call, claude_month_spend, claude_quota
from apps.builder.sanitize import AI_BODY, PAGE
from apps.cms.sources import source_for

from . import checks, operations
from .models import EditRun
from .prompts import PURPOSE

ATTEMPTS = 2
MAX_PAGE_CHARS = 150_000  # the page as Claude is shown it: larger pages are refused, not cut
MAX_TOKENS = 16_000


class BudgetExceeded(Exception):
    pass


# engine → plan(run) -> run: "content" here, others registered by their apps (AppConfig.ready)
PLANNERS: dict = {}


def register_planner(engine: str, planner) -> None:
    PLANNERS[engine] = planner


def prompt_version(purpose: str = PURPOSE) -> PromptVersion:
    preset = PromptPreset.objects.filter(purpose=purpose, is_active=True).first()
    version = preset.published() if preset else None
    if version is None:
        raise ValueError(f"No published prompt for {purpose}: AI prompts")
    return version


def usd_of(run: EditRun):
    """What the run's calls cost so far (every attempt)."""
    return UsageRecord.objects.filter(idempotency_key__startswith=f"edit{run.pk}:").aggregate(
        s=Sum("cost_usd"))["s"] or 0  # fmt: skip


def model() -> str:
    from apps.ai.models import ClaudeAccount

    return ClaudeAccount.current().model


def check_budget() -> None:
    quota = claude_quota()
    if quota is not None and claude_month_spend() >= quota:
        raise BudgetExceeded(f"The monthly Claude budget (${quota}) is used up: raise it in Costs")


def shown(run: EditRun, fields: tuple[str, ...]) -> tuple[operations.Page, str]:
    page = operations.page_of(run.base, fields)
    text = json.dumps(page.shown(), ensure_ascii=False, indent=1)
    if len(text) > MAX_PAGE_CHARS:
        raise ValueError(
            f"The page is too large to edit with AI ({len(text):,} characters; at most {MAX_PAGE_CHARS:,})"
        )
    return page, text


def plan(run: EditRun) -> EditRun:
    """The run planned: proposed (with its checks), clarify (Claude asks), or failed (with the reason)."""
    check_budget()
    source = source_for(run.site)
    policy = AI_BODY if source.capabilities.kind == "ai" else PAGE
    page, page_text = shown(run, source.capabilities.fields)
    version = prompt_version()
    run.prompt_version, run.model = version, model()
    note = ""
    checked = operations.Checked()
    for attempt in range(1, ATTEMPTS + 1):
        vals = {"site": run.site.domain.name, "path": run.path, "instruction": run.prompt + note, "page": page_text}
        content = hashlib.sha256(json.dumps([version.pk, run.base_hash, vals["instruction"]]).encode()).hexdigest()
        req = Request(kind=PURPOSE, model=run.model, system=aigen_prompts.fill(version.system, vals),
                      prompt=aigen_prompts.fill(version.template, vals), schema=operations.SCHEMA,
                      max_tokens=MAX_TOKENS, context={"instruction": run.prompt, "page": page.shown()})  # fmt: skip
        answer = call(None, req, key=f"edit{run.pk}:{content[:32]}:a{attempt}", step=PURPOSE, site=run.site)
        checked = operations.check(answer, page, policy)
        if not checked.problems:
            break
        note = ("\n\nYour previous plan was refused, nothing of it was applied. Fix these and answer again:\n- "
                + "\n- ".join(checked.problems[:10]))  # fmt: skip
    run.usd = usd_of(run)
    run.plan = {"schema_version": operations.SCHEMA_VERSION, "summary": checked.summary,
                "operations": checked.operations, "warnings": checked.warnings,
                "clarification": checked.clarification}  # fmt: skip
    if checked.problems:
        run.status, run.error = (
            EditRun.Status.FAILED,
            "Claude's plan was refused twice: " + "; ".join(checked.problems[:5]),
        )
    elif not checked.operations:
        run.status = EditRun.Status.CLARIFY
        run.error = checked.clarification or "Claude found nothing to change for this request"
    else:
        proposed = operations.apply(page, checked.operations)
        run.proposed, run.checks = checks.gate(run.base, proposed, normalize=source.normalized, prompt=run.prompt,
                                               ai_warnings=checked.warnings)  # fmt: skip
        if not run.blockers:  # what the build would do with it: a proposal that cannot reach the page is not one
            run.checks += [{"level": "blocker", "message": m} for m in source.build_problems(run.path, run.proposed)]
        run.changes = operations.diff(page, checked.operations)
        run.status, run.error = EditRun.Status.PROPOSED, ""
    return run


def fake_answer(ctx: dict) -> dict:
    """The fake provider's plan (tests, the test stand), from the instruction's words: "title" sets the title,
    "move" puts the last block first, "delete" takes the last block out, "ask" asks back, anything else rewrites
    the first paragraph."""
    instruction = (ctx.get("instruction") or "").lower()
    blocks = (ctx.get("page") or {}).get("blocks") or []
    plan = {"summary": "Fake edit", "operations": [], "warnings": [], "clarification": ""}
    if "ask" in instruction:
        plan["clarification"] = "Which block do you mean?"
    elif "title" in instruction:
        plan["operations"] = [{"op": "set_title", "value": "Edited title"}]
    elif "move" in instruction and len(blocks) > 1:
        plan["operations"] = [{"op": "move_block", "block": blocks[-1]["id"], "before": "start"}]
    elif "delete" in instruction and blocks:
        plan["operations"] = [{"op": "delete_block", "block": blocks[-1]["id"]}]
    elif "script" in instruction and blocks:
        plan["operations"] = [{"op": "replace_block", "block": blocks[0]["id"], "html": "<script>alert(1)</script>"}]
    elif "unknown" in instruction:
        plan["operations"] = [{"op": "run_shell", "value": "rm -rf /"}]
    else:
        done = "<p>Rewritten by AI.</p>"  # a page edited before: the next paragraph, so a repeat still changes it
        first = next((b for b in blocks if b["html"].lstrip().startswith("<p") and b["html"] != done),
                     blocks[0] if blocks else None)  # fmt: skip
        if first is not None:
            plan["operations"] = [{"op": "replace_block", "block": first["id"], "html": done}]
    return plan


register_planner("content", plan)
