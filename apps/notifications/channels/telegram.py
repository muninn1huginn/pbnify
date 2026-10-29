"""Telegram Bot API: messages, the bot's identity, and the updates through which a person links their chat.

The token is part of every request URL, so neither a request URL nor an httpx exception text is ever logged or
stored: errors are reduced to the status and Telegram's own description.
"""

import logging

import httpx
from django.conf import settings

from apps.core import ratelimit

from ..models import Channel, NotificationChannelConfig
from ..render import Message
from .base import Adapter, PermanentError, TransientError

log = logging.getLogger(__name__)
API = "https://api.telegram.org"
FAMILY = "telegram"


def token(config: NotificationChannelConfig) -> str:
    # The environment's TELEGRAM_BOT_TOKEN (the old monitoring alerts) works until an admin saves one here.
    return (config.encrypted_credentials or {}).get("bot_token") or settings.TELEGRAM_BOT_TOKEN


def call(config: NotificationChannelConfig, method: str, payload: dict | None = None, timeout: float = 15) -> dict:
    """One Bot API call; TransientError / PermanentError by what Telegram answered."""
    bot = token(config)
    if not bot:
        raise PermanentError("No bot token: an admin sets it in Notifications → Channels")
    try:
        ratelimit.acquire(FAMILY)
    except ratelimit.RateLimited as exc:
        raise TransientError("Telegram rate limit (platform side)", retry_after=exc.retry_after) from None
    try:
        response = httpx.post(f"{API}/bot{bot}/{method}", json=payload or {}, timeout=timeout)
    except httpx.HTTPError as exc:
        raise TransientError(f"Telegram unreachable: {type(exc).__name__}") from None
    try:
        body = response.json()
    except ValueError:
        body = {}
    if response.status_code == 200 and body.get("ok"):
        return body.get("result") or {}
    description = str(body.get("description") or "")[:300]
    if response.status_code == 429:
        wait = float((body.get("parameters") or {}).get("retry_after") or 30)
        ratelimit.set_cooldown(FAMILY, wait)  # every worker waits, not just this one
        raise TransientError(f"Telegram rate limit: retry after {wait:.0f}s", retry_after=wait)
    if response.status_code >= 500:
        raise TransientError(f"Telegram error {response.status_code}: {description}")
    if response.status_code == 401:
        raise PermanentError("Telegram rejected the bot token")
    raise PermanentError(f"Telegram refused ({response.status_code}): {description}")


def keyboard(buttons, link: str = "") -> dict:
    """One row of inline buttons, pressing one comes back as a callback_query (apps.notifications.buttons); above
    it the console page the message leads to."""
    rows = [[{"text": "🔗 Open in PBNify", "url": link}]] if link else []
    return {"inline_keyboard": rows + [[{"text": label, "callback_data": action} for label, action in buttons]]}


class TelegramAdapter(Adapter):
    channel = Channel.TELEGRAM

    def address(self, profile) -> str:
        return profile.telegram_chat_id

    def configured(self, config) -> bool:
        return bool(token(config))

    def send(self, config, address: str, message: Message) -> None:
        payload = {"chat_id": address, "text": message.telegram or message.text, "disable_web_page_preview": True}
        if message.telegram:
            payload["parse_mode"] = "HTML"
        if message.buttons or message.link:
            payload["reply_markup"] = keyboard(message.buttons, message.link)
        try:
            call(config, "sendMessage", payload)
        except PermanentError as exc:
            if not message.link or "BUTTON_URL" not in str(exc):
                raise
            # Telegram takes no button to some addresses (a bare IP, a private name): the link stays in the text
            payload["reply_markup"] = keyboard(message.buttons) if message.buttons else {"inline_keyboard": []}
            call(config, "sendMessage", payload)

    def check(self, config) -> dict:
        me = call(config, "getMe")
        return {"ok": True, "bot_username": me.get("username", ""), "bot_name": me.get("first_name", "")}
