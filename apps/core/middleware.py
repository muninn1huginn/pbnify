import ipaddress

from django.conf import settings
from django.http import HttpResponseForbidden, HttpResponseRedirect


class IPAllowlistMiddleware:
    """Restricts the whole platform to ADMIN_IP_ALLOWLIST networks (VPN / office). Empty list = unrestricted."""

    def __init__(self, get_response):
        self.get_response = get_response
        self.networks = [ipaddress.ip_network(n, strict=False) for n in settings.ADMIN_IP_ALLOWLIST]

    def __call__(self, request):
        if self.networks:
            try:
                ip = ipaddress.ip_address(request.META.get("REMOTE_ADDR", ""))
            except ValueError:
                return HttpResponseForbidden("Forbidden")
            if not any(ip in net for net in self.networks):
                return HttpResponseForbidden("Forbidden")
        return self.get_response(request)


class SecondFactorMiddleware:
    """With REQUIRE_2FA, Django admin and previews are closed to sessions without a set-up second factor.

    (The API checks the same in apps.api.permissions.SecondFactorDone; the SPA then shows the setup.)
    """

    PROTECTED = ("/admin/", "/preview/")

    def __init__(self, get_response):
        self.get_response = get_response

    def __call__(self, request):
        from .twofactor import enabled

        user = getattr(request, "user", None)
        if (
            settings.REQUIRE_2FA
            and request.path.startswith(self.PROTECTED)
            and user is not None
            and user.is_authenticated
            and not enabled(user)
        ):
            return HttpResponseRedirect("/")
        return self.get_response(request)
