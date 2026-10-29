"""Step-based job engine.

A pipeline is an ordered list of (name, callable). Each step receives a StepContext and returns a
dict stored in JobStep.output. Completed steps are never re-run, so re-running a job after a crash
resumes from the first unfinished step. Steps themselves must also be idempotent (check external
state before acting), because a worker may die after the side effect but before the DB write.
"""

import logging
import traceback
from collections.abc import Callable
from dataclasses import dataclass
from datetime import timedelta

from django.conf import settings
from django.contrib.contenttypes.models import ContentType
from django.db import models, transaction
from django.db.models import Exists, OuterRef
from django.utils import timezone

from .models import Job, JobStep
from .ratelimit import RateLimited
from .signals import job_finished

log = logging.getLogger(__name__)


class StepRetry(Exception):
    """Transient condition: the job goes to WAITING and is retried later."""

    def __init__(self, message: str, countdown: float = 60):
        super().__init__(message)
        self.countdown = countdown


@dataclass
class StepContext:
    job: Job
    step: JobStep

    def output_of(self, step_name: str) -> dict:
        return self.job.steps.get(name=step_name).output

    def heartbeat(self, *_args) -> None:
        """Call from long-running steps so the stale-job reaper knows the worker is alive."""
        Job.objects.filter(pk=self.job.pk).update(heartbeat_at=timezone.now())

    def log(self, message: str) -> None:
        log.info("[job %s/%s] %s", self.job.pk, self.step.name, message)
        self.job.append_log(f"[{self.step.name}] {message}")


Step = tuple[str, Callable[[StepContext], dict | None]]
PIPELINES: dict[str, Callable[[], list[Step]]] = {}
# Steps a lost worker leaves to a person: cut short, they may have spent money that a second run spends again
NOT_RESUMED: dict[str, frozenset[str]] = {}
MAX_RESUMES = 3  # a job that keeps taking its worker down stops being resumed


def register_pipeline(job_type: str, *, not_resumed: tuple[str, ...] = ()):
    def deco(fn):
        PIPELINES[job_type] = fn
        NOT_RESUMED[job_type] = frozenset(not_resumed)
        return fn

    return deco


def create_job(job_type: str, target, *, user=None, params=None) -> Job:
    """Create a job, or return the active one for the same target (no duplicate pipelines)."""
    ct = ContentType.objects.get_for_model(target)
    with transaction.atomic():
        active = (
            Job.objects.select_for_update()
            .filter(job_type=job_type, content_type=ct, object_id=str(target.pk))
            .exclude(status__in=[Job.Status.SUCCEEDED, Job.Status.FAILED, Job.Status.CANCELLED])
            .first()
        )
        if active:
            return active
        job = Job.objects.create(
            job_type=job_type,
            content_type=ct,
            object_id=str(target.pk),
            object_repr=str(target)[:255],
            params=params or {},
            started_by=user if getattr(user, "pk", None) else None,
        )
        steps = PIPELINES[job_type]()
        JobStep.objects.bulk_create(
            [JobStep(job=job, order=i, name=name) for i, (name, _) in enumerate(steps, start=1)]
        )
    return job


class RunResult:
    def __init__(self, status: str, retry_in: float | None = None):
        self.status = status
        self.retry_in = retry_in


