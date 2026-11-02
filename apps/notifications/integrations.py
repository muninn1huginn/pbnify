"""The Job engine's outcomes as events (core.signals.job_finished): the one integration that is a receiver, because
the engine sits below every app. Every other module calls events.emit()/resolve() where its own decision is made.

A failure is an incident per job type and object, so retries of the same work are one notification and the next
success of that work closes it.
"""

from django.db.models import Q
from django.dispatch import receiver

from apps.core.models import Job
from apps.core.signals import job_finished

from . import catalog
from .events import emit, resolve
from .models import NotificationEvent

DEPLOY_JOBS = {"launch_site", "redeploy_site", "move_site", "change_dns", "prepare_server"}
# Each puts the whole site out: one that works ends a failure of any of them on the same site.
SITE_DEPLOYS = {"launch_site", "redeploy_site", "move_site"}
# Modules that report their runs' outcomes themselves (GenerationRun.transition, Placement.set_status).
OWN_EVENTS = ("aigen_", "link_placement_")
# Outcome events per job type: (on failure, on success or "")
OUTCOMES = {**{t: ("deploy.failed", "deploy.succeeded") for t in DEPLOY_JOBS},
            "wayback_restore": ("wayback.failed", "wayback.restored"),
            "wayback_analyze": ("wayback.failed", "")}  # fmt: skip


def incident_key(job: Job) -> str:
    return f"job:{job.job_type}:{job.content_type_id}:{job.object_id}"


def _awaits_review(job: Job) -> bool:
    """A Wayback restore stopped by its quality gate: wayback.needs_review already said so, not a failure."""
    from apps.wayback.models import WaybackSnapshotPlan

    return job.job_type.startswith("wayback") and WaybackSnapshotPlan.objects.filter(
        site_id=job.object_id, review_status=WaybackSnapshotPlan.Review.NEEDS_REVIEW).exists()  # fmt: skip


def _told_by_module(job: Job) -> bool:
    """A failure the module already reported with its own event (publishing.failed, interlinking.run_failed,
    redirects.deploy_failed): a "Job failed" would say it twice, and on a post or a run, which no later job of the
    same object follows, it would stay open for ever. A failure the module did not see (a wait that ran out of
    retries) is still a "Job failed"."""
    if job.job_type == "publishing_write":
        from apps.publishing.models import Post

        return Post.objects.filter(pk=job.object_id).filter(
            Q(status=Post.Status.FAILED) | ~Q(plan__stalled="")).exists()  # fmt: skip
    if job.job_type == "internal_linking":
        from apps.interlinking.models import LinkRun

        return LinkRun.objects.filter(pk=job.object_id, status=LinkRun.Status.FAILED).exists()
    if job.job_type == "redirects_deploy":
        return NotificationEvent.objects.filter(
            deduplication_key=f"redirects.deploy:site:{job.object_id}", is_incident=True, resolved_at__isnull=True,
            last_seen_at__gte=job.created_at).exists()  # fmt: skip
    return False


@receiver(job_finished, dispatch_uid="notifications.job_finished")
def on_job_finished(sender, job: Job, **kwargs):
    if job.job_type.startswith(OWN_EVENTS):
        return
    failed, succeeded = OUTCOMES.get(job.job_type, ("jobs.failed", ""))
    key = incident_key(job)
    meta = {"job": job.pk, "job_type": job.job_type}
    if job.status == Job.Status.FAILED:
        if _awaits_review(job) or _told_by_module(job):
            return
        emit(failed, obj=job, dedup_key=key, metadata=meta,
             title=f"{catalog.get(failed).label}: {job.job_type} · {job.object_repr}",
             message=job.error[:1500])  # fmt: skip
    elif job.status == Job.Status.SUCCEEDED:
        recovered = resolve(failed, dedup_key=key, metadata=meta)
        if job.job_type in SITE_DEPLOYS:  # a launch after a failed redeploy: the site is out, the failure is over
            for other in sorted(SITE_DEPLOYS - {job.job_type}):
                other_key = f"job:{other}:{job.content_type_id}:{job.object_id}"
                recovered = resolve(failed, dedup_key=other_key, metadata=meta) or recovered
        if succeeded and recovered is None:  # a recovery already says it worked
            emit(succeeded, obj=job, metadata=meta,
                 title=f"{catalog.get(succeeded).label}: {job.job_type} · {job.object_repr}")  # fmt: skip
