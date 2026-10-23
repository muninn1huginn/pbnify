"""Indexing: Google's site:<domain> (DataForSEO, MockTransport) against the live release's pages, the history and
each page's first/last time in the index, the alerts, the admins' schedule and the API."""

import json
from datetime import timedelta
from decimal import Decimal

import httpx
import pytest
from django.contrib.auth.models import User
from django.utils import timezone
from rest_framework.test import APIClient

from apps.core import http
from apps.core.jobs import create_job, run_job
from apps.core.models import ApiQuota
from apps.costs.models import Charge
from apps.indexing import checks
from apps.indexing.models import IndexCheck, IndexedPage, IndexingSettings
from apps.notifications.models import NotificationEvent
from apps.seo.models import DataForSeoAccount
from apps.sites.models import Site

pytestmark = pytest.mark.django_db
S = IndexCheck.State


class Google:
    """DataForSEO's site: answer, set per test; every task sent is kept."""

    def __init__(self):
        self.urls: list[str] = []
        self.total = None
        self.sent: list[dict] = []

    def __call__(self, request: httpx.Request) -> httpx.Response:
        task = json.loads(request.content)[0]
        self.sent.append(task)
        items = [{"type": "organic", "url": u} for u in self.urls[: task["depth"]]]
        result = [{"se_results_count": self.total if self.total is not None else len(self.urls), "items": items}]
        return httpx.Response(200, json={"status_code": 20000, "cost": 0.002,
                                         "tasks": [{"status_code": 20000, "result": result}]})  # fmt: skip


@pytest.fixture
def google(monkeypatch):
    g = Google()
    monkeypatch.setattr(http, "TRANSPORT_OVERRIDE", httpx.MockTransport(g))
    account = DataForSeoAccount.current()
    account.credentials = {"login": "seo@x", "password": "secret"}
    account.save()
    return g


@pytest.fixture
def live(make_site):
    site = make_site()
    run_job(create_job("launch_site", site).pk)
    site.refresh_from_db()
    assert site.status == Site.Status.LIVE
    return site


def pages(site) -> list[str]:
    return sorted(checks.site_pages(site))


def test_a_check_compares_google_with_the_live_release(live, google):
    ours = pages(live)
    assert "/" in ours and len(ours) >= 3 and "/404.html" not in ours
    google.urls = [
        "https://glow.test/",
        f"http://www.glow.test{ours[1]}",  # http and www: the same page
        f"https://glow.test{ours[1]}",
        "https://glow.test/old-owners-page.html",  # on Google, not on the site
        "https://elsewhere.test/",  # another host is not ours
    ]
    google.total = 7
    row = checks.check(live)
    assert google.sent[0]["keyword"] == "site:glow.test" and google.sent[0]["depth"] == 100
    assert row.state == S.PARTIAL and row.pages_total == len(ours) and row.pages_indexed == 2
    assert row.found == 3 and row.google_estimate == 7 and row.not_on_site == ["/old-owners-page.html"]
    assert not row.truncated and row.cost_usd == Decimal("0.002")
    assert Charge.objects.filter(bucket="dataforseo", kind="index_check", site=live).count() == 1
    indexed = set(IndexedPage.objects.filter(site=live, indexed=True).values_list("path", flat=True))
    assert indexed == {"/", ours[1], "/old-owners-page.html"}
    assert not IndexedPage.objects.get(site=live, path="/old-owners-page.html").on_site

    first = IndexedPage.objects.get(site=live, path="/").first_indexed_at
    google.urls = [f"https://glow.test{p}" for p in ours]
    row = checks.check(live)
    assert row.state == S.INDEXED and row.pages_indexed == len(ours) and row.not_on_site == []
    home = IndexedPage.objects.get(site=live, path="/")
    assert home.first_indexed_at == first and home.last_indexed_at > first, "first seen stays, last seen moves"
    gone = IndexedPage.objects.get(site=live, path="/old-owners-page.html")
    assert not gone.indexed and gone.last_indexed_at is not None


def test_the_depth_follows_the_site_and_says_when_it_was_cut_short(live, google, settings):
    assert checks.depth_for(None) == 100 and checks.depth_for(80) == 100 and checks.depth_for(150) == 200
    assert checks.depth_for(10_000) == settings.INDEXING_MAX_DEPTH == 700
    google.urls = [f"https://glow.test/p{i}/" for i in range(150)]
    row = checks.check(live)
    assert google.sent[0]["depth"] == 100 and row.truncated, "Google had more than was read"


def test_alerts_not_indexed_after_the_grace_then_indexed_then_out_then_a_drop(live, google, settings):
    events = NotificationEvent.objects
    google.urls = []
    checks.check(live)
    assert not events.filter(event_type="indexing.not_indexed").exists(), "a new site has time"

    Site.objects.filter(pk=live.pk).update(went_live_at=timezone.now() - timedelta(days=settings.INDEXING_GRACE_DAYS))
    live.refresh_from_db()
    assert checks.check(live).state == S.NOT_INDEXED
    assert events.get(event_type="indexing.not_indexed").resolved_at is None

    ours = pages(live)
    google.urls = [f"https://glow.test{p}" for p in ours] + [f"https://glow.test/x{i}/" for i in range(6)]
    checks.check(live)
    assert events.get(event_type="indexing.not_indexed").resolved_at is not None
    assert events.filter(event_type="indexing.first_indexed").exists()

    google.urls = []
    checks.check(live)
    deindexed = events.get(event_type="indexing.deindexed")
    assert deindexed.severity == "critical" and deindexed.resolved_at is None
    google.urls = [f"https://glow.test{p}" for p in ours]
    checks.check(live)
    deindexed.refresh_from_db()
    assert deindexed.resolved_at is not None and events.filter(event_type="indexing.reindexed").exists()

    assert len(ours) >= checks.DROP_MIN_PAGES
    google.urls = [f"https://glow.test{ours[0]}"]
    checks.check(live)
    assert events.filter(event_type="indexing.dropped").exists()


