"""Sending one delivery: the attempt, exponential backoff, the dead letter, the admin's resend and the digest.

At-least-once with a narrow window: a delivery is claimed (SENDING, attempts + 1) in its own transaction before the
provider is called, the outcome is written only over that claim, and a task that arrives for a delivery that is not
due does nothing. A worker lost between the call and the write leaves SENDING, which the sweep retries.
"""

import logging
import random
from dataclasses import dataclass
from datetime import timedelta

from django.db import transaction
from django.utils import timezone

from apps.core.models import AuditLog

from . import render, rules, targets
from .channels import ADAPTERS, PermanentError, TransientError
from .models import (
    NotificationChannelConfig,
    NotificationDelivery,
    NotificationProfile,
    NotificationSettings,
    Severity,
)

log = logging.getLogger(__name__)
D = NotificationDelivery.Status
BACKOFF_BASE = 30  # seconds before the 2nd attempt; doubles each time
BACKOFF_MAX = 3600
DIGEST_OVERDUE = timedelta(hours=25)  # a digest item older than this goes out at the next run, whatever the hour


@dataclass
class Outcome:
    status: str
    retry_in: float | None = None


def backoff(attempts: int) -> float:
    delay = min(BACKOFF_MAX, BACKOFF_BASE * 2 ** max(0, attempts - 1))
    return delay * random.uniform(0.9, 1.1)  # noqa: S311 - jitter, not security


def _claim(delivery_id: int, now) -> tuple[NotificationDelivery | None, Outcome | None]:
    """Lock the delivery and decide: send now (claimed as SENDING), or the outcome without sending."""
    with transaction.atomic():
        d = (NotificationDelivery.objects.select_for_update()
             .select_related("notification__event", "notification__recipient")
             .filter(pk=delivery_id).first())  # fmt: skip
        if d is None:
            return None, Outcome("missing")
        if d.status not in (D.PENDING, D.RETRYING, D.SCHEDULED):
            return None, Outcome(d.status)
        if d.next_attempt_at and d.next_attempt_at > now + timedelta(seconds=1):  # an early or duplicate task
            return None, Outcome(d.status, (d.next_attempt_at - now).total_seconds())
        config = NotificationChannelConfig.of(d.channel)
        adapter = ADAPTERS[d.channel]
        profile = NotificationProfile.of(d.notification.recipient)
        critical = d.notification.event.severity == Severity.CRITICAL
        cap = NotificationSettings.current().max_per_user_hour
        if not config.enabled or not adapter.configured(config):
            d.status, d.last_error = D.SKIPPED, "The channel is switched off or not set up"
        elif not adapter.address(profile):
            d.status, d.last_error = D.SKIPPED, "The recipient has no address on this channel"
        elif not targets.may_see(d.notification.recipient, d.notification.event):
            d.status, d.last_error = D.SKIPPED, "The recipient may no longer see this (access changed meanwhile)"
        elif (d.purpose == NotificationDelivery.Purpose.NOTIFY and not critical
              and rules.over_hourly_cap(d.notification.recipient_id, d.channel, cap, now)):  # fmt: skip
            d.status, d.last_error = D.DIGEST, f"Over {cap} messages an hour: moved to the daily digest"
        else:
            d.status, d.attempts, d.next_attempt_at = D.SENDING, d.attempts + 1, None
        d.save(update_fields=["status", "attempts", "last_error", "next_attempt_at", "updated_at"])
        return (d, None) if d.status == D.SENDING else (None, Outcome(d.status))


def deliver(delivery_id: int) -> Outcome:
    now = timezone.now()
    d, outcome = _claim(delivery_id, now)
    if outcome is not None:
        return outcome
    config = NotificationChannelConfig.of(d.channel)
    address = ADAPTERS[d.channel].address(NotificationProfile.of(d.notification.recipient))
    fields = {"last_error": "", "next_attempt_at": None}
    retry_in = None
    try:
        ADAPTERS[d.channel].send(config, address, render.notification(d.notification, d.purpose))
    except TransientError as exc:
        attempts = d.attempts
        if exc.retry_after is not None:  # the provider asked us to wait: not the delivery's fault, not counted
            attempts -= 1
            retry_in = exc.retry_after
        if attempts >= NotificationSettings.current().max_attempts:
            fields.update(status=D.DEAD, last_error=f"{exc} (gave up after {attempts} attempts)")
            retry_in = None
        else:
            retry_in = retry_in if retry_in is not None else backoff(attempts)
            fields.update(status=D.RETRYING, attempts=attempts, last_error=str(exc),
                          next_attempt_at=now + timedelta(seconds=retry_in))  # fmt: skip
    except PermanentError as exc:
        fields.update(status=D.DEAD, last_error=str(exc))
    except Exception as exc:  # noqa: BLE001 - an adapter bug must not lose the delivery: retried like a transient
        log.exception("notification delivery %s failed", d.pk)
        fields["last_error"] = f"Unexpected error: {type(exc).__name__}"
        if d.attempts >= NotificationSettings.current().max_attempts:
            fields["status"] = D.DEAD
        else:
            retry_in = backoff(d.attempts)
            fields.update(status=D.RETRYING, next_attempt_at=now + timedelta(seconds=retry_in))
    else:
        fields.update(status=D.SENT, delivered_at=timezone.now())
    # Only over our own claim: an admin's resend in the meantime is not overwritten.
    NotificationDelivery.objects.filter(pk=d.pk, status=D.SENDING).update(updated_at=timezone.now(), **fields)
    if fields["status"] == D.DEAD:
        log.warning("notification delivery %s is a dead letter: %s", d.pk, fields["last_error"])
    return Outcome(fields["status"], retry_in if fields["status"] == D.RETRYING else None)


