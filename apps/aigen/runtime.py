"""What every AI step stands on, here and in the SEO app: what a call costs and the monthly spend, the ledger
(each call is recorded under its key with the answer, so a re-run reuses what was paid for), the guard a step
passes before a paid call (cancel, pause, budgets) and the wrapper that turns a function into a pipeline step.

It imports nothing of the AI Generator's services or of the SEO app, so both can build on it.
"""

import json
import logging
from decimal import Decimal

from django.conf import settings
from django.core.exceptions import ValidationError
from django.db import IntegrityError, transaction
from django.db.models import F
from django.utils import timezone

from apps.core.jobs import StepContext, StepRetry
from apps.core.models import AuditLog
from apps.core.ratelimit import RateLimited
from apps.costs import charges

from .models import (
    GeneratedPage,
    GenerationRun,
    PromptVersion,
    SiteRelease,
    UsageRecord,
)
from .providers import Completion, ProviderError, Request, backoff, get_provider

log = logging.getLogger(__name__)


R = GenerationRun.Status


P = GeneratedPage.Status


class Halt(Exception):
    """The run is cancelled or waits for a person: the remaining steps of this job do nothing."""


def prices(model: str) -> dict:
    table = settings.AIGEN_MODEL_PRICES
    return table.get(model) or table["default"]


def cost(model: str, input_tokens=0, output_tokens=0, cache_read=0, cache_write=0, *, batch=False) -> Decimal:
    p = prices(model)
    usd = (
        input_tokens * p["input"]
        + output_tokens * p["output"]
        + cache_read * p["cache_read"]
        + cache_write * p["cache_write"]
    ) / 1_000_000
    return Decimal(str(round(usd * (settings.AIGEN_BATCH_DISCOUNT if batch else 1), 6)))


def claude_month_spend() -> Decimal:
    return charges.spent("claude")


def claude_quota() -> Decimal | None:
    """The monthly Claude cap (Costs → budgets, bucket "claude"), if one is set."""
    return charges.limit("claude")


def call(run: GenerationRun | None, request: Request, *, key: str, step: str, page=None, batch_id="",
         site=None) -> dict | None:  # fmt: skip
    """The validated-or-not answer for this key: from the ledger if it was already paid for, else from Claude.
    `site`: whose cost a call outside a run is (a link placement's donor); a run's call is its site's."""
    done = UsageRecord.objects.filter(idempotency_key=key).first()
    if done is not None:
        return done.result
    completion = get_provider().complete_json(request)
    record(run, completion, key=key, step=step, page=page, batch_id=batch_id, site=site)
    return completion.data


def record(run, completion: Completion, *, key: str, step: str, page=None, batch_id="", site=None) -> None:
    u = completion.usage
    usd = cost(
        completion.model or run.snapshot["model"],
        u.input_tokens,
        u.output_tokens,
        u.cache_read_tokens,
        u.cache_write_tokens,
        batch=bool(batch_id),
    )
    try:
        with transaction.atomic():
            UsageRecord.objects.create(
                run=run,
                page=page,
                step=step,
                idempotency_key=key,
                model=completion.model or "",
                request_id=completion.request_id,
                batch_id=batch_id,
                input_tokens=u.input_tokens,
                output_tokens=u.output_tokens,
                cache_read_tokens=u.cache_read_tokens,
                cache_write_tokens=u.cache_write_tokens,
                cost_usd=usd,
                result=completion.data,
            )
            charges.charge("claude", step, usd, ref=f"claude:{key}", site=run.site if run is not None else site,
                           estimate=True, model=completion.model or "", tokens_in=u.input_tokens,
                           tokens_out=u.output_tokens, batch=bool(batch_id))  # fmt: skip
    except IntegrityError:
        return  # recorded by an earlier attempt of the same call
    if run is not None:
        GenerationRun.objects.filter(pk=run.pk).update(
            cost_usd=F("cost_usd") + usd,
            input_tokens=F("input_tokens") + u.input_tokens,
            output_tokens=F("output_tokens") + u.output_tokens,
            cache_read_tokens=F("cache_read_tokens") + u.cache_read_tokens,
            cache_write_tokens=F("cache_write_tokens") + u.cache_write_tokens,
            retry_count=0,
        )


def run_prompt(run, purpose: str) -> PromptVersion:
    return PromptVersion.objects.get(pk=run.snapshot["prompts"][purpose])


def common_values(snap: dict) -> dict:
    s, b = snap["spec"], snap["brand"]
    return {
        "brand_name": s["brand_name"],
        "topic": s["topic"],
        "subtopics": ", ".join(s["subtopics"]),
        "audience": s["audience"],
        "countries": ", ".join(s["countries"]),
        "primary_locale": s["primary_locale"],
        "extra_locales": ", ".join(s["extra_locales"]),
        "content_policy": s["content_policy"],
        "forbidden_claims": s["forbidden_claims"],
        "facts": json.dumps(b["facts"], ensure_ascii=False) if b["facts"] else "none",
        "contacts": json.dumps(b["contacts"], ensure_ascii=False) if b["contacts"] else "none",
        "tone": s["tone"],
        "length": s["length"],
        "operator_notes": "",
    }


def _run(ctx: StepContext) -> GenerationRun:
    return GenerationRun.objects.select_related("site__domain", "spec").get(pk=ctx.job.object_id)


