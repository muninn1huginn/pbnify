"""Egress proxies: routes for a purpose, the pool's rotation and per-route rest, the providers API for proxies."""

import asyncio

import httpx
import pytest
from django.contrib.auth import get_user_model
from django.core.exceptions import ValidationError
from rest_framework.test import APIClient

from apps.core import ratelimit
from apps.infra.egress import AsyncPool, Route, proxy_url, routes_for, scrub
from apps.infra.models import EgressProxy
from apps.wayback import cdx


def proxy(name="p1", purposes=("archive_org",), **kw):
    creds = kw.pop("credentials", {"host": "198.51.100.7", "port": "3128", "username": "u", "password": "p"})
    return EgressProxy.objects.create(name=name, purposes=list(purposes), credentials=creds, **kw)


@pytest.mark.django_db
def test_routes_without_proxies_are_the_platforms_own_address():
    assert [r.key for r in routes_for("archive_org")] == ["archive_org"]
    with pytest.raises(ValueError):
        routes_for("nope")


@pytest.mark.django_db
def test_routes_are_the_active_complete_proxies_for_the_purpose():
    a = proxy("a", requests_per_minute=30)
    b = proxy("b", api_type="socks5")
    proxy("off", is_active=False)
    proxy("other", purposes=[])
    proxy("noport", credentials={"host": "198.51.100.9"})
    routes = routes_for("archive_org")
    assert [r.key for r in routes] == [f"archive_org@proxy:{a.pk}", f"archive_org@proxy:{b.pk}"]
    assert routes[0].per_minute == 30 and routes[1].proxy_url.startswith("socks5://")


def test_proxy_url_encodes_credentials_and_scrub_removes_them():
    p = EgressProxy(
        api_type="http", credentials={"host": "2001:db8::1", "port": 8080, "username": "a@b", "password": "p:/@"}
    )
    url = proxy_url(p)
    assert url == "http://a%40b:p%3A%2F%40@[2001:db8::1]:8080"
    assert scrub(f"ConnectError: {url} refused") == "ConnectError: http://***@[2001:db8::1]:8080 refused"


def test_proxy_clean_rejects_bad_port_host_and_purpose():
    ok = {"host": "proxy.example.net", "port": "1080"}
    EgressProxy(name="x", credentials=ok, purposes=["archive_org"]).clean()
    for creds, purposes in [
        ({"host": "proxy.example.net", "port": "70000"}, ["archive_org"]),
        ({"host": "bad host!", "port": "1080"}, ["archive_org"]),
        (ok, ["seo"]),
        (ok, "archive_org"),
    ]:
        with pytest.raises(ValidationError):
            EgressProxy(name="x", credentials=creds, purposes=purposes).clean()


def _pool(handlers: dict[str, object], per_minute=None):
    routes = [
        Route(f"archive_org@proxy:{i}", name, f"http://{name}:1", per_minute, i) for i, name in enumerate(handlers)
    ]
    return AsyncPool(routes, lambda r: httpx.AsyncClient(transport=httpx.MockTransport(handlers[r.label])))


def test_pool_alternates_routes_and_respects_each_budget():
    ok = lambda request: httpx.Response(200)  # noqa: E731

    async def run():
        async with _pool({"a": ok, "b": ok}, per_minute=2) as pool:
            got = [(await pool.acquire())[0].label for _ in range(4)]
            with pytest.raises(ratelimit.RateLimited):
                await pool.acquire(max_wait=0)
            return got, pool.sent

    got, sent = asyncio.run(run())
    assert got == ["a", "b", "a", "b"] and sent == {"a": 2, "b": 2}


def test_resting_route_is_skipped():
    ok = lambda request: httpx.Response(200)  # noqa: E731

    async def run():
        async with _pool({"a": ok, "b": ok}) as pool:
            pool.rest(pool.routes[0], 60, "429")
            return [(await pool.acquire())[0].label for _ in range(3)]

    assert asyncio.run(run()) == ["b", "b", "b"]


