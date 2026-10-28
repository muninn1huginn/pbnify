"""Domain Health & Renewal, inside Costs → Domains: the registry's view, renewing, auto-renew, alerts."""

from datetime import date, timedelta
from decimal import Decimal

import httpx
import pytest
from django.contrib.auth import get_user_model
from django.core.cache import cache
from django.utils import timezone
from rest_framework.test import APIClient

from apps.core.models import ApiQuota, AuditLog, Job
from apps.costs.models import Charge
from apps.domains import health, rdap
from apps.domains.adapters import DomainInfo, FakeRegistrar
from apps.domains.models import Domain, Registrar
from apps.notifications.models import NotificationEvent

pytestmark = pytest.mark.django_db

TODAY = date(2026, 10, 23)
NS = ["aspen.ns.cloudflare.com", "corey.ns.cloudflare.com"]


@pytest.fixture
def admin():
    return get_user_model().objects.create_superuser("root", password="x")


@pytest.fixture
def api(admin):
    c = APIClient()
    c.force_authenticate(admin)
    return c


@pytest.fixture
def domain(fakes):
    d = Domain.objects.create(name="glow.com", registrar=fakes["registrar"], status=Domain.Status.LIVE,
                              expires_at=timezone.localdate() + timedelta(days=200), auto_renew=True,
                              nameservers=NS, renewal_price=Decimal("15.00"), renewal_years=1)  # fmt: skip
    FakeRegistrar._owned[d.name] = DomainInfo(True, d.expires_at, list(NS), True)
    return d


class Registry:
    """An RDAP world: IANA's bootstrap and one registry answering for .com."""

    def __init__(self, answer: dict | None, status: int = 200):
        self.answer, self.status, self.calls = answer, status, 0

    def __call__(self, family, method, url, **kw):
        self.calls += 1
        if url == rdap.BOOTSTRAP_URL:
            return httpx.Response(200, json={"services": [[["com", "net"], ["https://rdap.verisign.com/com/v1/"]]]})
        assert url == "https://rdap.verisign.com/com/v1/domain/glow.com" and family == "rdap"
        return httpx.Response(self.status, json=self.answer or {})


def registry(monkeypatch, answer=None, status=200, statuses=("client transfer prohibited",), ns=NS, expires=None):
    cache.delete(rdap.BOOTSTRAP_KEY)
    body = answer if answer is not None else {
        "status": list(statuses), "nameservers": [{"ldhName": n.upper() + "."} for n in ns],
        "events": [{"eventAction": "expiration", "eventDate": f"{expires}T04:00:00Z"}] if expires else [],
    }  # fmt: skip
    fake = Registry(body, status)
    monkeypatch.setattr(rdap.http, "request", fake)
    return fake


# --- one definition of the lifecycle ---------------------------------------------------------------------------


def test_lapsing_and_expired_are_one_definition(fakes):
    d = Domain(name="a.com", status=Domain.Status.LIVE, expires_at=TODAY + timedelta(days=30), auto_renew=False)
    assert d.registered and d.days_left(TODAY) == 30 and d.lapsing(TODAY) and not d.expired(TODAY)
    d.auto_renew = True
    assert not d.lapsing(TODAY), "auto-renew on renews itself"
    d.expires_at = TODAY - timedelta(days=1)
    assert d.expired(TODAY) and not d.lapsing(TODAY)
    d.status = Domain.Status.CANDIDATE
    assert not d.expired(TODAY) and not d.registered


# --- the registry's view ---------------------------------------------------------------------------------------


def test_a_healthy_domain(domain, monkeypatch):
    fake = registry(monkeypatch, expires=domain.expires_at)
    h = health.check(domain)
    assert h["state"] == "ok" and h["problems"] == [] and h["nameservers"] == NS
    assert h["statuses"] == ["client transfer prohibited"] and h["registry_expires_at"] == str(domain.expires_at)
    health.check(domain)
    assert fake.calls == 3, "the bootstrap is read once and cached"


