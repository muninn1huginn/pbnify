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

from django.contrib.contenttypes.models import ContentType
from django.db import transaction
from django.utils import timezone

from .models import Job, JobStep
from .ratelimit import RateLimited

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

    def log(self, message: str) -> None:
        log.info("[job %s/%s] %s", self.job.pk, self.step.name, message)
        self.job.append_log(f"[{self.step.name}] {message}")


Step = tuple[str, Callable[[StepContext], dict | None]]
PIPELINES: dict[str, Callable[[], list[Step]]] = {}


def register_pipeline(job_type: str):
    def deco(fn):
        PIPELINES[job_type] = fn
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
        job.status = Job.Status.RUNNING
        job.error = ""
        job.save(update_fields=["status", "error", "updated_at"])

    funcs = dict(PIPELINES[job.job_type]())
    for step in job.steps.order_by("order"):
        if step.status in (JobStep.Status.DONE, JobStep.Status.SKIPPED):
            continue
        step.status = JobStep.Status.RUNNING
        step.attempts += 1
        step.started_at = timezone.now()
        step.error = ""
        step.save()
        ctx = StepContext(job=job, step=step)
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
            ctx.log(f"очікування {countdown:.0f}s: {exc}")
            return RunResult(job.status, retry_in=countdown)
        except Exception as exc:  # noqa: BLE001 - every failure must be recorded on the step
            step.status = JobStep.Status.FAILED
            step.error = f"{exc}\n\n{traceback.format_exc()}"
            step.finished_at = timezone.now()
            step.save()
            job.status = Job.Status.FAILED
            job.error = f"{step.name}: {exc}"
            job.finished_at = timezone.now()
            job.save(update_fields=["status", "error", "finished_at", "updated_at"])
            ctx.log(f"ПОМИЛКА: {exc}")
            return RunResult(job.status)
        step.status = JobStep.Status.DONE
        step.output = output
        step.finished_at = timezone.now()
        step.save()
        ctx.log("готово")

    job.status = Job.Status.SUCCEEDED
    job.finished_at = timezone.now()
    job.save(update_fields=["status", "finished_at", "updated_at"])
    return RunResult(job.status)


def reset_step(job: Job, step_name: str | None = None) -> None:
    """'Повторити крок': reset the failed (or given) step and everything after it stays pending."""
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
