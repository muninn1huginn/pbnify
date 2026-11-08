"""The console through Cloudflare Tunnel (docs/CONSOLE_TUNNEL.md).

cloudflared (docker-compose.yml, profile "tunnel", a fixed address: settings.TUNNEL_IP) connects to the proxy's
internal listener (deploy/caddy/Caddyfile, :8080), and the proxy passes the request on. A request is the tunnel's when
the proxy says it took it from that address: the proxy writes the address it was connected from as the last
X-Forwarded-For hop itself, so no client can claim it (and nothing but the tunnel may connect to :8080).

Every tunnel request must carry a Cloudflare Access token (Cf-Access-Jwt-Assertion) that this process verifies:
RS256, signed by one of the team's published keys, for this application (CF_ACCESS_AUD), from this team, not
expired. So a mistake at Cloudflare (Access switched off, a hostname added without a policy) shuts the console
instead of opening it; and without CF_ACCESS_* configured the tunnel lets nobody in.

CF_ACCESS_REQUIRED=false is the owner's choice to drop that gate: anyone on the internet then reaches the console's
own sign-in (password, second factor, lockout per client). It holds only while REQUIRE_2FA is on; with the second
factor off the tunnel stays shut, so switching 2FA off can never leave a password alone facing the internet.
"""

import ipaddress
import logging

import jwt
from django.conf import settings

log = logging.getLogger(__name__)

_keys: jwt.PyJWKClient | None = None


def _hops(request) -> list[str]:
    return [h.strip() for h in request.META.get("HTTP_X_FORWARDED_FOR", "").split(",") if h.strip()]


def via_tunnel(request) -> bool:
    """Whether the request came in through the tunnel: the proxy took it from the tunnel's address, or (it should
    never happen: cloudflared is pointed at the proxy) the tunnel's container connected to this process itself."""
    tunnel = settings.TUNNEL_IP
    if not tunnel:
        return False
    remote = request.META.get("REMOTE_ADDR", "")
    if remote == tunnel:
        return True
    proxies = [ipaddress.ip_network(n, strict=False) for n in settings.TRUSTED_PROXIES]
    try:
        from_proxy = any(ipaddress.ip_address(remote) in net for net in proxies)
    except ValueError:
        return False
    hops = _hops(request)
    return from_proxy and bool(hops) and hops[-1] == tunnel


def access_required() -> bool:
    """Whether a tunnel request needs a verified Access token: yes, unless CF_ACCESS_REQUIRED is off and the second
    factor is required (otherwise the token is still asked for, which without Access set up means nobody gets in)."""
    if settings.CF_ACCESS_REQUIRED:
        return True
    if not settings.REQUIRE_2FA:
        log.warning("CF_ACCESS_REQUIRED is off but REQUIRE_2FA is off too: the tunnel still requires Access")
        return True
    return False


def _signing_keys() -> jwt.PyJWKClient:
    global _keys
    url = f"https://{settings.CF_ACCESS_TEAM_DOMAIN}/cdn-cgi/access/certs"
    if _keys is None or _keys.uri != url:
        # the team's public keys, kept an hour; an unknown key id (Cloudflare rotated them) fetches them again
        _keys = jwt.PyJWKClient(url, cache_keys=True, lifespan=3600, timeout=5)
    return _keys


def access_identity(request) -> str | None:
    """Who Cloudflare Access let through (their e-mail, or the service token's id), or None: no token, a token that
    does not verify, or Access not configured here."""
    team, aud = settings.CF_ACCESS_TEAM_DOMAIN, settings.CF_ACCESS_AUD
    token = request.META.get("HTTP_CF_ACCESS_JWT_ASSERTION", "")
    if not (team and aud):
        log.warning("a request came through the tunnel, but CF_ACCESS_TEAM_DOMAIN / CF_ACCESS_AUD are not set")
        return None
    if not token:
        return None
    try:
        key = _signing_keys().get_signing_key_from_jwt(token)
        claims = jwt.decode(
            token,
            key.key,
            algorithms=["RS256"],
            audience=aud,
            issuer=f"https://{team}",
            options={"require": ["exp", "iat", "aud", "iss"]},
            leeway=30,
        )
    except Exception as exc:  # noqa: BLE001 - any failure (bad token, keys unreachable) means no entry
        log.warning("Cloudflare Access token refused: %s: %s", type(exc).__name__, exc)
        return None
    return str(claims.get("email") or claims.get("common_name") or claims.get("sub") or "") or None
