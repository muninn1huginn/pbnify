"""Who gets an event over which channel, and when: preferences, quiet hours and the hourly cap."""

from dataclasses import dataclass
from datetime import datetime, time, timedelta

from django.utils import timezone

from .models import Channel, NotificationDelivery, NotificationPreference, Severity, at_least

Mode = NotificationPreference.Mode


@dataclass(frozen=True)
class Rule:
    enabled: bool
    minimum_severity: str
    mode: str = Mode.IMMEDIATE

    def allows(self, severity: str) -> bool:
        return self.enabled and at_least(severity, self.minimum_severity)


# Without a preference: everything in the bell, problems in Telegram, only Critical by email.
DEFAULTS = {
    Channel.IN_APP: Rule(True, Severity.INFO),
    Channel.TELEGRAM: Rule(True, Severity.WARNING),
    Channel.EMAIL: Rule(True, Severity.CRITICAL),
}


class Preferences:
    """A person's preference rows, looked up most specific first: the type, its module ("deploy.*"), "*"."""

    def __init__(self, user):
        self.rows = {(p.event_type, p.channel): p for p in NotificationPreference.objects.filter(user=user)}

    def rule(self, event_type: str, channel: str) -> Rule:
        module = event_type.split(".", 1)[0]
        for key in (event_type, f"{module}.*", "*"):
            row = self.rows.get((key, channel))
            if row is not None:
                return Rule(row.enabled, row.minimum_severity, row.mode)
        return DEFAULTS[channel]


def valid_pattern(event_type: str) -> bool:
    from .catalog import EVENT_TYPES, MODULES

    return event_type == "*" or event_type in EVENT_TYPES or (
        event_type.endswith(".*") and event_type[:-2] in MODULES)  # fmt: skip


def quiet_until(profile, now: datetime | None = None) -> datetime | None:
    """The end of the person's quiet hours if `now` falls inside them (local time, TIME_ZONE), else None."""
    start, end = profile.quiet_start, profile.quiet_end
    if start is None or end is None or start == end:
        return None
    local = timezone.localtime(now or timezone.now())
    t = local.time().replace(tzinfo=None)
    inside = start <= t < end if start < end else (t >= start or t < end)
    if not inside:
        return None
    until = local.replace(hour=end.hour, minute=end.minute, second=0, microsecond=0)
    return until if until > local else until + timedelta(days=1)


def over_hourly_cap(user_id: int, channel: str, cap: int, now: datetime | None = None) -> bool:
    """Has this person had `cap` messages over this channel in the last hour? (0 = no cap)"""
    if not cap:
        return False
    since = (now or timezone.now()) - timedelta(hours=1)
    sent = NotificationDelivery.objects.filter(
        notification__recipient_id=user_id,
        channel=channel,
        status=NotificationDelivery.Status.SENT,
        delivered_at__gte=since,
    )
    return sent.count() >= cap  # fmt: skip


def parse_time(value) -> time | None:
    if value in (None, ""):
        return None
    if isinstance(value, time):
        return value
    hour, minute = str(value).split(":")[:2]
    return time(int(hour), int(minute))
