"""The charge ledger: every paid call is recorded once, against its site and project, and the Costs page, the
budgets and the Usage tab all read it."""

from decimal import Decimal

import pytest
from django.contrib.auth import get_user_model
from rest_framework.test import APIClient

from apps.aigen import runtime
from apps.aigen.providers import Completion, Usage
from apps.core.models import ApiQuota
from apps.core.paid import PaidOperationBlocked
from apps.costs import charges
from apps.costs.models import Charge
from apps.domains.models import Domain
from apps.infra.models import EgressProxy, Server
from apps.projects.models import Project
from apps.sites.models import Site

pytestmark = pytest.mark.django_db


@pytest.fixture
def admin():
    return get_user_model().objects.create_superuser("root", "root@pbnify.test", "pw-12345")


@pytest.fixture
def api(admin):
    c = APIClient()
    c.force_authenticate(admin)
    return c


@pytest.fixture
def site(make_site, admin):
    site = make_site("paid.test", status=Domain.Status.LIVE)
    site.domain.project = Project.objects.create(name="Alpha", owner=admin)
    site.domain.save()
    Site.objects.filter(pk=site.pk).update(status="live")
    return Site.objects.get(pk=site.pk)


def _completion(tokens=1000):
    return Completion(data={"ok": True}, usage=Usage(input_tokens=tokens, output_tokens=tokens), model="claude-x")


def test_a_charge_is_recorded_once_per_ref_with_the_sites_project(site):
    first = charges.charge("claude", "page", "0.20", ref="k1", site=site)
    again = charges.charge("claude", "page", "0.20", ref="k1", site=site)
    assert first.pk == again.pk and Charge.objects.count() == 1
    assert first.project_id == site.domain.project_id and first.label == "paid.test"
    assert charges.spent("claude") == Decimal("0.20") and charges.spent("dataforseo") == 0
    with pytest.raises(ValueError):
        charges.charge("nope", "x", 1, ref="k2")


def test_budget_refuses_past_the_cap(site):
    charges.charge("dataforseo", "serp", "0.99", ref="s1", site=site)
    charges.ensure_budget("dataforseo", "0.01")  # no cap yet
    ApiQuota.objects.create(bucket="dataforseo", monthly_limit=Decimal("1"))
    charges.ensure_budget("dataforseo", "0.01")  # exactly at the cap: allowed
    with pytest.raises(PaidOperationBlocked, match="dataforseo"):
        charges.ensure_budget("dataforseo", "0.02")


def test_claude_calls_are_charged_to_the_runs_site_and_reused_without_paying(site, monkeypatch):
    from apps.aigen.models import GenerationRun, GenerationSpec

    spec = GenerationSpec.objects.create(site=site, owner=get_user_model().objects.first(), brand_name="B", topic="t")
    run = GenerationRun.objects.create(site=site, spec=spec, idempotency_key="r", snapshot={"model": "claude-x"})
    calls = []
    monkeypatch.setattr(runtime, "get_provider", lambda: type("P", (), {
        "complete_json": lambda self, req: calls.append(req) or _completion()})())  # fmt: skip
    runtime.call(run, None, key="run1:page:1", step="page")
    runtime.call(run, None, key="run1:page:1", step="page")  # the ledger answers: nothing paid
    row = Charge.objects.get()
    assert len(calls) == 1 and row.bucket == "claude" and row.kind == "page" and row.site_id == site.pk
    assert row.estimate and row.amount > 0 and row.ref == "claude:run1:page:1"
    assert runtime.claude_month_spend() == row.amount
    # a call outside a run (a link placement) is the donor site's
    runtime.call(None, None, key="lp7:a1", step="link_placement", site=site)
    assert Charge.objects.get(kind="link_placement").project_id == site.domain.project_id


def test_dataforseo_calls_are_charged_and_stop_at_the_budget(site, monkeypatch):
    from apps.seo import dataforseo, services

    monkeypatch.setattr(dataforseo, "serp", lambda *a, **k: {"organic": [], "questions": [], "related": [],
                                                             "cost": Decimal("0.003")})  # fmt: skip
    services.serp_of("serum", 2804, "uk", site=site)
    services.serp_of("serum", 2804, "uk", site=site)  # cached: free, not charged again
    row = Charge.objects.get()
    assert (row.bucket, row.kind, row.amount, row.site_id) == ("dataforseo", "serp", Decimal("0.003"), site.pk)
    ApiQuota.objects.create(bucket="dataforseo", monthly_limit=Decimal("0.004"))
    with pytest.raises(dataforseo.SeoProviderError, match="Budget 'dataforseo' exhausted"):
        services.serp_of("cream", 2804, "uk", site=site)


def test_a_new_server_is_charged_to_servers(fakes):
    from apps.infra.services import create_server

    server = create_server(fakes["hosting"])
    row = Charge.objects.get(bucket="servers")
    assert row.ref == f"server:{server.pk}:created" and row.label == server.name and row.amount == server.monthly_cost


