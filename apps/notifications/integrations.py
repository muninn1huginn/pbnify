"""The Job engine's outcomes as events (core.signals.job_finished): the one integration that is a receiver, because
the engine sits below every app. Every other module calls events.emit()/resolve() where its own decision is made.

A failure is an incident per job type and object, so retries of the same work are one notification and the next
success of that work closes it.
"""

from django.dispatch import receiver

from apps.core.models import Job
from apps.core.signals import job_finished

from . import catalog
from .events import emit, resolve

DEPLOY_JOBS = {"launch_site", "redeploy_site", "move_site", "change_dns", "prepare_server"}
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


@receiver(job_finished, dispatch_uid="notifications.job_finished")
def on_job_finished(sender, job: Job, **kwargs):
    if job.job_type.startswith(OWN_EVENTS):
        return
    failed, succeeded = OUTCOMES.get(job.job_type, ("jobs.failed", ""))
    key = incident_key(job)
    meta = {"job": job.pk, "job_type": job.job_type}
    if job.status == Job.Status.FAILED:
        if _awaits_review(job):
            return
        emit(failed, obj=job, dedup_key=key, metadata=meta,
             title=f"{catalog.get(failed).label}: {job.job_type} · {job.object_repr}",
             message=job.error[:1500])  # fmt: skip
    elif job.status == Job.Status.SUCCEEDED:
        recovered = resolve(failed, dedup_key=key, metadata=meta)
        if succeeded and recovered is None:  # a recovery already says it worked
            emit(succeeded, obj=job, metadata=meta,
                 title=f"{catalog.get(succeeded).label}: {job.job_type} · {job.object_repr}")  # fmt: skip