@pytest.mark.parametrize(("statuses", "ns", "code"), [
    (["client hold", "client transfer prohibited"], NS, "client_hold"),
    (["redemption period"], NS, "redemption_period"),
    (["client transfer prohibited"], ["ns1.parking.example"], "nameservers"),
])  # fmt: skip
def test_what_puts_a_domain_at_risk_is_an_incident_until_it_is_well(domain, monkeypatch, statuses, ns, code):
    registry(monkeypatch, statuses=statuses, ns=ns)
    h = health.check(domain)
    assert h["state"] == "critical" and code in {p["code"] for p in h["problems"]}
    event = NotificationEvent.objects.get(event_type="domains.at_risk")
    assert event.is_incident and event.resolved_at is None
    registry(monkeypatch)
    assert health.check(domain)["state"] == "ok"
    event.refresh_from_db()
    assert event.resolved_at is not None and NotificationEvent.objects.filter(event_type="domains.recovered").exists()


def test_warnings_unknowns_and_a_domain_the_registry_does_not_know(domain, monkeypatch):
    registry(monkeypatch, statuses=["active"], expires=domain.expires_at + timedelta(days=365))
    h = health.check(domain)
    assert h["state"] == "warning" and {p["code"] for p in h["problems"]} == {"unlocked", "expiry_mismatch"}
    registry(monkeypatch, status=404)
    assert health.check(domain)["problems"][0]["code"] == "not_registered"
    registry(monkeypatch, status=503)
    h = health.check(domain)
    assert h["state"] == "unknown" and "503" in h["error"]
    assert not NotificationEvent.objects.filter(event_type="domains.recovered").exists(), "not asked: not well"


def test_the_hourly_run_waits_for_the_rate_limit_and_takes_the_longest_unchecked_first(domain, fakes, monkeypatch):
    from apps.core.ratelimit import RateLimited

    other = Domain.objects.create(name="aaa.com", registrar=fakes["registrar"], status=Domain.Status.LIVE)
    fresh = Domain.objects.create(name="fresh.com", registrar=fakes["registrar"], status=Domain.Status.LIVE,
                                  health={"checked_at": timezone.now().isoformat()})  # fmt: skip
    Domain.objects.filter(pk=domain.pk).update(health={"checked_at": "2026-01-01T00:00:00+00:00"})
    asked, refusals = [], [RateLimited("rdap", 0.01)]

    def check(d):
        if refusals:
            raise refusals.pop()  # the minute's budget is spent: the same domain once it is free
        asked.append(d.name)
        Domain.objects.filter(pk=d.pk).update(health={"checked_at": timezone.now().isoformat()})
        return {"state": "ok"}

    monkeypatch.setattr(health, "check", check)
    monkeypatch.setattr(health.time, "sleep", lambda s: None)
    assert health.check_all() == {"ok": 2}
    assert asked == ["aaa.com", "glow.com"], "never checked, then the oldest; one checked today is not due"
    assert health.check_all() == {}, "the next hour finds nothing due"
    Domain.objects.filter(pk=fresh.pk).update(health={})
    assert health.check_all(budget=0) == {"left": 1}, "out of time: what is left waits for the next hour"


def test_expired_with_auto_renew_is_critical_without_the_registry(domain, monkeypatch):
    Domain.objects.filter(pk=domain.pk).update(expires_at=timezone.localdate() - timedelta(days=3))
    domain.refresh_from_db()
    registry(monkeypatch, status=503)
    h = health.check(domain)
    assert h["state"] == "critical" and "auto-renew did not renew it" in h["problems"][0]["message"]


def test_expiry_alerts_are_only_for_domains_that_will_be_lost(domain, fakes):
    from apps.monitoring.models import Alert
    from apps.monitoring.tasks import check_domain_expiry

    soon = timezone.localdate() + timedelta(days=5)
    Domain.objects.filter(pk=domain.pk).update(expires_at=soon)  # auto-renew on: renews itself
    Domain.objects.create(name="lost.com", registrar=fakes["registrar"], status=Domain.Status.LIVE, expires_at=soon,
                          auto_renew=False)  # fmt: skip
    check_domain_expiry()
    assert {tuple(a.affected) for a in Alert.objects.all()} == {("lost.com",)}


# --- renewing and auto-renew -----------------------------------------------------------------------------------


