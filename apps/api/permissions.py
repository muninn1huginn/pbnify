from django.conf import settings
from rest_framework.permissions import BasePermission

from apps.core.twofactor import enabled


class SecondFactorDone(BasePermission):
    """With REQUIRE_2FA, a signed-in operator without an authenticator app may only set one up."""

    message = "Set up two-factor authentication first"

    def has_permission(self, request, view):
        return not settings.REQUIRE_2FA or not request.user.is_authenticated or enabled(request.user)