def test_overview_adds_api_usage_and_proxies_to_the_monthly_total(api, site, fakes):
    server = Server.objects.create(provider=fakes["hosting"], name="c-1", ipv4="203.0.113.1", monthly_cost=Decimal("6"))
    Site.objects.filter(pk=site.pk).update(server=server)
    Domain.objects.filter(pk=site.domain_id).update(purchase_price=None)
    EgressProxy.objects.create(name="px", purposes=["archive_org"], monthly_cost=Decimal("3"),
                               credentials={"host": "198.51.100.7", "port": "3128"})  # fmt: skip
    charges.charge("claude", "page", "1.50", ref="c1", site=site, estimate=True)
    charges.charge("dataforseo", "serp", "0.50", ref="d1", site=site)
    charges.charge("claude", "blueprint", "1.00", ref="c2")  # not tied to a site
    r = api.get("/api/costs/").json()
    s = r["summary"]
    assert (s["servers_monthly"], s["proxies_monthly"], s["run_rate_monthly"]) == ("6.00", "3.00", "9.00")
    assert (s["api_30d"], s["total_monthly"], s["per_live_site"]) == ("3.00", "12.00", "12.00")
    assert s["spent_month_by_bucket"]["claude"] == "2.50" and s["spent_month"] == "3.00"
    projects = {p["project"]: p for p in r["projects"]}
    assert projects["Alpha"]["api_30d"] == "2.00" and projects["Alpha"]["monthly"] == "8.00"
    assert projects["Shared (idle servers, proxies)"]["servers_monthly"] == "3.00"
    assert projects["—"]["api_30d"] == "1.00"
    assert r["api"]["by_bucket"] == {"claude": "2.50", "dataforseo": "0.50"} and r["api"]["estimated"]
    assert r["api"]["top_sites"][0]["label"] == "paid.test" and r["api"]["top_sites"][0]["total"] == "2.00"
    assert r["forecast"][0]["api"] == "3.00" and r["forecast"][0]["servers"] == "9.00"
    assert {b["bucket"]: b["spent"] for b in r["budgets"]} == {"domains": "0.00", "servers": "0.00",
                                                               "claude": "2.50", "dataforseo": "0.50"}  # fmt: skip
    assert r["history"][-1]["values"] == {"claude": 2.5, "dataforseo": 0.5}


def test_usage_tab_lists_a_month_per_site(api, site):
    from datetime import timedelta

    from django.utils import timezone

    charges.charge("claude", "page", "1.00", ref="c1", site=site)
    charges.charge("claude", "page", "0.50", ref="c2", site=site)
    charges.charge("domains", "purchase", "10", ref="p1", domain=site.domain)
    charges.charge("claude", "page", "9", ref="old", site=site, at=timezone.now() - timedelta(days=62))
    r = api.get("/api/costs/usage/").json()
    row = r["rows"][0]
    assert (row["site"], row["claude"], row["domains"], row["total"], row["calls"]) == (
        "paid.test", "1.50", "10.00", "11.50", 3)  # fmt: skip
    assert r["totals"]["total"] == "11.50" and r["kinds"][0]["kind"] == "purchase"
    assert len(r["months"]) == 3
    assert list(r["month_totals"].values()) == ["11.50", "0.00", "9.00"], "each month's total, for the picker"
    old = (timezone.localdate() - timedelta(days=62)).strftime("%Y-%m")
    assert api.get(f"/api/costs/usage/?month={old}").json()["totals"]["claude"] == "9.00"
    now = timezone.localdate().strftime("%Y-%m")
    both = api.get(f"/api/costs/usage/?month={now},{old}").json()
    assert both["totals"]["claude"] == "10.50" and both["totals"]["total"] == "20.50", "several months: summed"
    assert len(both["selected"]) == 2 and both["rows"][0]["calls"] == 4
    assert api.get("/api/costs/usage/?month=soon").status_code == 400


def test_budgets_are_the_known_buckets(api):
    assert api.put("/api/costs/budgets/claude/", {"limit": "20"}, format="json").json()["limit"] == "20.00"
    assert api.put("/api/costs/budgets/metrics/", {"limit": "20"}, format="json").status_code == 400


def test_history_before_the_ledger_is_carried_over(site):
    import importlib

    from django.apps import apps as django_apps

    from apps.aigen.models import UsageRecord
    from apps.core.models import AuditLog

    UsageRecord.objects.create(step="link_placement", idempotency_key="lp1:a1", model="m", cost_usd=Decimal("0.4"))
    AuditLog.record(AuditLog.Kind.PURCHASE, site.domain, amount=Decimal("12"), bucket="domains")
    migration = importlib.import_module("apps.costs.migrations.0002_charges_from_history")
    migration.forward(django_apps, None)
    migration.forward(django_apps, None)  # twice: nothing doubles
    rows = {c.bucket: c for c in Charge.objects.all()}
    assert set(rows) == {"claude", "domains"} and Charge.objects.count() == 2
    assert rows["domains"].ref == f"domain:{site.domain_id}:purchase" and rows["domains"].site_id == site.pk
    assert rows["domains"].project_id == site.domain.project_id
