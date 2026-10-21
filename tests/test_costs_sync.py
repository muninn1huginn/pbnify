"""Costs from the providers' APIs: domain expiry, auto-renew and renewal prices; hosting charges and plan prices."""

from datetime import date, timedelta
from decimal import Decimal
from urllib.parse import parse_qs

import httpx
import pytest
from django.contrib.auth import get_user_model
from django.utils import timezone
from rest_framework.test import APIClient

from apps.core import http
from apps.core.models import AuditLog
from apps.domains.adapters import DynadotRegistrar, HostingerRegistrar, NamecheapRegistrar
from apps.domains.models import Domain, Registrar
from apps.domains.sync import sync_registrar, yearly
from apps.infra.billing import sync_provider
from apps.infra.models import HostingProvider, Server

pytestmark = pytest.mark.django_db
NC = 'xmlns="http://api.namecheap.com/xml.response"'


@pytest.fixture
def transport():
    calls = []

    def install(handler):
        def wrapped(request):
            calls.append(request)
            return handler(request)

        http.TRANSPORT_OVERRIDE = httpx.MockTransport(wrapped)
        return calls

    yield install
    http.TRANSPORT_OVERRIDE = None


def admin():
    c = APIClient()
    c.force_authenticate(get_user_model().objects.create_superuser("root", password="pw-12345"))
    return c


# --- registrars -------------------------------------------------------------------------------------------
PORTFOLIO = [
    {"id": 1, "domain": "pclightning.com", "type": "domain", "status": "active", "expires_at": "2027-06-27T16:46:16Z"},
    {"id": 2, "domain": "glow.com", "type": "domain", "status": "active", "expires_at": "2027-06-27T16:48:23Z"},
    {"id": 3, "domain": "plinko.de", "type": "domain", "status": "active", "expires_at": "2027-01-31T23:59:59Z"},
    {"id": 4, "domain": "twin-a.com", "type": "domain", "status": "active", "expires_at": "2028-01-01T00:00:00Z"},
    {"id": 5, "domain": "twin-b.com", "type": "domain", "status": "active", "expires_at": "2028-01-01T00:00:00Z"},
    {"id": 6, "domain": "gone.com", "type": "domain", "status": "deleted", "expires_at": None},
]
SUBSCRIPTIONS = [
    {"name": ".COM Domain", "status": "non_renewing", "billing_period": 1, "billing_period_unit": "year",
     "currency_code": "USD", "renewal_price": 2019, "is_auto_renewed": False, "expires_at": "2027-06-27T16:46:16Z"},
    {"name": ".COM Domain", "status": "active", "billing_period": 2, "billing_period_unit": "year",
     "currency_code": "USD", "renewal_price": 4038, "is_auto_renewed": True, "expires_at": "2027-06-27T16:48:23Z"},
    {"name": ".DE Domain", "status": "non_renewing", "billing_period": 1, "billing_period_unit": "year",
     "currency_code": "USD", "renewal_price": 1399, "is_auto_renewed": False, "expires_at": "2027-01-31T23:59:59Z"},
    # two .com subscriptions with the same expiry: which is which cannot be told
    {"name": ".COM Domain", "billing_period": 1, "billing_period_unit": "year", "renewal_price": 1000,
     "is_auto_renewed": True, "expires_at": "2028-01-01T00:00:00Z"},
    {"name": ".COM Domain", "billing_period": 1, "billing_period_unit": "year", "renewal_price": 3000,
     "is_auto_renewed": False, "expires_at": "2028-01-01T00:00:00Z"},
    {"name": "VPS KVM 2", "billing_period": 1, "billing_period_unit": "month", "renewal_price": 999,
     "expires_at": "2027-06-27T16:46:16Z"},
]  # fmt: skip


def hostinger_handler(req):
    assert req.headers["Authorization"] == "Bearer tok"
    if req.url.path == "/api/domains/v1/portfolio":
        return httpx.Response(200, json=PORTFOLIO)
    if req.url.path == "/api/billing/v1/subscriptions":
        return httpx.Response(200, json=SUBSCRIPTIONS)
    return httpx.Response(404, json={"message": "Not found"})


def hostinger_registrar():
    return Registrar.objects.create(name="Hostinger main", api_type="hostinger", credentials={"api_token": "tok"})


def test_hostinger_portfolio_matches_subscriptions_by_tld_and_expiry(transport):
    calls = transport(hostinger_handler)
    got = {d.name: d for d in HostingerRegistrar(hostinger_registrar()).portfolio()}
    assert set(got) == {"pclightning.com", "glow.com", "plinko.de", "twin-a.com", "twin-b.com"}
    pc = got["pclightning.com"]
    assert (pc.expires_at, pc.auto_renew, pc.renewal_price, pc.renewal_years) == (
        date(2027, 6, 27), False, Decimal("20.19"), 1)  # fmt: skip
    assert (got["glow.com"].auto_renew, got["glow.com"].renewal_price, got["glow.com"].renewal_years) == (
        True, Decimal("40.38"), 2)  # fmt: skip
    assert got["plinko.de"].renewal_price == Decimal("13.99")
    for twin in ("twin-a.com", "twin-b.com"):  # ambiguous: expiry kept, no price and no guess about auto-renew
        assert got[twin].expires_at == date(2028, 1, 1)
        assert got[twin].renewal_price is None and got[twin].auto_renew is None
    assert {c.method for c in calls} == {"GET"}, "a sync only reads"


