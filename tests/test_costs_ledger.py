"""The Costs ledger and its analytics: allocation of server bills to projects, the 12-month forecast, the tabs."""

from datetime import timedelta
from decimal import Decimal

import pytest
from django.contrib.auth import get_user_model
from django.utils import timezone
from rest_framework.test import APIClient

from apps.costs.overview import SHARED as UNALLOCATED
from apps.costs.overview import build
from apps.domains.models import Domain
from apps.infra.models import HostingProvider, Server
from apps.projects.models import Project
from apps.sites.models import Site

pytestmark = pytest.mark.django_db


@pytest.fixture
def network(make_site):
    """Two projects sharing a $12 server (3 sites of A, 1 of B), a $6 server only A uses, a $5 idle one."""
    owner = get_user_model().objects.create_user("owner", password="pw-12345", is_staff=True)
    a, b = Project.objects.create(name="A", owner=owner), Project.objects.create(name="B", owner=owner)
    own = HostingProvider.objects.create(name="own", api_type="manual")
    shared = Server.objects.create(provider=own, name="shared", monthly_cost=Decimal("12"), capacity=10)
    single = Server.objects.create(provider=own, name="single", monthly_cost=Decimal("6"), capacity=10)
    Server.objects.create(provider=own, name="idle", monthly_cost=Decimal("5"), capacity=10)
    today = timezone.localdate()
    sites = []
    for i, (project, server) in enumerate([(a, shared)] * 3 + [(b, shared), (a, single)]):
        site = make_site(f"s{i}.test", status=Domain.Status.LIVE)
        Site.objects.filter(pk=site.pk).update(server=server, status="live")
        Domain.objects.filter(pk=site.domain_id).update(project=project, purchase_price=Decimal("12"),
                                                        expires_at=today + timedelta(days=400))  # fmt: skip
        sites.append(site)
    # s4 (A) renews within the year: on auto-renew; s3 (B) too, but by hand
    Domain.objects.filter(name="s4.test").update(expires_at=today + timedelta(days=45), renewal_price=Decimal("30"),
                                                 renewal_years=2)  # fmt: skip
    Domain.objects.filter(name="s3.test").update(expires_at=today + timedelta(days=10), auto_renew=False)
    return {"a": a, "b": b, "today": today}


def test_the_domains_tab_is_filtered_sorted_and_paged_on_the_server(network):
    c = APIClient()
    c.force_authenticate(get_user_model().objects.create_superuser("root", password="pw-12345"))
    names = lambda body: [r["name"] for r in body["rows"]]  # noqa: E731
    body = c.get("/api/costs/domains/?page_size=2").json()
    assert names(body) == ["s3.test", "s4.test"], "soonest expiry first"
    assert body["count"] == 5 and body["page_size"] == 2 and body["totals"]["domains"] == 5
    last = c.get("/api/costs/domains/?page_size=2&page=99").json()
    assert last["page"] == 3 and len(last["rows"]) == 1, "a page past the end is the last one"
    body = c.get(f"/api/costs/domains/?project={network['a'].pk}&sort=name&desc=1").json()
    assert names(body) == ["s4.test", "s2.test", "s1.test", "s0.test"]
    assert body["matching"] == {"domains": 4, "auto_renew_off": 0, "yearly_cost": "51.00", "purchase_price": "48.00",
                                "lapsing_renewable": 0}  # fmt: skip
    assert body["totals"]["domains"] == 5, "the totals stay the platform's"
    assert [o["label"] for o in body["options"]["projects"]] == ["A", "B"]
    assert names(c.get("/api/costs/domains/?lapsing=1").json()) == ["s3.test"]
    assert names(c.get("/api/costs/domains/?q=S1.TE").json()) == ["s1.test"]
    assert names(c.get("/api/costs/domains/?sort=yearly_cost&desc=1&page_size=1").json()) == ["s4.test"]
    assert c.get("/api/costs/domains/?auto_renew=off").json()["count"] == 1

    csv = c.get(f"/api/costs/domains/export/?project={network['a'].pk}&sort=name")
    lines = b"".join(csv.streaming_content).decode("utf-8-sig").splitlines()
    assert lines[0].startswith("Domain,Project,Registrar") and len(lines) == 5, "every match, not one page"
    assert lines[1].startswith("s0.test,A,")


def test_server_bills_are_split_by_sites_and_idle_servers_stay_unallocated(network):
    r = build(network["today"])
    projects = {p["project"]: p for p in r["projects"]}
    # shared $12 over 4 sites: A 3 x 3 = 9, B 3; single $6 to A; idle $5 to nobody
    assert projects["A"]["servers_monthly"] == "15.00" and projects["B"]["servers_monthly"] == "3.00"
    assert projects[UNALLOCATED]["servers_monthly"] == "5.00" and projects[UNALLOCATED]["sites"] == 0
    # domains: A has s0, s1, s2 at 12/yr and s4 at 30 per 2 yr = 36 + 15 = 51/yr -> 4.25/month; B 1/month
    assert projects["A"]["domains_monthly"] == "4.25" and projects["B"]["domains_monthly"] == "1.00"
    total = sum(Decimal(p["monthly"]) for p in r["projects"])
    assert str(total) == r["summary"]["run_rate_monthly"] == "28.25", "allocation adds up to the run rate"
    assert projects["A"]["per_site"] == "4.81"  # 19.25 / 4 sites
    assert r["summary"]["idle_servers"] == 1 and r["summary"]["per_live_site"] == "5.65"


def test_forecast_keeps_servers_and_puts_each_renewal_in_its_month(network):
    r = build(network["today"])
    assert len(r["forecast"]) == 12 and all(f["servers"] == "23.00" for f in r["forecast"])
    by_month = {f["month"]: f for f in r["forecast"]}
    s4 = (network["today"] + timedelta(days=45)).replace(day=1)
    s3 = (network["today"] + timedelta(days=10)).replace(day=1)
    assert by_month[s4]["domains_auto"] == "30.00", "the registrar's price for its period"
    assert by_month[s3]["domains_manual"] == "12.00", "auto-renew off: at risk, not committed"
    assert r["summary"]["at_risk_12_months"] == "12.00"
    assert r["summary"]["next_12_months"] == str(Decimal("23") * 12 + 30 + 12) + ".00"
    assert [d["name"] for d in r["lapsing"]] == ["s3.test"]


def test_tabs_list_every_server_and_domain_with_totals(network):
    c = APIClient()
    c.force_authenticate(get_user_model().objects.create_superuser("root", password="pw-12345"))
    servers = c.get("/api/costs/servers/").json()
    by_name = {s["name"]: s for s in servers["rows"]}
    assert servers["totals"] == {"servers": 3, "sites": 5, "monthly_cost": "23.00"}
    assert by_name["shared"]["cost_per_site"] == "3.00" and by_name["shared"]["utilization_pct"] == 40.0
    assert [(p["name"], p["sites"]) for p in by_name["shared"]["projects"]] == [("A", 3), ("B", 1)]
    assert by_name["idle"]["idle"] and by_name["shared"]["cost_source"] == "entered by hand"
    domains = c.get("/api/costs/domains/").json()
    rows = {d["name"]: d for d in domains["rows"]}
    assert domains["totals"]["registered"] == 5 and domains["totals"]["lapsing"] == 1
    assert rows["s4.test"]["yearly_cost"] == "15.00" and rows["s4.test"]["price_source"] == "registrar"
    assert rows["s3.test"]["days_left"] == 10 and rows["s3.test"]["lapsing"]
    assert rows["s0.test"]["project"] == "A" and rows["s0.test"]["server"] == "shared"
