"""The console through Cloudflare Tunnel (apps.core.tunnel, docs/CONSOLE_TUNNEL.md): a request the proxy took from
the tunnel's container gets in only with a Cloudflare Access token this process verifies; the LAN is unchanged."""

import time
from types import SimpleNamespace

import jwt
import pytest
from cryptography.hazmat.primitives.asymmetric import rsa

from apps.core import tunnel
from apps.core.middleware import IPAllowlistMiddleware, client_ip

PROXY, TUNNEL = "172.31.250.250", "172.31.250.249"
TEAM, AUD = "pbnify-team.cloudflareaccess.com", "aud-tag-123"
KEY = rsa.generate_private_key(public_exponent=65537, key_size=2048)
OTHER_KEY = rsa.generate_private_key(public_exponent=65537, key_size=2048)


@pytest.fixture
def tunnelled(settings, monkeypatch):
    settings.TUNNEL_IP = TUNNEL
    settings.TRUSTED_PROXIES = [f"{PROXY}/32", f"{TUNNEL}/32"]
    settings.ADMIN_IP_ALLOWLIST = ["10.0.0.0/8", "172.16.0.0/12", "192.168.0.0/16"]  # the LAN's, as deployed
    settings.TUNNEL_IP_ALLOWLIST = []
    settings.CF_ACCESS_TEAM_DOMAIN, settings.CF_ACCESS_AUD = TEAM, AUD
    keys = SimpleNamespace(get_signing_key_from_jwt=lambda token: SimpleNamespace(key=KEY.public_key()))
    monkeypatch.setattr(tunnel, "_signing_keys", lambda: keys)
    return settings


def token(key=KEY, **claims):
    now = int(time.time())
    body = {"aud": [AUD], "iss": f"https://{TEAM}", "email": "boss@example.com", "iat": now, "exp": now + 600}
    body.update(claims)
    return jwt.encode({k: v for k, v in body.items() if v is not None}, key, algorithm="RS256")


def through_tunnel(rf, client="203.0.113.7", **headers):
    """As the proxy passes it on: cloudflared's X-Forwarded-For (the client Cloudflare saw), then the tunnel."""
    return rf.get("/", REMOTE_ADDR=PROXY, HTTP_X_FORWARDED_FOR=f"{client}, {TUNNEL}", **headers)


def answer(request):
    return IPAllowlistMiddleware(lambda r: "ok")(request)


def test_a_request_through_the_tunnel_needs_a_valid_access_token(tunnelled, rf):
    assert answer(through_tunnel(rf)).status_code == 403, "no token: the LAN allowlist does not let it in"
    good = through_tunnel(rf, HTTP_CF_ACCESS_JWT_ASSERTION=token())
    assert answer(good) == "ok" and good.access_identity == "boss@example.com"
    for bad in [
        token(key=OTHER_KEY),  # not signed by the team's key
        token(aud=["another-app"]),
        token(iss="https://other-team.cloudflareaccess.com"),
        token(exp=int(time.time()) - 120),
        token(exp=None),
        "not.a.jwt",
    ]:
        assert answer(through_tunnel(rf, HTTP_CF_ACCESS_JWT_ASSERTION=bad)).status_code == 403, bad


def test_a_token_with_another_algorithm_is_refused(tunnelled, rf):
    forged = jwt.encode({"aud": AUD, "iss": f"https://{TEAM}", "iat": 1, "exp": 2**31}, "x" * 32, algorithm="HS256")
    assert answer(through_tunnel(rf, HTTP_CF_ACCESS_JWT_ASSERTION=forged)).status_code == 403


def test_without_access_configured_the_tunnel_is_shut(tunnelled, rf):
    tunnelled.CF_ACCESS_AUD = ""
    assert answer(through_tunnel(rf, HTTP_CF_ACCESS_JWT_ASSERTION=token())).status_code == 403


def test_the_tunnel_container_itself_is_the_tunnel(tunnelled, rf):
    """cloudflared is pointed at the proxy; if it ever reached the app directly it still needs the token."""
    direct = rf.get("/", REMOTE_ADDR=TUNNEL, HTTP_X_FORWARDED_FOR="10.0.60.5")
    assert tunnel.via_tunnel(direct) and answer(direct).status_code == 403


def test_the_lan_is_as_before(tunnelled, rf):
    lan = rf.get("/", REMOTE_ADDR=PROXY, HTTP_X_FORWARDED_FOR="10.0.60.5")
    assert not tunnel.via_tunnel(lan) and answer(lan) == "ok", "no token needed from the LAN"
    outside = rf.get("/", REMOTE_ADDR=PROXY, HTTP_X_FORWARDED_FOR="203.0.113.7")
    assert answer(outside).status_code == 403, "the LAN allowlist still holds for the proxy's own listener"


def test_a_client_cannot_claim_the_tunnel(tunnelled, rf):
    """Only the proxy writes the last hop; a client that wrote the tunnel's address earlier gains nothing, and
    a request that did not come from the proxy is not read for hops at all."""
    claimed = rf.get("/", REMOTE_ADDR=PROXY, HTTP_X_FORWARDED_FOR=f"{TUNNEL}, 10.0.60.5")
    assert not tunnel.via_tunnel(claimed)
    stranger = rf.get("/", REMOTE_ADDR="10.0.60.9", HTTP_X_FORWARDED_FOR=f"203.0.113.7, {TUNNEL}")
    assert not tunnel.via_tunnel(stranger)


def test_the_client_address_is_the_one_cloudflare_saw(tunnelled, rf):
    req = through_tunnel(rf, client="198.51.100.4")
    assert client_ip(req) == "198.51.100.4"
    tunnelled.TUNNEL_IP_ALLOWLIST = ["198.51.100.0/24"]
    ok = through_tunnel(rf, client="198.51.100.4", HTTP_CF_ACCESS_JWT_ASSERTION=token())
    far = through_tunnel(rf, client="203.0.113.7", HTTP_CF_ACCESS_JWT_ASSERTION=token())
    assert answer(ok) == "ok" and answer(far).status_code == 403


def test_without_a_tunnel_nothing_changes(settings, rf):
    settings.TUNNEL_IP = ""
    settings.TRUSTED_PROXIES, settings.ADMIN_IP_ALLOWLIST = [f"{PROXY}/32"], ["10.0.0.0/8"]
    assert not tunnel.via_tunnel(through_tunnel(rf))
    assert answer(rf.get("/", REMOTE_ADDR=PROXY, HTTP_X_FORWARDED_FOR="10.0.60.5")) == "ok"


def test_the_public_name_is_allowed_and_trusted(monkeypatch):
    """settings.py: PBNIFY_PUBLIC_HOST joins the allowed hosts and CSRF origins, and links in messages use it."""
    import importlib

    import config.settings as conf

    monkeypatch.setenv("PBNIFY_PUBLIC_HOST", "PBNify.net")
    monkeypatch.setenv("DJANGO_ALLOWED_HOSTS", "10.0.60.11")
    monkeypatch.setenv("SITE_ADDRESS", "https://10.0.60.11")
    monkeypatch.delenv("PLATFORM_URL", raising=False)
    try:
        importlib.reload(conf)
        assert conf.ALLOWED_HOSTS == ["10.0.60.11", "pbnify.net"]
        assert "https://pbnify.net" in conf.CSRF_TRUSTED_ORIGINS
        assert conf.PLATFORM_URL == "https://pbnify.net"
    finally:
        monkeypatch.undo()
        importlib.reload(conf)