def test_renewing_pays_once_records_it_and_moves_the_expiry(domain, api, admin):
    before = domain.expires_at
    r = api.post(f"/api/costs/domains/{domain.pk}/renew/", {"years": 2}, format="json")
    assert r.status_code == 200, r.json()
    job = Job.objects.get(pk=r.json()["job"])
    assert job.status == Job.Status.SUCCEEDED and job.started_by == admin
    domain.refresh_from_db()
    assert domain.expires_at == before + timedelta(days=730)
    c = Charge.objects.get(bucket="domains")
    assert (c.kind, c.amount, c.ref) == ("renewal", Decimal("30.00"), f"domain:{domain.pk}:renew:{before}:2")
    assert AuditLog.objects.get(kind=AuditLog.Kind.RENEWAL).amount == Decimal("30.00")
    assert NotificationEvent.objects.filter(event_type="domains.renewed").exists()
    # a retried step finds the charge recorded: never twice
    from apps.domains.renewal import renew_step

    FakeRegistrar._owned[domain.name].expires_at = before
    Domain.objects.filter(pk=domain.pk).update(expires_at=before)
    renew_step(type("Ctx", (), {"job": job, "log": lambda self, m: None})())
    assert Charge.objects.count() == 1


def test_renewals_are_refused_by_budget_rights_and_registrar(domain, api, fakes, settings):
    ApiQuota.objects.create(bucket="domains", monthly_limit=Decimal("10"))
    r = api.post(f"/api/costs/domains/{domain.pk}/renew/", {"years": 1}, format="json")
    assert r.status_code == 400 and "Budget 'domains' exhausted" in r.json()["detail"]
    ApiQuota.objects.all().delete()
    real = Registrar.objects.create(name="nc", api_type="namecheap")
    other = Domain.objects.create(name="nc.com", registrar=real, status=Domain.Status.LIVE, purchase_price=10)
    r = api.post("/api/costs/domains/renew/", {"ids": [domain.pk, other.pk], "years": 1}, format="json").json()
    assert list(r["jobs"]) == ["glow.com"] and "PAID_OPERATIONS_ENABLED" in r["refused"]["nc.com"]
    assert api.post(f"/api/costs/domains/{domain.pk}/renew/", {"years": 11}, format="json").status_code == 400
    operator = APIClient()
    operator.force_authenticate(get_user_model().objects.create_user("op", password="x", is_staff=True))
    assert operator.post(f"/api/costs/domains/{domain.pk}/renew/", {"years": 1}, format="json").status_code == 403


def test_auto_renew_is_switched_where_the_registrar_can(domain, api):
    r = api.post(f"/api/costs/domains/{domain.pk}/auto-renew/", {"on": False}, format="json")
    assert r.json() == {"auto_renew": False} and FakeRegistrar._owned[domain.name].auto_renew is False
    hostinger = Registrar.objects.create(name="h", api_type="hostinger")
    other = Domain.objects.create(name="h.com", registrar=hostinger, status=Domain.Status.LIVE)
    r = api.post(f"/api/costs/domains/{other.pk}/auto-renew/", {"on": False}, format="json")
    assert r.status_code == 400 and "panel" in r.json()["detail"]


def test_the_domains_tab_carries_health_and_what_can_be_done(domain, api, monkeypatch):
    registry(monkeypatch, statuses=["client hold"])
    assert api.post("/api/costs/domains/check/", {"ids": [domain.pk]}, format="json").json()["health"]["glow.com"][
        "state"] == "critical"  # fmt: skip
    hostinger = Registrar.objects.create(name="h", api_type="hostinger")
    Domain.objects.create(name="h.com", registrar=hostinger, status=Domain.Status.LIVE)
    body = api.get("/api/costs/domains/").json()
    rows = {r["name"]: r for r in body["rows"]}
    assert rows["glow.com"]["health"] == "critical" and rows["glow.com"]["can_renew"]
    assert rows["glow.com"]["can_set_auto_renew"] and not rows["h.com"]["can_renew"]
    assert rows["h.com"]["health"] is None and body["totals"]["at_risk"] == 1
    assert api.get("/api/costs/").json()["quality"]["at_risk_domains"] == ["glow.com"]
