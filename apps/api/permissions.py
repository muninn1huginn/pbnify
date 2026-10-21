from django.conf import settings
from rest_framework.permissions import BasePermission

from apps.core.twofactor import enabled


class SecondFactorDone(BasePermission):
    """With REQUIRE_2FA, a signed-in operator without an authenticator app may only set one up."""

    message = "Set up two-factor authentication first"

    def has_permission(self, request, view):
        return not settings.REQUIRE_2FA or not request.user.is_authenticated or enabled(request.user)


class IsAdmin(BasePermission):
    """Admins: invite people, manage providers, servers and the Claude API key; see every project."""

    message = "Only admins can do this"

    def has_permission(self, request, view):
        return bool(request.user and request.user.is_authenticated and request.user.is_superuser)


class AdminWrites(IsAdmin):
    """Everyone signed in may read; only admins change anything."""

    def has_permission(self, request, view):
        return request.method in ("GET", "HEAD", "OPTIONS") or super().has_permission(request, view)
