"""A run as a Job (apps.core.jobs) on Claude's worker: one step, the plan. A transient provider error is retried a
few times with backoff; anything else fails the run with its reason. A run cancelled meanwhile keeps that status."""

from django.conf import settings

from apps.aigen.providers import ProviderError, backoff
from apps.core.jobs import StepRetry, register_pipeline
from apps.core.ratelimit import RateLimited

from .models import EditRun
from .planner import PLANNERS


def _fail(run: EditRun, error: str) -> None:
    EditRun.objects.filter(pk=run.pk, status__in=EditRun.ACTIVE).update(status=EditRun.Status.FAILED,
                                                                        error=error[:2000])  # fmt: skip


def plan_step(ctx):
    run = EditRun.objects.select_related("site__domain").get(pk=ctx.job.params["edit"])
    if run.status not in EditRun.ACTIVE:
        return {"skipped": run.status}
    EditRun.objects.filter(pk=run.pk).update(status=EditRun.Status.PLANNING)
    try:
        run = PLANNERS[run.engine](run)
    except (StepRetry, RateLimited):
        raise
    except ProviderError as exc:
        if exc.transient and ctx.step.attempts <= settings.AIGEN_MAX_RETRIES:
            raise StepRetry(str(exc), countdown=max(exc.retry_after, backoff(ctx.step.attempts))) from exc
        _fail(run, str(exc))
        raise
    except Exception as exc:
        _fail(run, str(exc))
        raise
    fields = ["status", "error", "plan", "proposed", "changes", "checks", "model", "prompt_version", "usd"]
    # a run cancelled while Claude was writing stays cancelled: what was paid for is kept in the usage
    if EditRun.objects.filter(pk=run.pk, status=EditRun.Status.PLANNING).exists():
        run.save(update_fields=[*fields, "updated_at"])
    ctx.log(f"{run.status}: {run.plan.get('summary') or run.error}")
    return {"status": run.status, "operations": len(run.plan.get("operations") or []), "usd": str(run.usd)}


@register_pipeline("site_edit")
def site_edit_steps():
    return [("plan", plan_step)]
