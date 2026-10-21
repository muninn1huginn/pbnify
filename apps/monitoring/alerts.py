"""Grouped alerting: one incident key -> one open Alert -> one Telegram message."""

import logging

import httpx
from django.conf import settings
from django.utils import timezone

from .models import Alert

log = logging.getLogger(__name__)


def open_alert(key: str, message: str, affected: list[str], severity: str = "warning") -> Alert:
    alert = Alert.objects.filter(key=key, resolved_at__isnull=True).first()
    if alert:
        if set(affected) != set(alert.affected):
            alert.affected = sorted(set(alert.affected) | set(affected))
            alert.save(update_fields=["affected"])
        return alert
    alert = Alert.objects.create(key=key, message=message, affected=sorted(affected), severity=severity)
    alert.notified = send_telegram(f"[{severity.upper()}] {message}\n" + _summary(affected))
    alert.save(update_fields=["notified"])
    return alert


def resolve_alert(key: str) -> None:
    for alert in Alert.objects.filter(key=key, resolved_at__isnull=True):
        alert.resolved_at = timezone.now()
        alert.save(update_fields=["resolved_at"])
        send_telegram(f"[RESOLVED] {alert.message}")


def _summary(items: list[str], limit: int = 10) -> str:
    head = ", ".join(items[:limit])
    return head + (f" … (+{len(items) - limit})" if len(items) > limit else "")


def send_telegram(text: str) -> bool:
    if not settings.TELEGRAM_BOT_TOKEN or not settings.TELEGRAM_CHAT_ID:
        log.warning("ALERT (telegram not configured): %s", text)
        return False
    try:
        httpx.post(
            f"https://api.telegram.org/bot{settings.TELEGRAM_BOT_TOKEN}/sendMessage",
            json={"chat_id": settings.TELEGRAM_CHAT_ID, "text": text[:4000]},
            timeout=15,
        ).raise_for_status()
        return True
    except httpx.HTTPError as exc:
        # Not the exception text: it carries the request URL, and the bot token is part of it.
        status = exc.response.status_code if isinstance(exc, httpx.HTTPStatusError) else type(exc).__name__
        log.warning("telegram send failed: %s", status)
        return False
