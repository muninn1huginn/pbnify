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