def run_job(job_id: int) -> RunResult:
    """Run pending steps in order. Returns final status and, if WAITING, when to retry."""
    with transaction.atomic():
        job = Job.objects.select_for_update().get(pk=job_id)
        if job.status in (Job.Status.SUCCEEDED, Job.Status.CANCELLED):
            return RunResult(job.status)
        if job.status == Job.Status.RUNNING and job.heartbeat_at:
            # Another worker has it: the broker handed the message out again (acks_late, a task past
            # visibility_timeout) or it was enqueued twice. Look again when that worker would count as lost,
            # and resume then if it is.
            stale_at = job.heartbeat_at + timedelta(seconds=settings.JOB_STALE_AFTER)
            if stale_at > timezone.now():
                return RunResult(job.status, retry_in=(stale_at - timezone.now()).total_seconds() + 30)
        job.status = Job.Status.RUNNING
        job.error = ""
        job.heartbeat_at = timezone.now()
        job.save(update_fields=["status", "error", "heartbeat_at", "updated_at"])

    funcs = dict(PIPELINES[job.job_type]())
    for step in job.steps.order_by("order"):
        if step.status in (JobStep.Status.DONE, JobStep.Status.SKIPPED):
            continue
        if step.name not in funcs:  # removed from the pipeline after this job was created
            step.status = JobStep.Status.SKIPPED
            step.save(update_fields=["status"])
            continue
        step.status = JobStep.Status.RUNNING
        step.attempts += 1
        step.started_at = timezone.now()
        step.error = ""
        step.save()
        ctx = StepContext(job=job, step=step)
        ctx.heartbeat()
        try:
            output = funcs[step.name](ctx) or {}
        except (StepRetry, RateLimited) as exc:
            countdown = getattr(exc, "countdown", None) or getattr(exc, "retry_after", 60)
            step.status = JobStep.Status.PENDING
            step.error = str(exc)
            step.save()
            job.status = Job.Status.WAITING
            job.error = str(exc)
            job.save(update_fields=["status", "error", "updated_at"])
            ctx.log(f"waiting {countdown:.0f}s: {exc}")
            return RunResult(job.status, retry_in=countdown)
        except Exception as exc:  # noqa: BLE001 - every failure must be recorded on the step
            step.status = JobStep.Status.FAILED
            step.error = f"{exc}\n\n{traceback.format_exc()}"
            step.finished_at = timezone.now()
            step.save()
            # cancelled while the step ran (the step stopped because of it): the job stays cancelled, not failed
            cancelled = Job.objects.filter(pk=job.pk, status=Job.Status.CANCELLED).exists()
            job.status = Job.Status.CANCELLED if cancelled else Job.Status.FAILED
            job.error = f"{step.name}: {exc}"
            job.finished_at = timezone.now()
            job.save(update_fields=["status", "error", "finished_at", "updated_at"])
            ctx.log(f"ERROR: {exc}")
            _finished(job)
            return RunResult(job.status)
        step.status = JobStep.Status.DONE
        step.output = output
        step.finished_at = timezone.now()
        step.save()
        ctx.log("done")

    job.status = Job.Status.SUCCEEDED
    job.finished_at = timezone.now()
    job.save(update_fields=["status", "finished_at", "updated_at"])
    _finished(job)
    return RunResult(job.status)


def _finished(job: Job) -> None:
    """Tell the apps on top (notifications) once the outcome is committed; their errors are logged, not raised."""

    def send():
        for receiver, result in job_finished.send_robust(sender=Job, job=job):
            if isinstance(result, Exception):
                log.error("job_finished receiver %s failed for job %s: %r", receiver, job.pk, result)

    transaction.on_commit(send)


def reset_step(job: Job, step_name: str | None = None) -> None:
    """'Retry step': reset the failed (or given) step and everything after it stays pending."""
    steps = job.steps.order_by("order")
    target = steps.get(name=step_name) if step_name else steps.filter(status=JobStep.Status.FAILED).first()
    if target is None:
        return
    target.status = JobStep.Status.PENDING
    target.error = ""
    target.save(update_fields=["status", "error"])
    job.status = Job.Status.PENDING
    job.error = ""
    job.finished_at = None
    job.save(update_fields=["status", "error", "finished_at", "updated_at"])


def guess_queue(job: Job) -> str:
    """Where a job sent before the queue was recorded goes (the Jobs page's old guess)."""
    return "wayback" if job.job_type.startswith("wayback") else "provisioning"