def test_a_refusal_is_a_failed_check_without_alert_or_charge(live, google):
    ApiQuota.objects.create(bucket="dataforseo", monthly_limit=Decimal("0.001"))
    row = checks.check(live)
    assert row.state == S.FAILED and "budget" in row.error.lower() and not google.sent
    assert row.pages_total == len(pages(live)), "the site's own pages are known without Google"
    account = DataForSeoAccount.current()
    account.is_active = False
    account.save()
    assert "switched off" in checks.check(live).error
    assert not Charge.objects.filter(kind="index_check").exists()
    assert not NotificationEvent.objects.filter(event_type__startswith="indexing.").exists()


def test_runs_follow_the_admins_schedule_once_a_slot(live, google, make_site):
    other = make_site("second.test")
    run_job(create_job("launch_site", other).pk)
    config = IndexingSettings.current()
    config.weekdays, config.hour = [2], 3  # Wednesday, 03:00 local
    config.save()
    wednesday = timezone.make_aware(timezone.datetime(2026, 10, 21, 3, 5))
    assert checks.run_if_scheduled(wednesday - timedelta(hours=1)) == {"skipped": "not scheduled now"}
    assert checks.run_if_scheduled(wednesday + timedelta(days=1)) == {"skipped": "not scheduled now"}
    out = checks.run_if_scheduled(wednesday)
    assert out["queued"] == 2 and IndexCheck.objects.count() == 2, "eager: both sites checked"
    assert checks.run_if_scheduled(wednesday + timedelta(minutes=30)) == {"skipped": "this slot ran already"}
    assert checks.run_now()["queued"] == 0, "checked within the interval: not due"

    config.refresh_from_db()
    config.enabled = False
    config.save()
    assert checks.run_if_scheduled(wednesday + timedelta(days=7)) == {"skipped": "not scheduled now"}


def test_a_run_stops_where_the_budget_does(live, google, make_site, settings):
    run_job(create_job("launch_site", make_site("second.test")).pk)
    settings.INDEXING_COST_PER_100 = Decimal("0.006")
    ApiQuota.objects.create(bucket="dataforseo", monthly_limit=Decimal("0.01"))  # room for one check
    assert checks.run_now()["queued"] == 1
    config = IndexingSettings.current()
    config.max_per_run = 1
    assert checks.run_share(config) == 1


def test_the_api_lists_shows_checks_and_edits_the_schedule(live, google):
    admin = User.objects.create_superuser("boss", password="x")
    api = APIClient()
    api.force_authenticate(admin)
    data = api.get("/api/indexing/").json()
    assert data["configured"] and data["counts"]["unchecked"] == 1 and data["results"][0]["check"] is None
    assert data["schedule"]["interval_days"] == 7 and data["can_edit_schedule"]

    google.urls = ["https://glow.test/"]
    r = api.post(f"/api/indexing/sites/{live.pk}/check/")
    assert r.status_code == 200 and r.json()["pages_indexed"] == 1
    detail = api.get(f"/api/indexing/sites/{live.pk}/").json()
    assert detail["history"][0]["state"] == S.PARTIAL
    assert {p["path"]: p["indexed"] for p in detail["pages"]}["/"] is True
    assert api.get("/api/indexing/?state=partial").json()["count"] == 1

    r = api.put("/api/indexing/schedule/", {"weekdays": [0, 3, 3], "hour": 4, "interval_days": 14}, format="json")
    assert r.status_code == 200 and r.json()["weekdays"] == [0, 3] and r.json()["hour"] == 4
    assert api.put("/api/indexing/schedule/", {"hour": 24}, format="json").status_code == 400
    assert api.post("/api/indexing/run/").json()["queued"] == 0

    operator = User.objects.create_user("op", password="x", is_staff=True)
    api.force_authenticate(operator)
    assert api.put("/api/indexing/schedule/", {"hour": 5}, format="json").status_code == 403
    assert api.get("/api/indexing/").json()["count"] == 0, "only the sites they may see"


def test_a_failure_on_dataforseos_side_is_tried_again_one_of_the_request_is_not(live, google, monkeypatch):
    monkeypatch.setattr(checks.time, "sleep", lambda s: None)
    answer = google.__call__
    failures = iter([50000, 40000])  # 5xxxx, or any code with "Internal" in its message: DataForSEO's side

    def flaky(request):
        code = next(failures, None)
        if code is None:
            return answer(request)
        message = "Internal SE Server Error." if code != 40501 else "Invalid Field: 'keyword'."
        task = {"status_code": code, "status_message": message}
        return httpx.Response(200, json={"status_code": 20000, "cost": 0, "tasks": [task]})

    monkeypatch.setattr(http, "TRANSPORT_OVERRIDE", httpx.MockTransport(flaky))
    google.urls = ["https://glow.test/"]
    assert checks.check(live).state == S.PARTIAL, "the third try answered"

    failures = iter([40501])  # the request's own fault: not repeated
    row = checks.check(live)
    assert row.state == S.FAILED and len(google.sent) == 1
