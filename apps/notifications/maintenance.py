"""Periodic upkeep: the outbox relay, due and stuck deliveries, escalation and retention."""

from datetime import timedelta

from django.db.models import Exists, OuterRef
from django.utils import timezone

from .models import Notification, NotificationDelivery, NotificationEvent, NotificationProfile, NotificationSettings

D = NotificationDelivery.Status
RELAY_AFTER = timedelta(seconds=30)  # an event not dispatched by then lost its on-commit task
LOST_PENDING = timedelta(minutes=2)
STUCK_SENDING = timedelta(minutes=10)
BATCH = 500


def undispatched(now) -> list[int]:
    return list(NotificationEvent.objects.filter(dispatched_at__isnull=True, created_at__lte=now - RELAY_AFTER)
                .order_by("created_at").values_list("pk", flat=True)[:BATCH])  # fmt: skip


def due_deliveries(now) -> list[int]:
    """Retries and quiet-hour holds that are due, pending ones whose task was lost, and claims a dead worker left."""
    NotificationDelivery.objects.filter(status=D.SENDING, updated_at__lte=now - STUCK_SENDING).update(
        status=D.RETRYING, next_attempt_at=now, last_error="The worker sending it was lost", updated_at=now
    )
    due = NotificationDelivery.objects.filter(status__in=[D.RETRYING, D.SCHEDULED], next_attempt_at__lte=now)
    lost = NotificationDelivery.objects.filter(status=D.PENDING, updated_at__lte=now - LOST_PENDING)
    ids = [*due.values_list("pk", flat=True)[:BATCH], *lost.values_list("pk", flat=True)[:BATCH]]
    return list(dict.fromkeys(ids))


def to_escalate(now) -> list[int]:
    minutes = NotificationSettings.current().escalation_minutes
    if not minutes:
        return []
    acknowledged = Notification.objects.filter(event=OuterRef("pk"), acknowledged_at__isnull=False)
    return list(NotificationEvent.objects.filter(
        is_incident=True, resolved_at__isnull=True, escalated_at__isnull=True, severity="critical",
        dispatched_at__isnull=False, created_at__lte=now - timedelta(minutes=minutes),
    ).exclude(Exists(acknowledged)).values_list("pk", flat=True)[:BATCH])  # fmt: skip


def purge(now=None) -> int:
    """Events older than the retention (open incidents excepted), with their notifications and delivery logs."""
    now = now or timezone.now()
    cutoff = now - timedelta(days=NotificationSettings.current().retention_days)
    old = NotificationEvent.objects.filter(created_at__lt=cutoff).exclude(is_incident=True, resolved_at__isnull=True)
    deleted, _ = old.delete()
    NotificationProfile.objects.filter(link_code_expires_at__lt=now).update(link_code_hash="",
                                                                            link_code_expires_at=None)  # fmt: skip
    return deleted
