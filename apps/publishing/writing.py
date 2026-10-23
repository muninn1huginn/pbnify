"""The requests to Claude for a plan: topics (and the section's names), and an article. Through the AI
Generator's provider and ledger (apps.aigen.runtime.call): the platform's key and model, the shared rate limit,
the monthly Claude budget, and an answer kept under its key, so a step run again after a crash reuses what was
paid for. An article that fails its checks is asked for once more with the problems listed.
"""

from decimal import Decimal

from apps.aigen import prompts as aigen_prompts
from apps.aigen.models import PromptPreset, PromptVersion, UsageRecord
from apps.aigen.providers import Request
from apps.aigen.runtime import call, claude_month_spend, claude_quota

from . import answers, prompts, research
from .models import PublishingPlan

LINKS = "2–4"


class BudgetExceeded(Exception):
    pass


def version(purpose: str) -> PromptVersion:
    preset = PromptPreset.objects.filter(purpose=purpose, is_active=True).first()
    found = preset.published() if preset else None
    if found is None:
        raise ValueError(f"No published prompt for {purpose}: AI prompts")
    return found


def model_for(plan: PublishingPlan) -> str:
    from apps.ai.models import ClaudeAccount

    return plan.model or ClaudeAccount.current().model


def within_claude_budget() -> None:
    quota = claude_quota()
    if quota is not None and claude_month_spend() >= quota:
        raise BudgetExceeded(f"The monthly Claude budget (${quota}) is used up: raise it in Costs")


def _cost(key: str) -> Decimal:
    row = UsageRecord.objects.filter(idempotency_key=key).first()
    return row.cost_usd if row else Decimal(0)


def _lines(items, empty: str = "—") -> str:
    return "\n".join(f"- {i}" for i in items) or empty


def ask_ideas(plan: PublishingPlan, seed: str, titles: list[str], *, key: str) -> tuple[dict, Decimal]:
    within_claude_budget()
    v = version(prompts.IDEAS)
    values = {**research.context(plan), "seed": seed, "existing": _lines(titles[:80]),
              "count": research.IDEAS_PER_CALL}  # fmt: skip
    req = Request(kind=prompts.IDEAS, model=model_for(plan), system=aigen_prompts.fill(v.system, values),
                  prompt=aigen_prompts.fill(v.template, values), schema=answers.IDEAS_SCHEMA, max_tokens=2000,
                  effort="low", context={"seed": seed})  # fmt: skip
    data = call(None, req, key=key, step="publishing_ideas", site=plan.site)
    if not isinstance(data, dict) or not isinstance(data.get("topics"), list):
        raise ValueError("Claude's topics are not the JSON asked for")
    return data, _cost(key)


def ask_article(plan: PublishingPlan, brief: dict, *, key: str, notes: str = "") -> dict:
    """{"data" (cleaned), "model", "prompt_version", "cost"}. brief: keyword, serp_titles, questions, pages
    ({path: title}), existing (titles). ValueError when the second answer still fails the checks."""
    within_claude_budget()
    v = version(prompts.ARTICLE)
    ctx = {"keyword": brief["keyword"], "words": plan.words, "pages": brief["pages"]}
    problems: list[str] = []
    cost = Decimal(0)
    for attempt in (1, 2):
        extra = notes
        if problems:
            extra = (f"{notes}\nYour previous answer was rejected. Fix exactly these problems:\n- "
                     + "\n- ".join(problems))  # fmt: skip
        values = {
            **research.context(plan),
            "keyword": brief["keyword"],
            "serp_titles": _lines(brief["serp_titles"][:10]),
            "questions": _lines(brief["questions"][:8]),
            "pages": _lines(f"{path} — {title}" for path, title in brief["pages"].items()),
            "existing": _lines(brief["existing"][:80]),
            "words": plan.words,
            "links": LINKS,
            "operator_notes": extra.strip(),
        }
        req = Request(kind=prompts.ARTICLE, model=model_for(plan), system=aigen_prompts.fill(v.system, values),
                      prompt=aigen_prompts.fill(v.template, values), schema=answers.ARTICLE_SCHEMA,
                      max_tokens=8000, context=ctx)  # fmt: skip
        attempt_key = f"{key}:a{attempt}"
        data = call(None, req, key=attempt_key, step="publishing_article", site=plan.site)
        cost += _cost(attempt_key)
        problems = answers.check_article(data, ctx)
        if not problems:
            return {"data": answers.clean(data), "slug": data.get("slug") or "", "model": req.model,
                    "prompt_version": v, "cost": cost}  # fmt: skip
    raise ArticleRejected("Claude's article did not pass the checks: " + "; ".join(problems), cost)


class ArticleRejected(ValueError):
    def __init__(self, message: str, cost: Decimal):
        super().__init__(message)
        self.cost = cost
