"""The modules' interface: emit() records an event, resolve() closes an incident.

Both run inside the caller's transaction, so the event exists exactly when the operation it reports was committed
(transactional outbox); the fan-out is queued on commit, and the sweep relays any event whose queueing was lost.
Neither ever raises into the caller for a runtime problem: a failure to record an event is logged and the business
operation goes on. An unknown event type is a programming error and does raise.
"""

import logging
from datetime import timedelta

from django.db import IntegrityError, transaction
from django.db.models import F
from django.utils import timezone

from . import catalog, redact
from .models import RANK, Notification, NotificationEvent, NotificationSettings, Severity
from .targets import object_type, safe_path, url_for

log = logging.getLogger(__name__)


def default_key(event_type: str, obj=None) -> str:
    return f"{event_type}:{object_type(obj)}:{obj.pk}" if obj is not None else event_type


def open_incidents(event_type: str, *, dismissed: bool = True) -> dict[str, str]:
    """The open incidents of a type, by the id of the object emit() named: object id -> deduplication key (what
    resolve() closes). For the modules that show or close their own incidents in bulk; dismissed=False leaves out
    the ones taken off the Dashboard (dismiss_incidents)."""
    rows = NotificationEvent.objects.filter(event_type=event_type, is_incident=True, resolved_at__isnull=True)
    if not dismissed:
        rows = rows.filter(dismissed_at__isnull=True)
    return dict(rows.exclude(object_id="").values_list("object_id", "deduplication_key"))


def emit(event_type: str, *, obj=None, title: str = "", message: str = "", severity: str = "",
         metadata: dict | None = None, dedup_key: str = "", target_url: str = "",
         recipients=None) -> NotificationEvent | None:  # fmt: skip
    """Record an event about `obj` (its page is the link, the people who may see it the recipients).

    dedup_key: the same key folds repeats into one event (an open incident until resolved; otherwise within the
    grouping window); by default the type and the object. recipients: users instead of the object's audience."""
    kind = catalog.get(event_type)
    try:
        with transaction.atomic():
            return _record(kind, obj=obj, title=title, message=message, severity=severity or kind.severity,
                           metadata=metadata or {}, key=dedup_key or default_key(event_type, obj),
                           target_url=target_url, recipients=recipients)  # fmt: skip
    except Exception:  # noqa: BLE001 - a notification must never fail the operation it reports
        log.exception("could not record notification event %s", event_type)
        return None


def resolve(event_type: str, *, obj=None, dedup_key: str = "", message: str = "",
            metadata: dict | None = None) -> NotificationEvent | None:  # fmt: skip
    """Close the open incident of this type (and object or key) and tell the people it went to that it recovered.
    Nothing open: nothing happens, so callers may resolve on every healthy check."""
    kind = catalog.get(event_type)
    if not kind.incident:
        raise ValueError(f"{event_type} is not an incident: it cannot be resolved")
    key = dedup_key or default_key(event_type, obj)
    try:
        with transaction.atomic():
            incident = (NotificationEvent.objects.select_for_update()
                        .filter(deduplication_key=key, is_incident=True, resolved_at__isnull=True).first())  # fmt: skip
            if incident is None:
                return None
            incident.resolved_at = timezone.now()
            incident.save(update_fields=["resolved_at"])
            incident.notifications.update(awaiting_ack=False)  # nothing left to acknowledge
            recovery = catalog.get(kind.recovery)
            people = list(incident.notifications.values_list("recipient_id", flat=True)) or incident.audience
            return _create(
                recovery, obj=obj, key=f"{recovery.key}:{incident.pk}", severity=recovery.severity,
                title=f"{recovery.label}: {incident.object_repr}" if incident.object_repr else recovery.label,
                message=message or f"Resolved after {incident.occurrences} check(s): {incident.title}",
                metadata={**(metadata or {}), "incident": incident.pk}, target_url=incident.target_url,
                recipients=people, recovers=incident,
                object_fields={f: getattr(incident, f) for f in ("object_type", "object_id", "object_repr")},
            )  # fmt: skip
    except Exception:  # noqa: BLE001 - as in emit()
        log.exception("could not resolve notification incident %s", key)
        return None


