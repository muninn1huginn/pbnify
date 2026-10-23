"""What a channel adapter is: it sends one message to one address, and says how a failure should be treated."""

from ..models import NotificationChannelConfig
from ..render import Message


class DeliveryError(Exception):
    """Base of the errors an adapter raises; the text is shown in Delivery Logs, so it never carries a secret."""


class TransientError(DeliveryError):
    """Worth retrying (network, 5xx, rate limit). retry_after: the provider's own wait, if it named one."""

    def __init__(self, message: str, retry_after: float | None = None):
        super().__init__(message)
        self.retry_after = retry_after


class PermanentError(DeliveryError):
    """Retrying will not help (bad address, rejected credentials): the delivery becomes a dead letter."""


class Adapter:
    channel: str = ""

    def address(self, profile) -> str:
        """Where this person gets messages over the channel ("" = not set up)."""
        raise NotImplementedError

    def configured(self, config: NotificationChannelConfig) -> bool:
        raise NotImplementedError

    def send(self, config: NotificationChannelConfig, address: str, message: Message) -> None:
        raise NotImplementedError

    def check(self, config: NotificationChannelConfig) -> dict:
        """Prove the credentials work without messaging anyone: {"ok": bool, ...}."""
        raise NotImplementedError
