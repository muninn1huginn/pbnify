from django.conf import settings
from rest_framework.permissions import BasePermission
from rest_framework.throttling import UserRateThrottle

from apps.core.twofactor import enabled


class SecondFactorDone(BasePermission):
    """With REQUIRE_2FA, a signed-in operator without an authenticator app may only set one up."""

    message = "Set up two-factor authentication first"

    def has_permission(self, request, view):
        return not settings.REQUIRE_2FA or not request.user.is_authenticated or enabled(request.user)


def enforce_csrf(request) -> None:
    """CSRF for a view open to anonymous users: DRF checks it only for a signed-in session, so without this a
    third-party page could sign a visitor in as someone else (login CSRF). The SPA sends the token as always."""
    from rest_framework.authentication import CSRFCheck
    from rest_framework.exceptions import PermissionDenied

    check = CSRFCheck(lambda req: None)
    check.process_request(request._request)
    if reason := check.process_view(request._request, None, (), {}):
        raise PermissionDenied(f"CSRF Failed: {reason}")


class IsAdmin(BasePermission):
    """Admins: invite people, manage providers, servers and the Claude API key; see every project.

    Includes the second factor: a view's permission_classes replace the defaults (SecondFactorDone among them),
    so an admin-only view must not depend on remembering to list it again."""

    message = "Only admins can do this"

    def has_permission(self, request, view):
        user = request.user
        if not (user and user.is_authenticated and user.is_superuser):
            return False
        if not SecondFactorDone().has_permission(request, view):
            self.message = SecondFactorDone.message
            return False
        return True


class AdminWrites(IsAdmin):
    """Everyone signed in may read; only admins change anything."""

    def has_permission(self, request, view):
        return request.method in ("GET", "HEAD", "OPTIONS") or super().has_permission(request, view)


class Heavy(UserRateThrottle):
    """CSV exports of whole lists and checks that call a provider: a few per user a minute (API_HEAVY_RATE), so a
    stuck script or a stolen session cannot hammer the database or burn the providers' own limits."""

    scope = "heavy"
