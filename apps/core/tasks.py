import logging

from celery import shared_task
from celery.signals import worker_ready

from .jobs import reap_stale_jobs, run_job

log = logging.getLogger(__name__)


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


@worker_ready.connect
def take_back_interrupted_jobs(sender, **_):
    """A worker that starts (after a deploy, a crash) resumes the jobs that were running on its queues: no other
    worker consumes them, so whoever ran them is gone. Not waiting for the reaper's JOB_STALE_AFTER."""
    try:
        queues = tuple(q.name for q in sender.task_consumer.queues)
    except AttributeError:
        return
    failed = reap_stale_jobs(0, queues=queues)
    log.info("worker on %s: interrupted jobs taken back (%d left failed)", ",".join(queues), len(failed))


def enqueue_job(job, queue: str = "provisioning") -> None:
    from django.conf import settings

    if job.queue != queue:  # a retry or a resume after a lost worker goes to the same queue
        type(job).objects.filter(pk=job.pk).update(queue=queue)
        job.queue = queue
    if settings.CELERY_TASK_ALWAYS_EAGER:
        # Eager mode (tests/dev without Redis): run inline, waiting states end the run.
        run_job(job.pk)
    else:
        run_job_task.apply_async(args=[job.pk], queue=queue)
