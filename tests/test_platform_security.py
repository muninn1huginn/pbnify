"""Operator sign-in: lockout after failures, the authenticator-app second factor, admin behind the same door."""

import time

import pyotp
import pytest
from django.contrib.auth import get_user_model
from django.core.cache import cache
from rest_framework.test import APIClient

from apps.core.models import AuditLog

pytestmark = pytest.mark.django_db


@pytest.fixture(autouse=True)
def fresh_cache():
    cache.clear()
    yield
    cache.clear()


@pytest.fixture
def staff(db):
    return get_user_model().objects.create_user("op", password="pw-12345", is_staff=True, is_superuser=True)


def sign_in(client, **extra):
    client.get("/api/auth/me/")
    return client.post("/api/auth/login/", {"username": "op", "password": "pw-12345", **extra}, format="json")


def code_at(secret, offset=0):
    return pyotp.TOTP(secret).at(time.time() + offset)


def test_repeated_failures_lock_sign_in(staff, settings):
    c = APIClient()
    for _ in range(settings.LOGIN_MAX_FAILURES):
        assert c.post("/api/auth/login/", {"username": "op", "password": "nope"}, format="json").status_code == 400
    r = sign_in(c)
    assert r.status_code == 429 and "Too many" in r.json()["detail"]  # even the right password waits
    assert sign_in(APIClient(), username="op").status_code == 429  # same address
    events = list(AuditLog.objects.filter(kind="auth").values_list("details__action", flat=True))
    assert events.count("login_failed") == settings.LOGIN_MAX_FAILURES and "login_locked" in events
    failed = AuditLog.objects.filter(kind="auth", details__action="login_failed").first()
    assert failed.details["username"] == "op" and failed.details["ip"] and failed.reason == "password"
    assert "nope" not in str(failed.details), "never the password tried"
    cache.clear()
    sign_in(c)
    c.post("/api/auth/logout/")
    assert AuditLog.objects.filter(kind="auth", details__action="login", actor=staff).exists()
    assert AuditLog.objects.filter(kind="auth", details__action="logout", actor=staff).exists()


def test_authenticator_app_flow(staff):
    c = APIClient()
    assert sign_in(c).json()["otp_enabled"] is False
    setup = c.get("/api/auth/2fa/setup/").json()
    assert setup["uri"].startswith("otpauth://totp/PBNify:op") and "<svg" in setup["qr_svg"]
    assert c.post("/api/auth/2fa/confirm/", {"code": "000000"}, format="json").status_code == 400
    assert c.post("/api/auth/2fa/confirm/", {"code": code_at(setup["secret"])}, format="json").json()["otp_enabled"]
    assert c.get("/api/auth/2fa/setup/").status_code == 409  # a working setup is not replaced silently
    assert AuditLog.objects.filter(details__action="2fa_enabled").exists()

    c.post("/api/auth/logout/")
    r = sign_in(c)
    assert r.status_code == 401 and r.json()["otp_required"]
    assert sign_in(c, code="123456").status_code == 400
    code = code_at(setup["secret"], 30)  # the next step: the current one was used to confirm
    assert sign_in(c, code=code).status_code == 200
    c.post("/api/auth/logout/")
    assert sign_in(c, code=code).status_code == 400  # a code works once

    c2 = APIClient()
    c2.force_authenticate(staff)
    assert c2.post("/api/auth/2fa/disable/", {"password": "wrong", "code": code}, format="json").status_code == 400


def test_required_second_factor_closes_everything_but_its_setup(staff, settings):
    settings.REQUIRE_2FA = True
    c = APIClient()
    me = sign_in(c).json()
    assert me["needs_2fa_setup"] is True
    assert c.get("/api/sites/").status_code == 403
    assert c.get("/admin/").status_code == 302 and c.get("/admin/")["Location"] == "/"
    secret = c.get("/api/auth/2fa/setup/").json()["secret"]
    assert c.post("/api/auth/2fa/confirm/", {"code": code_at(secret)}, format="json").json()["needs_2fa_setup"] is False
    assert c.get("/api/sites/").status_code == 200
    assert c.post("/api/auth/logout/").status_code == 200


def test_admin_has_no_own_sign_in_form(client):
    r = client.get("/admin/login/?next=/admin/")
    assert r.status_code == 302 and r["Location"] == "/login?next=/admin/"


def test_client_address_behind_a_trusted_proxy(settings, rf):
    from apps.core.middleware import client_ip

    req = rf.get("/", REMOTE_ADDR="172.18.0.1", HTTP_X_FORWARDED_FOR="10.8.0.7, 203.0.113.9")
    assert client_ip(req) == "172.18.0.1", "no trusted proxies: the header is ignored"
    settings.TRUSTED_PROXIES = ["172.16.0.0/12"]
    assert client_ip(req) == "203.0.113.9", "the hop the proxy saw, not what the client wrote before it"
    assert client_ip(rf.get("/", REMOTE_ADDR="198.51.100.1", HTTP_X_FORWARDED_FOR="10.8.0.7")) == "198.51.100.1"


