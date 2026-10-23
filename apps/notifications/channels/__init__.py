"""The external channels' adapters (the in-app channel is the Notification row itself)."""

from .base import Adapter, DeliveryError, PermanentError, TransientError
from .email import EmailAdapter
from .telegram import TelegramAdapter

ADAPTERS: dict[str, Adapter] = {a.channel: a for a in (TelegramAdapter(), EmailAdapter())}


def adapter(channel: str) -> Adapter:
    return ADAPTERS[channel]


__all__ = ["ADAPTERS", "Adapter", "DeliveryError", "PermanentError", "TransientError", "adapter"]