def test_namecheap_portfolio_reads_list_pages_and_renewal_prices(transport):
    def handler(req):
        q = parse_qs(req.content.decode())
        cmd = q["Command"][0]
        if cmd == "namecheap.domains.getList":
            page = q["Page"][0]
            rows = ('<Domain Name="Glow.com" Expires="03/15/2027" AutoRenew="true"/>' if page == "1"
                    else '<Domain Name="glow.io" Expires="11/02/2026" AutoRenew="false"/>')  # fmt: skip
            body = f"<DomainGetListResult>{rows}</DomainGetListResult><Paging><TotalItems>2</TotalItems></Paging>"
        elif cmd == "namecheap.users.getPricing":
            assert q["ActionName"] == ["RENEW"]
            body = ('<UserGetPricingResult><ProductType Name="domains"><ProductCategory Name="renew">'
                    '<Product Name="com"><Price Duration="1" DurationType="YEAR" Price="15.98" YourPrice="14.58"/>'
                    '<Price Duration="2" DurationType="YEAR" Price="31.96" YourPrice="29.16"/></Product>'
                    "</ProductCategory></ProductType></UserGetPricingResult>")  # fmt: skip
        else:
            raise AssertionError(cmd)
        return httpx.Response(200, text=f'<ApiResponse Status="OK" {NC}><Errors/><CommandResponse>{body}'
                                        "</CommandResponse></ApiResponse>")  # fmt: skip

    transport(handler)
    creds = {"api_user": "me", "api_key": "k", "client_ip": "203.0.113.1"}
    reg = Registrar.objects.create(name="nc", api_type="namecheap", credentials=creds)
    got = {d.name: d for d in NamecheapRegistrar(reg).portfolio()}
    assert got["glow.com"].expires_at == date(2027, 3, 15) and got["glow.com"].auto_renew is True
    assert got["glow.com"].renewal_price == Decimal("14.58") and got["glow.com"].renewal_years == 1
    assert got["glow.io"].auto_renew is False and got["glow.io"].renewal_price is None


def test_sync_updates_tracked_domains_and_lists_the_rest(transport):
    transport(hostinger_handler)
    reg = hostinger_registrar()
    pc = Domain.objects.create(name="pclightning.com", registrar=reg, status="live", auto_renew=True,
                               purchase_price=Decimal("9.99"))  # fmt: skip
    Domain.objects.create(name="lost.com", registrar=reg, status="live")
    r = sync_registrar(reg)
    assert r["ok"] and r["updated"] == 1 and r["changed"] == 1
    assert r["not_in_platform"] == ["glow.com", "plinko.de", "twin-a.com", "twin-b.com"]
    assert r["missing_at_registrar"] == ["lost.com"]
    pc.refresh_from_db()
    assert pc.auto_renew is False and pc.expires_at == date(2027, 6, 27)
    assert pc.renewal_price == Decimal("20.19") and pc.renewal_years == 1 and pc.registrar_synced_at
    assert yearly(pc) == Decimal("20.19"), "the registrar's renewal price wins over the purchase price"
    log = AuditLog.objects.get(details__action="domains_synced")
    assert log.details["changes"][0]["auto_renew"] == ["True", "False"]
    reg.refresh_from_db()
    assert reg.last_sync["updated"] == 1
    assert sync_registrar(reg)["changed"] == 0, "nothing new the second time"


def test_sync_reports_registrars_it_cannot_read():
    dyn = Registrar.objects.create(name="dyn", api_type="dynadot", credentials={"api_key": "k"})
    assert isinstance(dyn.adapter(), DynadotRegistrar)
    r = sync_registrar(dyn)
    assert r["ok"] is False and r["unsupported"] and "cannot list" in r["error"]
    hs = Registrar.objects.create(name="hs", api_type="hostinger", credentials={})
    assert "missing credential" in sync_registrar(hs)["error"]