def test_allowlist_uses_the_client_address(settings, rf):
    from apps.core.middleware import IPAllowlistMiddleware

    settings.ADMIN_IP_ALLOWLIST, settings.TRUSTED_PROXIES = ["10.8.0.0/24"], ["172.16.0.0/12"]
    mw = IPAllowlistMiddleware(lambda request: "ok")
    assert mw(rf.get("/", REMOTE_ADDR="172.18.0.1", HTTP_X_FORWARDED_FOR="10.8.0.7")) == "ok"
    assert mw(rf.get("/", REMOTE_ADDR="172.18.0.1", HTTP_X_FORWARDED_FOR="10.8.0.7, 203.0.113.9")).status_code == 403


def test_no_admin_route_answers_an_admin_without_the_second_factor(staff, settings):
    """Every route but sign-in and the second factor's own setup refuses an admin who has only a password, however
    the view lists its permissions (a view's permission_classes replace the defaults)."""
    import re

    from tests.test_isolation import OPEN, RULES

    settings.REQUIRE_2FA = True
    c = APIClient()
    assert sign_in(c).json()["needs_2fa_setup"] is True
    answered = []
    for route, methods in RULES.items():
        path = "/" + re.sub(r"\(\?P<\w+>[^)]+\)|<\w+:\w+>", "1", route).replace("^", "").replace("$", "")
        for method, rule in methods.items():
            if rule == OPEN:
                continue
            r = getattr(c, method)(path, {}, format="json")
            if r.status_code != 403:
                answered.append(f"{method.upper()} {path}: {r.status_code}")
    assert not answered, answered


def test_signing_in_and_accepting_an_invite_need_the_csrf_token(staff):
    """Login CSRF: a third-party page must not sign a visitor in to an account it chose."""
    c = APIClient(enforce_csrf_checks=True)
    c.get("/api/auth/me/")
    bare = c.post("/api/auth/login/", {"username": "op", "password": "pw-12345"}, format="json")
    assert bare.status_code == 403 and "CSRF" in bare.json()["detail"]
    token = c.cookies["csrftoken"].value
    ok = c.post("/api/auth/login/", {"username": "op", "password": "pw-12345"}, format="json", HTTP_X_CSRFTOKEN=token)
    assert ok.status_code == 200
    from datetime import timedelta

    from django.utils import timezone

    from apps.api.accounts import _hash
    from apps.core.models import Invite

    Invite.objects.create(token_hash=_hash("t0ken"), created_by=staff, expires_at=timezone.now() + timedelta(days=1))
    anon = APIClient(enforce_csrf_checks=True)
    anon.get("/api/auth/me/")
    body = {"username": "newcomer", "password": "a-long-pass-phrase-1"}
    assert anon.post("/api/auth/invite/t0ken/", body, format="json").status_code == 403
    assert not get_user_model().objects.filter(username="newcomer").exists()
    r = anon.post("/api/auth/invite/t0ken/", body, format="json", HTTP_X_CSRFTOKEN=anon.cookies["csrftoken"].value)
    assert r.status_code == 201, r.json()


def test_console_responses_carry_its_policy_and_previews_keep_their_sandbox(staff, client):
    page = client.get("/api/auth/me/")
    csp = page["Content-Security-Policy"]
    assert "script-src 'self'" in csp and "frame-ancestors 'none'" in csp and "object-src 'none'" in csp
    assert "camera=()" in page["Permissions-Policy"]
    from apps.api.preview import SANDBOX_CSP, _serve  # noqa: F401 - a preview sets its own policy first

    assert SANDBOX_CSP.startswith("sandbox")


def test_exports_and_provider_checks_are_rate_limited_per_user(staff, settings):
    settings.REST_FRAMEWORK = {**settings.REST_FRAMEWORK, "DEFAULT_THROTTLE_RATES": {"heavy": "3/min"}}
    from rest_framework.settings import api_settings
    from rest_framework.throttling import SimpleRateThrottle

    SimpleRateThrottle.THROTTLE_RATES = api_settings.DEFAULT_THROTTLE_RATES
    try:
        api = APIClient()
        api.force_authenticate(staff)
        codes = [api.get("/api/domains/export/").status_code for _ in range(4)]
        assert codes == [200, 200, 200, 429]
        assert api.get("/api/domains/").status_code == 200, "the rest of the API is not limited"
        other = get_user_model().objects.create_user("op2", password="x", is_staff=True, is_superuser=True)
        api.force_authenticate(other)
        assert api.get("/api/jobs/export/").status_code == 200, "per user"
    finally:
        SimpleRateThrottle.THROTTLE_RATES = api_settings.DEFAULT_THROTTLE_RATES


def test_missing_static_file_is_never_cached(client):
    """A 404 for a bundle (the old web during a deploy) must not stick in Cloudflare or the browser."""
    resp = client.get("/static/assets/index-Missing1.js")
    assert resp.status_code == 404
    assert resp["Cache-Control"] == "no-store"


def test_spa_index_is_revalidated(client, settings, tmp_path):
    (tmp_path / "index.html").write_text("<!doctype html><div id=root></div>")
    settings.FRONTEND_DIST = tmp_path
    resp = client.get("/")
    assert resp.status_code == 200
    assert resp["Cache-Control"] == "no-cache"
