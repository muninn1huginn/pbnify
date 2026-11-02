"""The "internal_linking" job of a LinkRun (queue "generation").

1. wait  a run that changes pages waits while the site is being changed (a deploy, a placement's publish:
         linkplacement.donors.busy_job): a page is not edited under a build that is reading it;
2. run   by the run's kind:
           analyze   scan the live release, report
           suggest   scan, report, propose
           auto      scan, report, propose, approve the safe proposals, apply them, publish as the settings say
           apply     apply the approved proposals (all, or the ones asked), publish as the settings say
           rollback  take a run's links out again, publish as the settings say

The run stops at its next page when its job is cancelled. A failure leaves every page saved so far as saved (each
one is a revision of its own, and the run can be rolled back) and is said in a notification.
"""

from django.utils import timezone

from apps.core.jobs import StepContext, StepRetry, register_pipeline
from apps.core.models import Job
from apps.notifications.events import emit

from . import engine, services
from .models import InterlinkSettings, LinkRun, LinkSuggestion

K = LinkRun.Kind
S = LinkSuggestion.Status
CHANGES = (K.AUTO, K.APPLY, K.ROLLBACK)


class Cancelled(Exception):
    pass


def _run(ctx: StepContext) -> LinkRun:
    return LinkRun.objects.select_related("site__domain", "started_by").get(pk=ctx.job.object_id)


def _heartbeat(ctx: StepContext):
    def beat():
        ctx.heartbeat()
        if Job.objects.filter(pk=ctx.job.pk, status=Job.Status.CANCELLED).exists():
            raise Cancelled("the run was cancelled")

    return beat


def wait(ctx: StepContext):
    run = _run(ctx)
    if run.kind not in CHANGES:
        return {}
    from apps.linkplacement.donors import busy_job

    if busy := busy_job(run.site):
        raise StepRetry(f"waiting for job #{busy.pk} ({busy.job_type}) on {run.site}", countdown=30)
    return {}


def _changed(result: dict) -> list[str]:
    return [p["path"] for p in result.get("pages", []) if p.get("revision") is not None and not p.get("error")]


def run_step(ctx: StepContext):
    run = _run(ctx)
    site, user, beat = run.site, run.started_by, _heartbeat(ctx)
    try:
        result = {}
        if run.kind in (K.ANALYZE, K.SUGGEST, K.AUTO):
            release, analysis = engine.analyze(site, run, full=bool(ctx.job.params.get("full")), heartbeat=beat)
            ctx.log(f"{analysis.stats['pages']} page(s), {analysis.stats['links']} link(s), "
                    f"{len(analysis.issues)} issue(s)")  # fmt: skip
            if run.kind != K.ANALYZE:
                beat()
                made = engine.plan(site, run, release, analysis)
                ctx.log(f"{len(made)} proposal(s)")
                result["proposed"] = len(made)
                if run.kind == K.AUTO:
                    cfg = InterlinkSettings.of(site)
                    safe = [s for s in made if s.score >= cfg.auto_min_score and not s.warnings]
                    if not run.dry_run:
                        services.decide(safe, "approve", None)
                    beat()
                    result.update(engine.apply(site, run, safe, user, dry_run=run.dry_run))
        elif run.kind == K.APPLY:
            chosen = LinkSuggestion.objects.filter(site=site, status=S.APPROVED).order_by("source_path", "pk")
            if ids := ctx.job.params.get("ids"):
                chosen = chosen.filter(pk__in=ids)
            result.update(engine.apply(site, run, list(chosen), user, dry_run=run.dry_run))
        elif run.kind == K.ROLLBACK:
            result.update(_rollback(site, run, ctx.job.params, user))
        if run.kind in CHANGES and not run.dry_run:
            beat()
            result["publish"] = engine.publish(site, _changed(result), user)
        run.refresh_from_db()
        run.result = {**run.result, **result}
        run.status, run.finished_at = LinkRun.Status.DONE, timezone.now()
        run.save(update_fields=["result", "status", "finished_at", "updated_at"])
        return {"run": run.pk, **{k: v for k, v in result.items() if k != "pages"}}
    except Exception as exc:
        services.unmark(run)
        status = LinkRun.Status.CANCELLED if isinstance(exc, Cancelled) else LinkRun.Status.FAILED
        LinkRun.objects.filter(pk=run.pk).update(status=status, error=str(exc)[:2000],
                                                 finished_at=timezone.now())  # fmt: skip
        if not isinstance(exc, Cancelled):
            emit("interlinking.run_failed", obj=site, title=f"{site}: internal linking run failed",
                 message=f"{run.get_kind_display()} #{run.pk}: {exc}"[:1000],
                 dedup_key=f"interlinking.run:site:{site.pk}", target_url="/internal-linking")  # fmt: skip
        raise


def _rollback(site, run: LinkRun, params: dict, user) -> dict:
    """A run's links out (`rolled_back`), or the ones asked (params ids); with params delete, those taken out are
    deleted after."""
    if run.rolled_back_id:
        chosen, why = (
            LinkSuggestion.objects.filter(applied_run=run.rolled_back_id),
            f"internal links of run #{run.rolled_back_id} taken out",
        )
    else:
        chosen, why = (
            LinkSuggestion.objects.filter(site=site, pk__in=params.get("ids") or []),
            "internal links taken out",
        )
    result = engine.rollback(site, run, list(chosen.filter(status=S.APPLIED)), user, why=why)
    if params.get("delete"):
        result["deleted"] = LinkSuggestion.objects.filter(pk__in=result["rolled_back_ids"]).delete()[0]
    services.unmark(run)  # what could not be taken out shows again
    return result


@register_pipeline(services.JOB)
def steps():
    return [("wait", wait), ("run", run_step)]
