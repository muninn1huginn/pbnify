"""Operator sign-in protection: TOTP second factor and a lockout after repeated failures."""

import time

import pyotp
from django.conf import settings
from django.core.cache import cache

from .models import OperatorOTP

ISSUER = "Pbonica"


def enabled(user) -> bool:
    otp = getattr(user, "otp", None)
    return bool(otp and otp.confirmed_at)


def start_setup(user) -> tuple[str, str]:
    """A fresh secret (replacing an unconfirmed one) -> (secret, otpauth:// URI for the authenticator app)."""
    secret = pyotp.random_base32()
    OperatorOTP.objects.update_or_create(user=user, defaults={"secret": {"secret": secret}, "confirmed_at": None,
                                                              "last_step": 0})  # fmt: skip
    return secret, pyotp.TOTP(secret).provisioning_uri(name=user.username, issuer_name=ISSUER)


def verify(otp: OperatorOTP, code: str) -> bool:
    """The code for now (±30 s clock drift), accepted once: a seen or older step is refused (replay)."""
    code = "".join(ch for ch in str(code or "") if ch.isdigit())
    if len(code) != 6 or not otp.secret.get("secret"):
        return False
    totp, now = pyotp.TOTP(otp.secret["secret"]), time.time()
    for offset in (0, -30, 30):
        if totp.at(now + offset) == code:
            step = int(now + offset) // totp.interval
            if step <= otp.last_step:
                return False
            otp.last_step = step
            otp.save(update_fields=["last_step", "updated_at"])
            return True
    return False


def qr_svg(uri: str) -> str:
    import qrcode
    import qrcode.image.svg

    return qrcode.make(uri, image_factory=qrcode.image.svg.SvgPathImage, box_size=8).to_string(encoding="unicode")


# --- lockout --------------------------------------------------------------------------------
def _keys(ip: str, username: str) -> tuple[str, str]:
    return f"login-fail:{ip}:{username.lower()}", f"login-fail-ip:{ip}"


def locked_for(ip: str, username: str) -> int:
    """Seconds until sign-in is allowed again for this address and name (0 = allowed)."""
    user_key, ip_key = _keys(ip, username)
    if (cache.get(user_key) or 0) < settings.LOGIN_MAX_FAILURES and (cache.get(ip_key) or 0) < (
        settings.LOGIN_MAX_FAILURES * 4
    ):
        return 0
    return settings.LOGIN_LOCKOUT_SECONDS


def record_failure(ip: str, username: str) -> None:
    for key in _keys(ip, username):
        cache.add(key, 0, settings.LOGIN_LOCKOUT_SECONDS)
        try:
            cache.incr(key)
        except ValueError:  # expired in between
            cache.set(key, 1, settings.LOGIN_LOCKOUT_SECONDS)


def clear_failures(ip: str, username: str) -> None:
    cache.delete(_keys(ip, username)[0])
