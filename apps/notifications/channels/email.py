"""Email over the admin's SMTP account (Django's mail backend, built per send from the stored settings)."""

import smtplib
import socket

from django.conf import settings
from django.core.mail import EmailMultiAlternatives, get_connection

from ..models import Channel
from ..render import Message
from .base import Adapter, PermanentError, TransientError

TIMEOUT = 20


def connection(config):
    o, secret = config.options or {}, config.encrypted_credentials or {}
    return get_connection(
        backend=settings.NOTIFICATIONS_EMAIL_BACKEND, host=o.get("host", ""), port=int(o.get("port") or 587),
        username=o.get("username", ""), password=secret.get("password", ""), use_tls=bool(o.get("use_tls", True)),
        use_ssl=bool(o.get("use_ssl", False)), timeout=TIMEOUT, fail_silently=False,
    )  # fmt: skip


def _classify(exc: Exception) -> Exception:
    """SMTP 4xx and network trouble are worth retrying; 5xx, refused addresses and bad credentials are not."""
    if isinstance(exc, smtplib.SMTPAuthenticationError):
        return PermanentError("The SMTP server rejected the username or password")
    if isinstance(exc, smtplib.SMTPRecipientsRefused):
        return PermanentError("The SMTP server refused the recipient address")
    if isinstance(exc, smtplib.SMTPSenderRefused):
        return PermanentError("The SMTP server refused the sender address")
    if isinstance(exc, smtplib.SMTPResponseException):
        kind = TransientError if 400 <= exc.smtp_code < 500 else PermanentError
        return kind(f"SMTP {exc.smtp_code}: {exc.smtp_error.decode(errors='replace')[:200]}")
    if isinstance(exc, smtplib.SMTPServerDisconnected | socket.timeout | ConnectionError | OSError):
        return TransientError(f"SMTP server unreachable: {type(exc).__name__}")
    return TransientError(f"SMTP error: {type(exc).__name__}")


class EmailAdapter(Adapter):
    channel = Channel.EMAIL

    def address(self, profile) -> str:
        return profile.email_address

    def configured(self, config) -> bool:
        o = config.options or {}
        return bool(o.get("host") and o.get("from_email"))

    def send(self, config, address: str, message: Message) -> None:
        if not self.configured(config):
            raise PermanentError("SMTP is not set up: an admin sets it in Notifications → Channels")
        mail = EmailMultiAlternatives(message.subject, message.text, config.options["from_email"], [address],
                                      connection=connection(config))  # fmt: skip
        mail.attach_alternative(message.html, "text/html")
        try:
            mail.send()
        except (smtplib.SMTPException, OSError) as exc:
            raise _classify(exc) from None

    def check(self, config) -> dict:
        if not self.configured(config):
            return {"ok": False, "error": "Host and sender address are required"}
        conn = connection(config)
        try:
            conn.open()
        except (smtplib.SMTPException, OSError) as exc:
            return {"ok": False, "error": str(_classify(exc))}
        finally:
            conn.close()
        return {"ok": True}
