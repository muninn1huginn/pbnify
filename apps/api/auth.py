"""Signing in and out, the second factor, and who is signed in."""

import logging

from django.conf import settings
from django.contrib.auth import authenticate, login, logout
from django.utils import timezone
from django.views.decorators.csrf import ensure_csrf_cookie
from rest_framework import status
from rest_framework.decorators import api_view, permission_classes
from rest_framework.permissions import AllowAny, IsAuthenticated
from rest_framework.response import Response

from apps.core import twofactor
from apps.core.middleware import client_ip
from apps.core.models import AuditLog

from .permissions import enforce_csrf

log = logging.getLogger("apps.security")


@api_view(["GET"])
@permission_classes([AllowAny])
@ensure_csrf_cookie
def me(request):
    if not request.user.is_authenticated:
        return Response({"authenticated": False}, status=status.HTTP_401_UNAUTHORIZED)
    return Response(_me(request.user))


def _me(user) -> dict:
    otp_on = twofactor.enabled(user)
    return {"authenticated": True, "username": user.username, "is_superuser": user.is_superuser,
            "role": "admin" if user.is_superuser else "operator",
            "otp_enabled": otp_on, "needs_2fa_setup": settings.REQUIRE_2FA and not otp_on}  # fmt: skip


@api_view(["POST"])
@permission_classes([AllowAny])
def login_view(request):
    """Password, then the authenticator code if the operator has one. Repeated failures lock sign-in."""
    enforce_csrf(request)
    ip, name = client_ip(request), str(request.data.get("username") or "")
    if wait := twofactor.locked_for(ip, name):
        _sign_in_event("login_locked", None, ip, name)
        return Response({"detail": f"Too many failed sign-ins: try again in {wait // 60} minutes"},
                        status=status.HTTP_429_TOO_MANY_REQUESTS)  # fmt: skip
    user = authenticate(request, username=name, password=request.data.get("password"))
    if user is None or not user.is_staff:
        twofactor.record_failure(ip, name)
        _sign_in_event("login_failed", None, ip, name, reason="password")
        return Response({"detail": "Invalid credentials"}, status=status.HTTP_400_BAD_REQUEST)
    if twofactor.enabled(user):
        if not request.data.get("code"):
            return Response({"detail": "Enter the code from your authenticator app", "otp_required": True},
                            status=status.HTTP_401_UNAUTHORIZED)  # fmt: skip
        if not twofactor.verify(user.otp, request.data["code"]):
            twofactor.record_failure(ip, name)
            _sign_in_event("login_failed", user, ip, name, reason="second factor")
            return Response({"detail": "Wrong or already used code", "otp_required": True},
                            status=status.HTTP_400_BAD_REQUEST)  # fmt: skip
    twofactor.clear_failures(ip, name)
    login(request, user)
    _sign_in_event("login", user, ip, name)
    return Response(_me(user))


def _sign_in_event(action: str, user, ip: str, name: str, **details) -> None:
    """Every sign-in, failure and lockout in the audit log (and the security log), with the address it came from.
    The name tried is kept as typed (bounded): it is how a guessing run shows up."""
    AuditLog.record(AuditLog.Kind.AUTH, None, actor=user, action=action, ip=ip, username=name[:150], **details)
    (log.info if action == "login" else log.warning)("%s: %s from %s", action, name[:150], ip)


@api_view(["GET"])
@permission_classes([IsAuthenticated])
def twofactor_setup(request):
    """A new secret for the authenticator app (replaces an unfinished setup; a finished one must be turned off)."""
    if twofactor.enabled(request.user):
        return Response({"detail": "Two-factor authentication is already on"}, status=status.HTTP_409_CONFLICT)
    secret, uri = twofactor.start_setup(request.user)
    return Response({"secret": secret, "uri": uri, "qr_svg": twofactor.qr_svg(uri)})


@api_view(["POST"])
@permission_classes([IsAuthenticated])
def twofactor_confirm(request):
    otp = getattr(request.user, "otp", None)
    if otp is None or otp.confirmed_at or not twofactor.verify(otp, request.data.get("code")):
        return Response({"detail": "Wrong code: check the time on your phone and try the next one"},
                        status=status.HTTP_400_BAD_REQUEST)  # fmt: skip
    otp.confirmed_at = timezone.now()
    otp.save(update_fields=["confirmed_at", "updated_at"])
    AuditLog.record(AuditLog.Kind.CONFIG, None, actor=request.user, action="2fa_enabled")
    return Response(_me(request.user))


@api_view(["POST"])
@permission_classes([IsAuthenticated])
def twofactor_disable(request):
    """Needs the password and a current code: a stolen session alone cannot turn it off."""
    otp = getattr(request.user, "otp", None)
    if otp is None or not otp.confirmed_at:
        return Response(_me(request.user))
    if not request.user.check_password(request.data.get("password") or "") or not twofactor.verify(
        otp, request.data.get("code")
    ):
        return Response({"detail": "Wrong password or code"}, status=status.HTTP_400_BAD_REQUEST)
    otp.delete()
    request.user.refresh_from_db()
    AuditLog.record(AuditLog.Kind.CONFIG, None, actor=request.user, action="2fa_disabled")
    return Response(_me(request.user))


@api_view(["POST"])
@permission_classes([AllowAny])  # also for a session that still has to set up the second factor
def logout_view(request):
    if request.user.is_authenticated:
        _sign_in_event("logout", request.user, client_ip(request), request.user.username)
    logout(request)
    return Response({"authenticated": False})