def test_429_rests_only_the_route_that_got_it(settings):
    settings.WAYBACK_MAX_RETRIES = 2

    async def run():
        pool = _pool(
            {
                "a": lambda r: httpx.Response(429, headers={"Retry-After": "30"}),
                "b": lambda r: httpx.Response(200, text="ok"),
            }
        )
        async with pool:
            resp = await cdx.archive_get(pool, "https://web.archive.org/web/2020/x")
            return resp, pool

    resp, pool = asyncio.run(run())
    assert resp.status_code == 200 and pool.sent == {"a": 1, "b": 1}
    with pytest.raises(ratelimit.RateLimited):
        ratelimit.acquire(pool.routes[0].key)
    ratelimit.acquire(pool.routes[1].key, limit=60)
    ratelimit.acquire("archive_org")  # the platform's own address is untouched


def test_dead_proxy_rests_and_the_retry_takes_another(settings, monkeypatch):
    settings.WAYBACK_MAX_RETRIES = 2
    real_sleep = asyncio.sleep
    monkeypatch.setattr(asyncio, "sleep", lambda s: real_sleep(0))

    def refuse(request):
        raise httpx.ConnectError("http://u:secret@a:1 refused", request=request)

    async def run():
        pool = _pool({"a": refuse, "b": lambda r: httpx.Response(200, text="ok")})
        async with pool:
            return await cdx.archive_get(pool, "https://web.archive.org/web/2020/x"), pool

    resp, pool = asyncio.run(run())
    assert resp.status_code == 200 and pool.sent == {"a": 1, "b": 1}
    with pytest.raises(ratelimit.RateLimited):
        ratelimit.acquire(pool.routes[0].key)


# --- providers API -------------------------------------------------------------------------------
@pytest.fixture
def admin_api(db):
    c = APIClient()
    c.force_authenticate(get_user_model().objects.create_user("boss", password="pw", is_staff=True, is_superuser=True))
    return c


@pytest.mark.django_db
def test_proxy_is_a_provider_kind_with_write_only_password(admin_api):
    r = admin_api.post("/api/providers/", {"kind": "proxy", "name": "dc-1", "api_type": "socks5"}, format="json")
    assert r.status_code == 201
    pk = r.json()["id"]
    r = admin_api.patch(f"/api/providers/proxy/{pk}/", {
        "credentials": {"host": "198.51.100.7", "port": "1080", "username": "u", "password": "SECRET"},
        "purposes": ["archive_org"], "requests_per_minute": 45,
    }, format="json")  # fmt: skip
    body = r.json()
    assert r.status_code == 200 and body["complete"] and body["credentials"]["password"] == ""
    assert body["purposes"] == ["archive_org"] and body["requests_per_minute"] == 45
    assert "paid_operations_enabled" not in body and body["health"] == "unchecked"
    assert [r.key for r in routes_for("archive_org")] == [f"archive_org@proxy:{pk}"]
    listing = admin_api.get("/api/providers/").json()
    assert {"value": "archive_org", "label": listing["purposes"][0]["label"]} in listing["purposes"]
    assert admin_api.patch(f"/api/providers/proxy/{pk}/", {"purposes": ["seo"]}, format="json").status_code == 400
    assert admin_api.patch(f"/api/providers/proxy/{pk}/", {"requests_per_minute": 0}, format="json").status_code == 400


@pytest.mark.django_db
def test_operators_do_not_see_proxies():
    proxy("hidden")
    op = APIClient()
    op.force_authenticate(get_user_model().objects.create_user("op", password="pw", is_staff=True))
    assert all(p["kind"] != "proxy" for p in op.get("/api/providers/").json()["providers"])


@pytest.mark.django_db
def test_failed_check_does_not_store_credentials(admin_api, monkeypatch):
    p = proxy("leaky")

    def boom(self):
        raise RuntimeError("tunnel to http://u:p@198.51.100.7:3128 failed")

    monkeypatch.setattr("apps.infra.egress.ProxyAdapter.verify", boom)
    body = admin_api.post(f"/api/providers/proxy/{p.pk}/check/").json()
    assert body["health"] == "failing" and "u:p@" not in body["last_check"]["error"]
