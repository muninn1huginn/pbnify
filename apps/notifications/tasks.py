"""Celery tasks, all on the `notifications` queue (CELERY_TASK_ROUTES): Telegram or SMTP being slow or down never
holds up a business worker, and their retries are scheduled here, not in the job that emitted the event."""

import logging

from celery import shared_task
from django.conf import settings
from django.utils import timezone

from . import delivery, dispatch, maintenance, telegram_link

log = logging.getLogger(__name__)
QUEUE = "notifications"


def run_now(task, *args) -> None:
    """Queue the task, or run it inline in eager mode (tests, dev without Redis)."""
    if settings.CELERY_TASK_ALWAYS_EAGER:
        task(*args)
    else:
        task.apply_async(args=args, queue=QUEUE)


@shared_task(acks_late=True)
def dispatch_event_task(event_id: int) -> int:
    ready = dispatch.dispatch(event_id)
    for delivery_id in ready:
        run_now(deliver_task, delivery_id)
    return len(ready)


@shared_task(acks_late=True)
def deliver_task(delivery_id: int) -> str:
    outcome = delivery.deliver(delivery_id)
    if outcome.retry_in is not None and not settings.CELERY_TASK_ALWAYS_EAGER:
        # Exponential backoff (or the provider's Retry-After); the sweep also picks it up if this is lost.
        deliver_task.apply_async(args=[delivery_id], countdown=outcome.retry_in, queue=QUEUE)
    return outcome.status


@shared_task
def sweep_task() -> dict:
    """Every minute: relay events whose dispatch was lost, send due retries, escalate, poll Telegram links."""
    now = timezone.now()
    relayed = maintenance.undispatched(now)
    for event_id in relayed:
        dispatch_event_task(event_id)
    due = maintenance.due_deliveries(now)
    for delivery_id in due:
        run_now(deliver_task, delivery_id)
    escalated = maintenance.to_escalate(now)
    for event_id in escalated:
        for delivery_id in dispatch.escalate(event_id):
            run_now(deliver_task, delivery_id)
    linked = telegram_link.poll()  # telegram_poll_task does it more often; this one if that schedule is off
    return {"relayed": len(relayed), "due": len(due), "escalated": len(escalated), "linked": linked}


@shared_task
def digest_task() -> dict:
    return {"digests": delivery.send_digests(), "daily_reports": delivery.send_daily_reports()}


@shared_task
def telegram_poll_task() -> int:
    """Every few seconds: a button pressed under a message is answered at once (and a chat being linked)."""
    return telegram_link.poll()


@shared_task
def purge_task() -> int:
    return maintenance.purge()