def resend(delivery: NotificationDelivery, actor) -> bool:
    """An admin sends a failed, skipped or held delivery again, from a clean slate."""
    if delivery.status in (D.SENT, D.SENDING, D.PENDING):
        return False
    previous = delivery.status
    NotificationDelivery.objects.filter(pk=delivery.pk).update(
        status=D.PENDING, attempts=0, last_error="", next_attempt_at=None, updated_at=timezone.now()
    )
    AuditLog.record(AuditLog.Kind.CONFIG, delivery, actor=actor, action="notification_resent",
                    channel=delivery.channel, previous_status=previous)  # fmt: skip
    return True


def send_daily_reports(now=None) -> int:
    """The last day in sum (render.daily_report) to each person who wants it, over Telegram, once a day at their
    digest hour (or later that day, if a run was missed)."""
    from .models import Channel

    now = now or timezone.now()
    local = timezone.localtime(now)
    config = NotificationChannelConfig.of(Channel.TELEGRAM)
    adapter = ADAPTERS[Channel.TELEGRAM]
    if not config.enabled or not adapter.configured(config):
        return 0
    due = (NotificationProfile.objects.select_related("user").filter(daily_report=True, user__is_active=True,
                                                                      digest_hour__lte=local.hour)
           .exclude(telegram_chat_id="").exclude(daily_report_sent_on=local.date()))  # fmt: skip
    sent = 0
    for profile in due:
        try:
            adapter.send(config, profile.telegram_chat_id, render.daily_report(profile.user, now))
        except (PermanentError, TransientError) as exc:  # tried again at the next run today
            log.warning("daily report to %s: %s", profile.user_id, exc)
            continue
        NotificationProfile.objects.filter(pk=profile.pk).update(daily_report_sent_on=local.date())
        sent += 1
    return sent


def send_digests(now=None) -> int:
    """One message per person and channel with what waited for the digest, at their digest hour (or overdue)."""
    now = now or timezone.now()
    hour = timezone.localtime(now).hour
    waiting = (NotificationDelivery.objects.filter(status=D.DIGEST)
               .values_list("notification__recipient_id", "channel").distinct())  # fmt: skip
    sent = 0
    for user_id, channel in set(waiting):
        with transaction.atomic():
            rows = list(NotificationDelivery.objects.select_for_update(skip_locked=True)
                        .select_related("notification__event", "notification__recipient")
                        .filter(status=D.DIGEST, channel=channel, notification__recipient_id=user_id)
                        .order_by("created_at"))  # fmt: skip
            if not rows:
                continue
            profile = NotificationProfile.of(rows[0].notification.recipient)
            if hour != profile.digest_hour and rows[0].created_at > now - DIGEST_OVERDUE:
                continue
            gone = [r.pk for r in rows if not targets.may_see(r.notification.recipient, r.notification.event)]
            if gone:
                NotificationDelivery.objects.filter(pk__in=gone).update(
                    status=D.SKIPPED, last_error="The recipient may no longer see this (access changed meanwhile)",
                    updated_at=now)  # fmt: skip
                rows = [r for r in rows if r.pk not in gone]
                if not rows:
                    continue
            config = NotificationChannelConfig.of(channel)
            adapter = ADAPTERS[channel]
            ids = [r.pk for r in rows]
            if not config.enabled or not adapter.configured(config) or not adapter.address(profile):
                NotificationDelivery.objects.filter(pk__in=ids).update(
                    status=D.SKIPPED, last_error="The channel or the address is gone", updated_at=now
                )
                continue
            try:
                adapter.send(config, adapter.address(profile), render.digest([r.notification for r in rows]))
            except PermanentError as exc:
                NotificationDelivery.objects.filter(pk__in=ids).update(status=D.DEAD, last_error=f"Digest: {exc}",
                                                                       updated_at=now)  # fmt: skip
            except TransientError as exc:  # stays in the digest, tried again at the next run
                NotificationDelivery.objects.filter(pk__in=ids).update(last_error=f"Digest: {exc}", updated_at=now)
            else:
                NotificationDelivery.objects.filter(pk__in=ids).update(
                    status=D.SENT, delivered_at=timezone.now(), last_error="", attempts=1, updated_at=now
                )
                sent += 1
    return sent
