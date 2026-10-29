"""Send a person one message of every event type, as Telegram shows it, to look them all over: the events are
made up and never stored (no incident opens, nothing escalates), so their buttons answer "Not your notification".
After them come an escalation, a digest and the person's real daily report.

    manage.py notification_samples <username> [--only traffic]
"""

import time

from django.contrib.auth import get_user_model
from django.core.management.base import BaseCommand, CommandError
from django.utils import timezone

from apps.notifications import catalog, render
from apps.notifications.channels import ADAPTERS, TransientError
from apps.notifications.dispatch import live_channels
from apps.notifications.models import (
    Channel,
    Notification,
    NotificationDelivery,
    NotificationEvent,
    NotificationProfile,
    Severity,
)

PAUSE = 1.1  # Telegram takes about one message a second in a private chat


def sample(kind: catalog.EventType, user, now) -> Notification:
    event = NotificationEvent(event_type=kind.key, source_module=kind.module, severity=kind.severity,
                              title=f"{kind.label}: example.com", is_incident=kind.incident, target_url="/",
                              message=f"A sample of {kind.key}, made up to show how it looks: nothing happened.",
                              created_at=now, last_seen_at=now)  # fmt: skip
    return Notification(event=event, recipient=user, target_url="/notifications",
                        awaiting_ack=kind.severity == Severity.CRITICAL)  # fmt: skip


class Command(BaseCommand):
    help = "Send a person a sample of every notification type over Telegram"

    def add_arguments(self, parser):
        parser.add_argument("username")
        parser.add_argument("--only", default="", help="One module, e.g. traffic")

    def handle(self, username, only, **_):
        user = get_user_model().objects.filter(username=username).first()
        if user is None:
            raise CommandError(f"No user {username}")
        config = live_channels().get(Channel.TELEGRAM)
        chat = NotificationProfile.of(user).telegram_chat_id
        if config is None or not chat:
            raise CommandError("Telegram is off, or this person has not connected a chat")
        now = timezone.now()
        kinds = [k for k in catalog.EVENT_TYPES.values() if not only or k.module == only]
        messages = [render.notification(sample(k, user, now)) for k in kinds]
        if not only:
            critical = next(k for k in kinds if k.severity == Severity.CRITICAL)
            messages += [render.notification(sample(critical, user, now), NotificationDelivery.Purpose.ESCALATION),
                         render.digest([sample(k, user, now) for k in kinds[:5]]),
                         render.daily_report(user, now)]  # fmt: skip
        adapter = ADAPTERS[Channel.TELEGRAM]
        for i, message in enumerate(messages, 1):
            while True:
                try:
                    adapter.send(config, chat, message)
                    break
                except TransientError as exc:
                    time.sleep(exc.retry_after or 5)
            self.stdout.write(f"{i}/{len(messages)} {message.subject}")
            time.sleep(PAUSE)
