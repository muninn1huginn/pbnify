import ipaddress

from django.conf import settings
from django.http import HttpResponseForbidden, HttpResponseRedirect


def _networks(cidrs) -> list:
    return [ipaddress.ip_network(n, strict=False) for n in cidrs]


def client_ip(request) -> str:
    """The client's address: REMOTE_ADDR, or behind TRUSTED_PROXIES the last X-Forwarded-For hop that is not
    one of them (earlier hops are whatever the client wrote and prove nothing)."""
    proxies = _networks(settings.TRUSTED_PROXIES)
    addr = request.META.get("REMOTE_ADDR", "")

    def trusted(value: str) -> bool:
        try:
            ip = ipaddress.ip_address(value)
        except ValueError:
            return False
        return any(ip in net for net in proxies)

    if not proxies or not trusted(addr):
        return addr
    hops = [h.strip() for h in request.META.get("HTTP_X_FORWARDED_FOR", "").split(",") if h.strip()]
    for hop in reversed(hops):
        if not trusted(hop):
            return hop
    return addr


class IPAllowlistMiddleware:
    """Restricts the whole platform to ADMIN_IP_ALLOWLIST networks (VPN / office). Empty list = unrestricted."""

    def __init__(self, get_response):
        self.get_response = get_response
        self.networks = _networks(settings.ADMIN_IP_ALLOWLIST)

    def __call__(self, request):
        if self.networks:
            try:
                ip = ipaddress.ip_address(client_ip(request))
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


class SecurityHeadersMiddleware:
    """The console's own Content-Security-Policy and Permissions-Policy, on every response that did not set its
    own (previews and media keep their stricter sandbox). The SPA is built to need no inline script: only its
    styles are inline (Mantine), and data: images appear in the crawler templates' srcdoc previews."""

    def __init__(self, get_response):
        self.get_response = get_response

    def __call__(self, request):
        response = self.get_response(request)
        response.headers.setdefault("Content-Security-Policy", settings.CONSOLE_CSP)
        response.headers.setdefault("Permissions-Policy", settings.CONSOLE_PERMISSIONS_POLICY)
        return response