def fail(run: GenerationRun, message: str) -> None:
    run.refresh_from_db()
    if run.status not in (R.FAILED, R.CANCELLED):
        GenerationRun.objects.filter(pk=run.pk).update(
            status=R.FAILED, error=message[:2000], finished_at=timezone.now()
        )


def cancel_now(run: GenerationRun) -> None:
    if run.batch_id:
        try:
            get_provider().cancel_batch(run.batch_id)
        except ProviderError as exc:
            log.warning("cancelling batch %s: %s", run.batch_id, exc)
        note = f"batch {run.batch_id} cancelled; requests it had already finished may still be billed"
        GenerationRun.objects.filter(pk=run.pk).update(batch_id="")
    else:
        note = ""
    run.pages.filter(status__in=[P.PLANNED, P.GENERATING]).update(status=P.PLANNED)
    if run.status != R.CANCELLED:
        run.transition(R.CANCELLED, error=note)


def guard(run: GenerationRun, next_cost: Decimal = Decimal(0)) -> None:
    run.refresh_from_db()
    if run.status in (R.CANCELLED, R.FAILED):
        raise Halt(run.status)
    if run.status == R.AWAITING_BLUEPRINT:
        raise Halt("waiting for the blueprint review")
    if run.status == R.AWAITING_STRUCTURE:
        raise Halt("waiting for the structure review")
    if run.cancel_requested:
        cancel_now(run)
        raise Halt("cancelled")
    if run.pause_requested:
        if run.status != R.PAUSED:
            run.transition(R.PAUSED)
        raise StepRetry("paused by an operator", countdown=settings.AIGEN_PAUSE_POLL)
    quota = claude_quota()
    if quota is not None and claude_month_spend() + next_cost > quota:
        if run.status != R.PAUSED_BUDGET:
            run.transition(
                R.PAUSED_BUDGET,
                error=f"The monthly Claude budget (${quota}) is used up; raise it in Costs or wait for the next month.",
            )
        raise StepRetry("monthly Claude budget reached", countdown=settings.AIGEN_PAUSE_POLL)
    cap = Decimal(run.snapshot["spec"]["budget_cap_usd"])
    if run.cost_usd + next_cost > cap:
        if run.status != R.PAUSED_BUDGET:
            run.transition(
                R.PAUSED_BUDGET,
                error=f"Spent ${run.cost_usd:.4f}; the next step would pass the ${cap} cap. Raise the cap to continue.",
            )
        raise StepRetry("budget cap reached", countdown=settings.AIGEN_PAUSE_POLL)


def enter_status(run: GenerationRun, status: str) -> None:
    if run.status in (R.PAUSED, R.PAUSED_BUDGET):
        run.transition(R.QUEUED)
    if run.status != status:
        run.transition(status)


def step(status: str | None):
    """Wrap a pipeline step: halts end quietly, transient provider errors retry with backoff, the rest fail."""

    def deco(fn):
        def wrapped(ctx: StepContext):
            run = _run(ctx)
            try:
                guard(run)
                if status:
                    enter_status(run, status)
                return fn(ctx, run) or {}
            except Halt as h:
                return {"halted": str(h)}
            except (StepRetry, RateLimited):
                raise
            except ProviderError as exc:
                if exc.transient:
                    GenerationRun.objects.filter(pk=run.pk).update(retry_count=F("retry_count") + 1)
                    run.refresh_from_db()
                    if run.retry_count <= settings.AIGEN_MAX_RETRIES:
                        raise StepRetry(str(exc), countdown=max(exc.retry_after, backoff(run.retry_count))) from exc
                fail(run, str(exc))
                raise
            except Exception as exc:
                fail(run, f"{fn.__name__}: {exc}")
                raise

        wrapped.__name__ = fn.__name__
        return wrapped

    return deco


def wait_for_a_slot(run: GenerationRun) -> None:
    """At most AIGEN_MAX_ACTIVE_RUNS write at once; the others wait their turn, oldest first."""
    busy = GenerationRun.objects.filter(status__in=[R.PLANNING, R.GENERATING]).exclude(pk=run.pk)
    ahead = GenerationRun.objects.filter(status=R.QUEUED, created_at__lt=run.created_at).exclude(pk=run.pk)
    if busy.count() + ahead.count() >= settings.AIGEN_MAX_ACTIVE_RUNS:
        raise StepRetry(f"queued: {busy.count()} running, {ahead.count()} ahead", countdown=settings.AIGEN_QUEUE_POLL)


def void_release(run: GenerationRun, reason: str, user=None) -> None:
    """A change after a release was built or approved: that release can no longer be deployed."""
    voided = run.releases.filter(status__in=[SiteRelease.Status.BUILT, SiteRelease.Status.APPROVED])
    if voided.exists():
        voided.update(status=SiteRelease.Status.SUPERSEDED)
        AuditLog.record(AuditLog.Kind.APPROVAL, run, actor=user, action="aigen_release_voided", reason=reason)
    run.refresh_from_db()
    if run.status in (R.AWAITING_APPROVAL, R.READY_TO_DEPLOY, R.DEPLOYED):
        run.transition(R.DRAFT_READY)


def ensure_editable(run: GenerationRun) -> None:
    if run.status in (R.CANCELLED, R.FAILED) or run.status in GenerationRun.ACTIVE:
        raise ValidationError(f"The run is {run.get_status_display().lower()}: pages cannot change now")