def test_costs_use_registrar_prices_and_flag_lapsing_domains(transport):
    transport(hostinger_handler)
    reg = hostinger_registrar()
    soon = timezone.localdate() + timedelta(days=20)
    Domain.objects.create(name="pclightning.com", registrar=reg, status="live")
    Domain.objects.create(name="glow.com", registrar=reg, status="live")
    c = admin()
    r = c.post("/api/costs/sync/", format="json").json()
    assert r["sync"]["registrars"][0]["updated"] == 2
    # pclightning: 20.19 a year; glow: 40.38 per 2 years
    assert r["summary"]["domains_yearly"] == "40.38" and r["quality"]["unpriced_domains"] == 0
    rows = {d["name"]: d for d in c.get("/api/costs/domains/").json()["rows"]}
    assert [rows[n]["price_source"] for n in ("glow.com", "pclightning.com")] == ["registrar", "registrar"]
    assert rows["glow.com"]["yearly_cost"] == "20.19" and rows["glow.com"]["renewal_years"] == 2
    Domain.objects.filter(name="pclightning.com").update(expires_at=soon)
    r = c.get("/api/costs/").json()
    assert [d["name"] for d in r["lapsing"]] == ["pclightning.com"] and r["lapsing"][0]["renewal_price"] == "20.19"
    month = next(f for f in r["forecast"] if f["month"] == soon.replace(day=1).isoformat())
    assert month["domains_manual"] == "20.19" and month["domains_auto"] == "0.00", "at risk, not committed"
    assert r["summary"]["at_risk_12_months"] == "20.19"


# --- hosting ----------------------------------------------------------------------------------------------
def test_vultr_and_digitalocean_billing_and_plan_prices(transport):
    def handler(req):
        p = req.url.path
        if p == "/v2/account":
            return httpx.Response(200, json={"account": {"balance": -25.5, "pending_charges": 3.17}})
        if p == "/v2/instances/abc":
            return httpx.Response(200, json={"instance": {"id": "abc", "plan": "vc2-1c-1gb"}})
        if p == "/v2/plans":
            return httpx.Response(200, json={"plans": [{"id": "vc2-1c-1gb", "monthly_cost": 6}]})
        if p == "/v2/customers/my/balance":
            return httpx.Response(200, json={"month_to_date_usage": "4.02", "account_balance": "-10.00"})
        if p == "/v2/droplets/77":
            return httpx.Response(200, json={"droplet": {"id": 77, "size": {"price_monthly": 12}}})
        return httpx.Response(404, json={})

    transport(handler)
    vultr = HostingProvider.objects.create(name="v", api_type="vultr", credentials={"api_token": "t"})
    do = HostingProvider.objects.create(name="d", api_type="digitalocean", credentials={"api_token": "t"})
    assert vultr.adapter().billing() == {"month_to_date": "3.17", "credit": "25.50", "currency": "USD"}
    assert do.adapter().billing() == {"month_to_date": "4.02", "credit": "10.00", "currency": "USD"}
    assert vultr.adapter().server_monthly_cost("abc") == Decimal("6")
    assert do.adapter().server_monthly_cost("77") == Decimal("12")
    assert vultr.adapter().server_monthly_cost("missing") is None

    server = Server.objects.create(provider=vultr, name="n1", provider_server_id="abc", monthly_cost=Decimal("5"))
    r = sync_provider(vultr)
    assert r["ok"] and r["repriced"] == [{"server": "n1", "old": "5.00", "new": "6"}]
    server.refresh_from_db()
    assert server.monthly_cost == Decimal("6")
    sync_provider(do)
    costs = admin().get("/api/costs/").json()
    assert costs["summary"]["billed_month_to_date"] == "7.19"


def test_own_servers_take_a_cost_by_hand(fakes):
    own = HostingProvider.objects.create(name="own", api_type="manual")
    server = Server.objects.create(provider=own, name="lxc", ssh_host="10.0.60.20", status=Server.Status.ACTIVE)
    c = admin()
    r = c.post(f"/api/servers/{server.pk}/cost/", {"monthly_cost": "7.5"}, format="json")
    assert r.status_code == 200 and r.json()["monthly_cost"] == "7.50"
    assert c.post(f"/api/servers/{server.pk}/cost/", {"monthly_cost": "x"}, format="json").status_code == 400
    assert c.post(f"/api/servers/{server.pk}/cost/", {"monthly_cost": "-1"}, format="json").status_code == 400
    assert AuditLog.objects.get(details__action="server_cost").details == {"action": "server_cost", "old": "0.00",
                                                                           "new": "7.50"}  # fmt: skip
    assert sync_provider(own)["unsupported"]


def test_hostinger_reads_every_page_if_its_api_paginates(transport):
    pages = {1: PORTFOLIO[:2], 2: PORTFOLIO[2:4], 3: PORTFOLIO[4:]}

    def handler(req):
        if req.url.path == "/api/domains/v1/portfolio":
            page = int(req.url.params.get("page", 1))
            return httpx.Response(200, json={"data": pages[page], "meta": {"current_page": page, "last_page": 3}})
        return hostinger_handler(req)

    transport(handler)
    got = HostingerRegistrar(hostinger_registrar()).portfolio()
    assert len(got) == 5, "all three pages, the deleted domain left out"