def reap_stale_jobs(stale_after: float, queues: tuple[str, ...] | None = None) -> list[int]:
    """Resume RUNNING jobs whose worker went silent (a deploy restarted it, it was killed) from the step it was on,
    or mark them FAILED ("interrupted") for a person to retry when that step must not run twice or they were
    resumed MAX_RESUMES times already. Returns the jobs that failed.

    `queues`: a worker starting on those queues takes back their running jobs at once, whatever their heartbeat:
    nothing else consumes them (one worker per queue). Otherwise the jobs silent for `stale_after` seconds.
    Under Celery a lost worker's message comes back too (acks_late, after the visibility timeout); run_job then
    finds the job finished or running and leaves it.
    """
    running = Job.objects.filter(status=Job.Status.RUNNING)
    if queues is not None:
        running = running.filter(queue__in=queues)
    else:
        cutoff = timezone.now() - timedelta(seconds=stale_after)
        running = running.filter(
            models.Q(heartbeat_at__lt=cutoff) | models.Q(heartbeat_at__isnull=True, updated_at__lt=cutoff)
        )
    reaped = []
    for pk in running.values_list("pk", flat=True):
        with transaction.atomic():
            job = Job.objects.select_for_update().get(pk=pk)
            if job.status != Job.Status.RUNNING:
                continue
            last = job.heartbeat_at or job.updated_at
            step = job.steps.filter(status=JobStep.Status.RUNNING).first()
            resumes = int((job.params or {}).get("resumes", 0))
            once = step is not None and step.name in NOT_RESUMED.get(job.job_type, ())
            if not once and resumes < MAX_RESUMES:
                job.steps.filter(status=JobStep.Status.RUNNING).update(status=JobStep.Status.PENDING)
                job.status = Job.Status.PENDING
                job.heartbeat_at = None
                job.params = {**(job.params or {}), "resumes": resumes + 1}
                job.save(update_fields=["status", "heartbeat_at", "params", "updated_at"])
                where = f"from {step.name}" if step else "where it stopped"
                job.append_log(f"worker lost at {last:%Y-%m-%d %H:%M:%S} (a restart?): resumed {where} "
                               f"({resumes + 1}/{MAX_RESUMES})")  # fmt: skip
                transaction.on_commit(lambda job=job: _send(job))
                continue
            msg = f"interrupted: no heartbeat since {last:%Y-%m-%d %H:%M:%S} (worker lost)"
            if once:
                msg += f"; {step.name} is not repeated by itself: check what it did, then retry"
            elif resumes:
                msg += f"; resumed {resumes} times already"
            job.steps.filter(status=JobStep.Status.RUNNING).update(
                status=JobStep.Status.FAILED, error=msg, finished_at=timezone.now()
            )
            job.status = Job.Status.FAILED
            job.error = msg
            job.finished_at = timezone.now()
            job.save(update_fields=["status", "error", "finished_at", "updated_at"])
            job.append_log(msg)
            reaped.append(job.pk)
            _finished(job)
    return reaped


def _send(job: Job) -> None:
    from .tasks import enqueue_job

    enqueue_job(job, queue=job.queue or guess_queue(job))


PURGE_BATCH = 1000


def purge_finished_jobs(days: int) -> int:
    """Delete finished jobs (with their steps and logs) older than `days`, in batches so no long lock is held.

    The newest job of each kind on each object is always kept, whatever its age: a site's last launch or restore
    stays on its page. Running and waiting jobs are never touched."""
    if days <= 0:
        return 0
    cutoff = timezone.now() - timedelta(days=days)
    newer = Job.objects.filter(content_type=OuterRef("content_type"), object_id=OuterRef("object_id"),
                               job_type=OuterRef("job_type"), created_at__gt=OuterRef("created_at"))  # fmt: skip
    old = Job.objects.filter(
        status__in=[Job.Status.SUCCEEDED, Job.Status.FAILED, Job.Status.CANCELLED], finished_at__lt=cutoff
    ).filter(Exists(newer))
    deleted = 0
    while ids := list(old.values_list("pk", flat=True)[:PURGE_BATCH]):
        with transaction.atomic():
            JobStep.objects.filter(job_id__in=ids).delete()
            deleted += Job.objects.filter(pk__in=ids).delete()[0]
    if deleted:
        log.info("purged %d finished jobs older than %d days", deleted, days)
    return deleted