def dismiss_incidents(event_type: str, object_ids) -> int:
    """Take these objects' open incidents of this type off the Dashboard: seen and dealt with. They stay open (the
    check closes them, with the recovery message, when the object is fine) and their repeats keep them hidden; the
    next incident about the same object, once this one is closed, shows again."""
    rows = NotificationEvent.objects.filter(
        event_type=event_type,
        is_incident=True,
        resolved_at__isnull=True,
        dismissed_at__isnull=True,
        object_id__in=[str(i) for i in object_ids],
    )
    return rows.update(dismissed_at=timezone.now())


def withdraw(event_type: str, *, obj=None, dedup_key: str = "") -> bool:
    """Close the open incident without a recovery message: it was not worth telling (a condition no longer
    notified), not mended. Returns whether one was open."""
    key = dedup_key or default_key(event_type, obj)
    with transaction.atomic():
        incident = (NotificationEvent.objects.select_for_update()
                    .filter(event_type=event_type, deduplication_key=key, is_incident=True,
                            resolved_at__isnull=True).first())  # fmt: skip
        if incident is None:
            return False
        incident.resolved_at = timezone.now()
        incident.save(update_fields=["resolved_at"])
        incident.notifications.update(awaiting_ack=False)
    return True


def _record(kind, *, obj, title, message, severity, metadata, key, target_url, recipients) -> NotificationEvent:
    now = timezone.now()
    existing = NotificationEvent.objects.select_for_update().filter(deduplication_key=key, is_incident=kind.incident)
    if kind.incident:
        existing = existing.filter(resolved_at__isnull=True)
    else:
        window = timedelta(minutes=NotificationSettings.current().group_window_minutes)
        existing = existing.filter(created_at__gte=now - window)
    event = existing.order_by("-created_at").first()
    if event is None:
        if not title:
            title = f"{kind.label}: {obj}" if obj is not None else kind.label
        try:
            with transaction.atomic():
                return _create(kind, obj=obj, key=key, severity=severity, title=title, message=message,
                               metadata=metadata, target_url=target_url, recipients=recipients)  # fmt: skip
        except IntegrityError:  # another worker opened the same incident a moment ago: count this as a repeat
            event = existing.order_by("-created_at").first()
            if event is None:
                raise
    _repeat(event, severity=severity, message=message, metadata=metadata, now=now)
    return event


def _create(kind, *, obj, key, severity, title, message, metadata, target_url, recipients, recovers=None,
            object_fields=None) -> NotificationEvent:  # fmt: skip
    fields = object_fields or {"object_type": object_type(obj), "object_id": str(obj.pk) if obj is not None else "",
                               "object_repr": redact.text(str(obj), 255) if obj is not None else ""}  # fmt: skip
    event = NotificationEvent.objects.create(
        event_type=kind.key, source_module=kind.module, severity=severity, title=redact.text(title, 255),
        message=redact.text(message), metadata=redact.data(metadata), deduplication_key=key[:200],
        target_url=safe_path(target_url) or url_for(obj), is_incident=kind.incident, recovers=recovers,
        audience=None if recipients is None else sorted({getattr(u, "pk", u) for u in recipients}), **fields,
    )  # fmt: skip
    transaction.on_commit(lambda: _queue_dispatch(event.pk))
    return event


def _repeat(event: NotificationEvent, *, severity, message, metadata, now) -> None:
    """A repeat: counted on the event, never a new notification. A grouped (non-incident) repeat surfaces its
    notifications as unread again; an open incident does not, it is still the same problem."""
    fields = {"occurrences": F("occurrences") + 1, "last_seen_at": now}
    if RANK[severity] > RANK[event.severity]:
        fields["severity"] = severity
    if message:
        fields["message"] = redact.text(message)
    if metadata:
        fields["metadata"] = {**event.metadata, **redact.data(metadata)}
    NotificationEvent.objects.filter(pk=event.pk).update(**fields)
    if fields.get("severity") == Severity.CRITICAL:
        Notification.objects.filter(event=event, acknowledged_at__isnull=True).update(awaiting_ack=True)
    if not event.is_incident:
        Notification.objects.filter(event=event).update(read_at=None, bumped_at=now)
    event.refresh_from_db()


def _queue_dispatch(event_id: int) -> None:
    from .tasks import dispatch_event_task, run_now

    try:
        run_now(dispatch_event_task, event_id)
    except Exception:  # noqa: BLE001 - the broker is down: the sweep relays undispatched events
        log.warning("could not queue notification event %s; the sweep will relay it", event_id)
