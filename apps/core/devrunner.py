"""Retries for single-process dev runs (CELERY_TASK_ALWAYS_EAGER, no worker).

Under Celery a job that goes to WAITING (archive.org briefly down, a server still booting, a certificate not
issued yet) is retried by the worker. With eager execution nothing would ever pick it up again, so `runserver`
starts this loop: once a minute it runs the waiting jobs whose last attempt is at least a minute old.
"""

import logging
import threading
import time
from datetime import timedelta

from django.db import close_old_connections
from django.utils import timezone

log = logging.getLogger(__name__)
INTERVAL = 60


def due_jobs():
    from .models import Job

    cutoff = timezone.now() - timedelta(seconds=INTERVAL)
    return list(Job.objects.filter(status=Job.Status.WAITING, updated_at__lte=cutoff).values_list("pk", flat=True))


def run_due_once() -> list[int]:
    from .jobs import run_job

    ran = []
    for pk in due_jobs():
        try:
            run_job(pk)
            ran.append(pk)
        except Exception:  # noqa: BLE001 - one broken job must not stop the loop
            log.exception("dev retry of job %s failed", pk)
    return ran


def _loop():
    while True:
        time.sleep(INTERVAL)
        close_old_connections()
        ran = run_due_once()
        if ran:
            log.info("dev runner retried waiting jobs %s", ran)


def start() -> None:
    threading.Thread(target=_loop, name="dev-job-retries", daemon=True).start()
    log.info("dev runner: retrying waiting jobs every %ss (no Celery worker)", INTERVAL)
