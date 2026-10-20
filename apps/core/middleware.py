import ipaddress

from django.conf import settings
from django.http import HttpResponseForbidden


class AdminIPAllowlistMiddleware:
    """Restricts /admin/ to ADMIN_IP_ALLOWLIST networks (VPN / office). Empty list = unrestricted."""

    def __init__(self, get_response):
        self.get_response = get_response
        self.networks = [ipaddress.ip_network(n, strict=False) for n in settings.ADMIN_IP_ALLOWLIST]

    def __call__(self, request):
        if self.networks and request.path.startswith("/admin"):
            try:
                ip = ipaddress.ip_address(request.META.get("REMOTE_ADDR", ""))
            except ValueError:
                return HttpResponseForbidden("Forbidden")
            if not any(ip in net for net in self.networks):
                return HttpResponseForbidden("Forbidden")
        return self.get_response(request)
