from celery import shared_task

from .jobs import run_job


@shared_task(bind=True, max_retries=None, acks_late=True)
def run_job_task(self, job_id: int):
    result = run_job(job_id)
    if result.retry_in is not None:
        raise self.retry(countdown=result.retry_in)
    return result.status


def enqueue_job(job, queue: str = "provisioning") -> None:
    from django.conf import settings

    if settings.CELERY_TASK_ALWAYS_EAGER:
        # Eager mode (tests/dev without Redis): run inline, waiting states end the run.
        run_job(job.pk)
    else:
        run_job_task.apply_async(args=[job.pk], queue=queue)
