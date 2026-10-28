"""Grouped alerting: one incident key -> one open Alert (the Monitoring page) -> one notification incident.

Delivery (in-app, Telegram, email) is the Notification Center's: the Alert's key is the incident's deduplication
key, so a repeat is counted there too and resolving the alert sends the recovery.
"""

from django.utils import timezone

from apps.notifications.events import emit, resolve

from .models import Alert


def open_alert(key: str, message: str, affected: list[str], severity: str = "warning", *, event_type: str,
               obj=None, recipients=None, target_url: str = "", names: bool = True) -> Alert:  # fmt: skip
    """names=False: the notification counts the affected instead of naming them — for an incident whose audience
    spans projects (a server down: everyone with a site on it), where the names would show one project's domains
    to another. The Alert keeps them all; Monitoring shows each user only theirs."""
    alert = Alert.objects.filter(key=key, resolved_at__isnull=True).first()
    if alert:
        if set(affected) != set(alert.affected):
            alert.affected = sorted(set(alert.affected) | set(affected))
            alert.save(update_fields=["affected"])
    else:
        alert = Alert.objects.create(key=key, event_type=event_type, message=message, affected=sorted(affected),
                                     severity=severity)  # fmt: skip
    # A repeat is counted on the open incident (no new message), so the notification can say "repeated 5×".
    link = target_url or ("" if obj is not None else "/monitoring")  # "": the object's own page
    if names:
        shown = {"message": _summary(affected), "metadata": {"alert": alert.pk, "affected": affected[:50]}}
    else:
        shown = {"message": f"{len(affected)} affected, listed on Monitoring",
                 "metadata": {"alert": alert.pk, "count": len(affected)}}  # fmt: skip
    event = emit(event_type, obj=obj, dedup_key=key, severity=severity, title=message, target_url=link,
                 recipients=recipients, **shown)  # fmt: skip
    if not alert.notified and event is not None:
        alert.notified = True
        alert.save(update_fields=["notified"])
    return alert


def resolve_alert(key: str, *, event_type: str) -> None:
    """Called for every healthy site on every check: one UPDATE when nothing is open (an incident is only ever
    opened together with its alert, so no open alert means nothing to resolve in the Notification Center)."""
    closed = Alert.objects.filter(key=key, resolved_at__isnull=True).update(resolved_at=timezone.now())
    if closed and event_type:
        resolve(event_type, dedup_key=key)


def _summary(items: list[str], limit: int = 10) -> str:
    head = ", ".join(items[:limit])
    return head + (f" … (+{len(items) - limit})" if len(items) > limit else "")
