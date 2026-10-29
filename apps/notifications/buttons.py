"""The buttons under a Telegram message (render.buttons): acknowledge, read, mute for a day.

A press comes back with the bot's updates (telegram_link.poll) as a callback_query. It acts only for the person
the notification is for, and only from the private chat linked to their account: Telegram tells who pressed, and a
chat id cannot be claimed by anyone else. The answer shows as a short toast; the pressed button leaves the row.
"""

import logging
from datetime import timedelta

from django.core.exceptions import ValidationError
from django.utils import timezone

from . import render, services
from .channels import DeliveryError
from .channels.telegram import call, keyboard
from .models import Notification, NotificationMute
from .targets import absolute

log = logging.getLogger(__name__)


def muted(user_id: int, event_type: str, now=None) -> bool:
    """Has the person silenced this event type, or its module, for now?"""
    module = event_type.split(".", 1)[0]
    return NotificationMute.objects.filter(user_id=user_id, event_type__in=[event_type, f"{module}.*"],
                                           until__gt=now or timezone.now()).exists()  # fmt: skip


def mute(notification: Notification, hours: int = render.MUTE_HOURS) -> NotificationMute:
    until = timezone.now() + timedelta(hours=hours)
    row, _ = NotificationMute.objects.update_or_create(user=notification.recipient,
                                                       event_type=notification.event.event_type,
                                                       defaults={"until": until})  # fmt: skip
    return row


def _act(action: str, notification: Notification) -> str:
    user = notification.recipient
    if action == render.ACK:
        try:
            services.acknowledge(notification, user)
        except ValidationError:
            return "Only critical notifications are acknowledged"
        return "Acknowledged: the escalation stops"
    if action == render.READ:
        services.mark_read(user, [notification.pk])
        return "Marked read"
    if action == render.MUTE:
        row = mute(notification)
        return f"{notification.event.event_type} muted until {timezone.localtime(row.until):%d.%m %H:%M}"
    return "Unknown button"


def handle(config, query: dict) -> bool:
    """One press: act if it is the recipient's own, answer it either way. Returns whether it acted."""
    action, _, pk = str(query.get("data") or "").partition(":")
    presser = str((query.get("from") or {}).get("id") or "")
    message = query.get("message") or {}
    notification = (Notification.objects.select_related("event", "recipient__notification_profile")
                    .filter(pk=pk if pk.isdigit() else 0).first())  # fmt: skip
    profile = getattr(notification.recipient, "notification_profile", None) if notification else None
    mine = profile is not None and presser and profile.telegram_chat_id == presser
    text = _act(action, notification) if mine else "Not your notification, or this chat is no longer linked"
    try:
        call(config, "answerCallbackQuery", {"callback_query_id": query.get("id"), "text": text[:190]})
        if mine and message.get("message_id"):
            notification.refresh_from_db()
            left = tuple(b for b in render.buttons(notification) if b[1] != f"{action}:{pk}")
            link = absolute(notification.target_url or notification.event.target_url)
            markup = keyboard(left, link) if left or link else {"inline_keyboard": []}
            where = {"chat_id": message["chat"]["id"], "message_id": message["message_id"]}
            call(config, "editMessageReplyMarkup", {**where, "reply_markup": markup})
    except DeliveryError as exc:  # the action stands; only the answer did not get through
        log.warning("telegram button answer failed: %s", exc)
    return bool(mine)
