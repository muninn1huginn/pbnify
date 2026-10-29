"""The fan-out of a committed event: a Notification per recipient, a NotificationDelivery per external channel.

Idempotent: an event is dispatched once (dispatched_at, under a row lock), and the unique keys on notifications and
deliveries make any second pass a no-op, so the on-commit task and the sweep can never double a message.
"""

import logging

from django.apps import apps
from django.contrib.auth import get_user_model
from django.db import transaction
from django.utils import timezone

from . import rules, targets
from .channels import ADAPTERS
from .models import (
    EXTERNAL,
    Channel,
    Notification,
    NotificationChannelConfig,
    NotificationDelivery,
    NotificationEvent,
    NotificationProfile,
    Severity,
)

log = logging.getLogger(__name__)
D = NotificationDelivery.Status
TEST = "system.test"


def related_object(event: NotificationEvent):
    if not event.object_type or not event.object_id:
        return None
    try:
        model = apps.get_model(event.object_type)
        return model.objects.filter(pk=event.object_id).first()
    except (LookupError, ValueError):
        return None


def recipients(event: NotificationEvent):
    users = get_user_model().objects.filter(is_active=True)
    if event.audience is not None:
        return users.filter(pk__in=event.audience)
    obj = related_object(event)
    return targets.audience(obj) if obj is not None else targets.admins()


def live_channels() -> dict[str, NotificationChannelConfig]:
    """The external channels an admin has switched on and set up."""
    configs = {c.channel_type: c for c in NotificationChannelConfig.objects.filter(enabled=True)}
    return {ch: cfg for ch, cfg in configs.items() if ADAPTERS[ch].configured(cfg)}


def dispatch(event_id: int) -> list[int]:
    """Fan the event out; returns the deliveries to send now."""
    now = timezone.now()
    with transaction.atomic():
        event = NotificationEvent.objects.select_for_update().filter(pk=event_id).first()
        if event is None or event.dispatched_at is not None:
            return []
        channels = live_channels()
        forced = set(event.metadata.get("channels") or []) if event.event_type == TEST else None
        ready = []
        for user in recipients(event):
            ready += _fan_out(event, user, channels, forced, now)
        event.dispatched_at = now
        event.save(update_fields=["dispatched_at"])
    return ready


def _fan_out(event, user, channels, forced: set | None, now) -> list[int]:
    from .buttons import muted

    profile = NotificationProfile.of(user)
    prefs = rules.Preferences(user)
    critical = event.severity == Severity.CRITICAL
    silenced = forced is None and not critical and muted(user.pk, event.event_type, now)
    if forced is not None:  # a test message: exactly the channels asked for, whatever the preferences say
        in_app = Channel.IN_APP in forced
    else:
        in_app = prefs.rule(event.event_type, Channel.IN_APP).allows(event.severity)
    plan = {}
    for channel in channels:
        rule = prefs.rule(event.event_type, channel)
        wanted = channel in forced if forced is not None else rule.allows(event.severity) and not silenced
        if not wanted or not ADAPTERS[channel].address(profile):
            continue
        if forced is not None or critical:  # Critical skips the digest and quiet hours
            plan[channel] = (D.PENDING, None)
        elif rule.mode == rules.Mode.DIGEST:
            plan[channel] = (D.DIGEST, None)
        elif until := rules.quiet_until(profile, now):
            plan[channel] = (D.SCHEDULED, until)
        else:
            plan[channel] = (D.PENDING, None)
    if not in_app and not plan:
        return []
    notification, _ = Notification.objects.get_or_create(
        event=event, recipient=user, defaults={"in_app": in_app, "target_url": event.target_url, "created_at": now,
                                               "bumped_at": now, "awaiting_ack": critical})  # fmt: skip
    ready = []
    for channel, (status, at) in plan.items():
        delivery, created = NotificationDelivery.objects.get_or_create(
            notification=notification, channel=channel, purpose=NotificationDelivery.Purpose.NOTIFY,
            defaults={"status": status, "next_attempt_at": at})  # fmt: skip
        if created and status == D.PENDING:
            ready.append(delivery.pk)
    return ready


def escalate(event_id: int) -> list[int]:
    """An open Critical incident nobody acknowledged: every admin, over every channel they can be reached on,
    regardless of their preferences and quiet hours. Once per incident."""
    now = timezone.now()
    with transaction.atomic():
        event = NotificationEvent.objects.select_for_update().filter(pk=event_id).first()
        if event is None or event.escalated_at is not None or not event.is_open:
            return []
        channels = live_channels()
        ready = []
        for admin in targets.admins():
            profile = NotificationProfile.of(admin)
            notification, _ = Notification.objects.get_or_create(
                event=event, recipient=admin,
                defaults={"target_url": event.target_url, "created_at": now, "bumped_at": now,
                          "awaiting_ack": True})  # fmt: skip
            if not notification.in_app:
                notification.in_app = True
                notification.save(update_fields=["in_app"])
            for channel in channels:
                if not ADAPTERS[channel].address(profile):
                    continue
                delivery, created = NotificationDelivery.objects.get_or_create(
                    notification=notification, channel=channel, purpose=NotificationDelivery.Purpose.ESCALATION
                )
                if created:
                    ready.append(delivery.pk)
        event.escalated_at = now
        event.save(update_fields=["escalated_at"])
    log.warning("escalated notification incident %s to admins (%d deliveries)", event_id, len(ready))
    return ready


assert set(EXTERNAL) == set(ADAPTERS), "every external channel has an adapter"
