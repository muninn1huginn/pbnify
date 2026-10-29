"""Linking a person's Telegram chat to their account without ever typing a chat id.

The person asks for a one-time code (only its hash is kept, valid LINK_TTL), opens t.me/<bot>?start=<code> and
presses Start; the platform reads the bot's updates (getUpdates: the console is not reachable from Telegram, so no
webhook) and binds the private chat that sent the code. A code works once, only in a private chat, only in time.
"""

import hashlib
import logging
import secrets
from datetime import timedelta

from django.core.cache import cache
from django.db import transaction
from django.utils import timezone

from apps.core.models import AuditLog

from .channels import DeliveryError
from .channels.telegram import call
from .models import Channel, NotificationChannelConfig, NotificationProfile

log = logging.getLogger(__name__)
LINK_TTL = timedelta(minutes=15)
POLL_LOCK = "notifications:telegram-poll"


def _hash(code: str) -> str:
    return hashlib.sha256(code.encode()).hexdigest()


def start(user) -> dict:
    """A new code for this person (the previous one stops working) and the link that sends it to the bot."""
    config = NotificationChannelConfig.of(Channel.TELEGRAM)
    bot = (config.options or {}).get("bot_username", "")
    if not config.enabled or not bot:
        raise ValueError("Telegram is not set up: an admin connects the bot in Notifications → Channels")
    code = secrets.token_urlsafe(18)
    profile = NotificationProfile.of(user)
    profile.link_code_hash = _hash(code)
    profile.link_code_expires_at = timezone.now() + LINK_TTL
    profile.save(update_fields=["link_code_hash", "link_code_expires_at", "updated_at"])
    return {"url": f"https://t.me/{bot}?start={code}", "expires_at": profile.link_code_expires_at}


def unlink(user) -> None:
    profile = NotificationProfile.of(user)
    profile.telegram_chat_id = profile.telegram_username = ""
    profile.telegram_linked_at = None
    profile.save(update_fields=["telegram_chat_id", "telegram_username", "telegram_linked_at", "updated_at"])
    AuditLog.record(AuditLog.Kind.CONFIG, profile, actor=user, action="telegram_unlinked")


def pending() -> bool:
    return NotificationProfile.objects.filter(link_code_expires_at__gt=timezone.now()).exists()


def listening() -> bool:
    """Someone may press a button under a message: the bot is on and a chat is linked."""
    return (NotificationChannelConfig.objects.filter(channel_type=Channel.TELEGRAM, enabled=True).exists()
            and NotificationProfile.objects.exclude(telegram_chat_id="").exists())  # fmt: skip


def poll() -> int:
    """Read the bot's new updates: bind the chats that sent a valid code, act on the buttons pressed
    (apps.notifications.buttons); returns how many updates did something. One poller at a time (getUpdates
    offsets are shared); a no-op while nobody is linking and no chat is linked."""
    from . import buttons

    if not (pending() or listening()) or not cache.add(POLL_LOCK, 1, timeout=60):
        return 0
    try:
        config = NotificationChannelConfig.of(Channel.TELEGRAM)
        offset = int((config.options or {}).get("update_offset") or 0)
        try:
            updates = call(config, "getUpdates", {"offset": offset, "timeout": 0,
                                                  "allowed_updates": ["message", "callback_query"]})  # fmt: skip
        except DeliveryError as exc:
            log.warning("telegram link poll failed: %s", exc)
            return 0
        linked = 0
        for update in updates or []:
            offset = max(offset, int(update.get("update_id", 0)) + 1)
            if query := update.get("callback_query"):
                linked += buttons.handle(config, query)
            else:
                linked += _consider(config, update.get("message") or {})
        NotificationChannelConfig.objects.filter(pk=config.pk).update(
            options={**(config.options or {}), "update_offset": offset})  # fmt: skip
        return linked
    finally:
        cache.delete(POLL_LOCK)


def _consider(config, message: dict) -> int:
    text = (message.get("text") or "").strip()
    chat = message.get("chat") or {}
    if not text.startswith("/start ") or chat.get("type") != "private":
        return 0
    code = text.split(maxsplit=1)[1].strip()
    with transaction.atomic():
        profile = (NotificationProfile.objects.select_for_update().select_related("user")
                   .filter(link_code_hash=_hash(code), link_code_expires_at__gt=timezone.now()).first())  # fmt: skip
        if profile is None:
            return 0
        profile.telegram_chat_id = str(chat["id"])
        profile.telegram_username = str((message.get("from") or {}).get("username") or "")[:64]
        profile.telegram_linked_at = timezone.now()
        profile.link_code_hash, profile.link_code_expires_at = "", None
        profile.save()
        AuditLog.record(AuditLog.Kind.CONFIG, profile, actor=profile.user, action="telegram_linked")
    try:
        text = f"PBNify: notifications for {profile.user.username} come here now."
        call(config, "sendMessage", {"chat_id": chat["id"], "text": text})
    except DeliveryError:
        pass  # linked all the same; the confirmation is a courtesy
    return 1
