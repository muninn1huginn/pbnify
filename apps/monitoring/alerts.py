"""Grouped alerting: one incident key -> one open Alert (the Monitoring page) -> one notification incident.

Delivery (in-app, Telegram, email) is the Notification Center's: the Alert's key is the incident's deduplication
key, so a repeat is counted there too and resolving the alert sends the recovery.
"""

from django.utils import timezone

from apps.notifications.events import emit, resolve

from .models import Alert


def open_alert(key: str, message: str, affected: list[str], severity: str = "warning", *, event_type: str,
               obj=None) -> Alert:  # fmt: skip
    alert = Alert.objects.filter(key=key, resolved_at__isnull=True).first()
    if alert:
        if set(affected) != set(alert.affected):
            alert.affected = sorted(set(alert.affected) | set(affected))
            alert.save(update_fields=["affected"])
    else:
        alert = Alert.objects.create(key=key, event_type=event_type, message=message, affected=sorted(affected),
                                     severity=severity)  # fmt: skip
    # A repeat is counted on the open incident (no new message), so the notification can say "repeated 5×".
    event = emit(event_type, obj=obj, dedup_key=key, severity=severity, title=message,
                 message=_summary(affected), metadata={"alert": alert.pk, "affected": affected[:50]},
                 target_url="" if obj is not None else "/monitoring")  # fmt: skip
    if not alert.notified and event is not None:
        alert.notified = True
        alert.save(update_fields=["notified"])
    return alert


def resolve_alert(key: str, *, event_type: str) -> None:
    for alert in Alert.objects.filter(key=key, resolved_at__isnull=True):
        alert.resolved_at = timezone.now()
        alert.save(update_fields=["resolved_at"])
    if event_type:
        resolve(event_type, dedup_key=key)


def _summary(items: list[str], limit: int = 10) -> str:
    head = ", ".join(items[:limit])
    return head + (f" … (+{len(items) - limit})" if len(items) > limit else "")
