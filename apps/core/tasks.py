from celery import shared_task

from .jobs import reap_stale_jobs, run_job


@shared_task(bind=True, max_retries=None, acks_late=True)
def run_job_task(self, job_id: int):
    result = run_job(job_id)
    if result.retry_in is not None:
        raise self.retry(countdown=result.retry_in)
    return result.status


@shared_task
def purge_old_jobs_task():
    """Daily: the job history is kept JOB_RETENTION_DAYS (0 = forever)."""
    from django.conf import settings

    from .jobs import purge_finished_jobs

    return purge_finished_jobs(settings.JOB_RETENTION_DAYS)


@shared_task
def reap_stale_jobs_task():
    from django.conf import settings

    return reap_stale_jobs(settings.JOB_STALE_AFTER)


def enqueue_job(job, queue: str = "provisioning") -> None:
    from django.conf import settings

    if settings.CELERY_TASK_ALWAYS_EAGER:
        # Eager mode (tests/dev without Redis): run inline, waiting states end the run.
        run_job(job.pk)
    else:
        run_job_task.apply_async(args=[job.pk], queue=queue)
