import ipaddress

from django.conf import settings
from django.http import HttpResponse, HttpResponseForbidden, HttpResponseNotFound, HttpResponseRedirect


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


class HealthMiddleware:
    """GET /healthz: 200 when this process serves and reaches the database, 503 otherwise. For the proxy's load
    balancing and the deploy's checks (a new web container gets traffic only once it answers), so first in the
    chain and cheap: no session, no allowlist, no URL resolving. Only asked directly: a request that came through
    the proxy (it always sets X-Forwarded-For) gets a 404, so the outside never sees the platform's state."""

    PATH = "/healthz"

    def __init__(self, get_response):
        self.get_response = get_response

    def __call__(self, request):
        if request.path != self.PATH:
            return self.get_response(request)
        if "HTTP_X_FORWARDED_FOR" in request.META:
            return HttpResponseNotFound()
        from django.db import connection

        try:
            with connection.cursor() as c:
                c.execute("SELECT 1")
        except Exception:  # noqa: BLE001 - any database trouble: not ready for traffic
            return HttpResponse("database unreachable", status=503, content_type="text/plain")
        return HttpResponse("ok", content_type="text/plain")


class IPAllowlistMiddleware:
    """Restricts the whole platform to ADMIN_IP_ALLOWLIST networks (VPN / office). Empty list = unrestricted.

    A request through Cloudflare Tunnel (apps.core.tunnel) instead needs a Cloudflare Access token that verifies
    (unless CF_ACCESS_REQUIRED is off, with the second factor required), then an address in TUNNEL_IP_ALLOWLIST when
    that is set: the LAN's allowlist names no one on the internet."""

    def __init__(self, get_response):
        self.get_response = get_response
        self.networks = _networks(settings.ADMIN_IP_ALLOWLIST)
        self.tunnel_networks = _networks(settings.TUNNEL_IP_ALLOWLIST)

    def __call__(self, request):
        from . import tunnel

        networks = self.networks
        if tunnel.via_tunnel(request):
            if tunnel.access_required():
                who = tunnel.access_identity(request)
                if who is None:
                    return HttpResponseForbidden("Forbidden: sign in through Cloudflare Access")
                request.access_identity = who
            networks = self.tunnel_networks
        if networks:
            try:
                ip = ipaddress.ip_address(client_ip(request))
            except ValueError:
                return HttpResponseForbidden("Forbidden")
            if not any(ip in net for net in networks):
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
        # A missing static file must never be cached. During a deploy the proxy balances over the old and the new
        # web: a page from the new one asks for its bundle, the old one has no such file and answers 404, and
        # Cloudflare (4 h in the browser) kept that 404: the landing stayed a white page after the deploy ended.
        if response.status_code == 404 and request.path.startswith("/" + settings.STATIC_URL.lstrip("/")):
            response.headers["Cache-Control"] = "no-store"
        return response
