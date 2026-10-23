"""Uptime sums per site and day: kept as checks are written, rebuilt from history by the backfill, and what
Dashboard and Monitoring read, so those pages cost the same however many raw checks there are."""

import importlib
from datetime import timedelta

import pytest
from django.apps import apps as django_apps
from django.contrib.auth import get_user_model
from django.utils import timezone
from rest_framework.test import APIClient

from apps.monitoring.models import DailySiteStat, SiteCheck

pytestmark = pytest.mark.django_db


@pytest.fixture
def admin_api():
    c = APIClient()
    c.force_authenticate(get_user_model().objects.create_superuser("root", password="pw-12345"))
    return c


def checks(site, rows):
    now = timezone.now()
    for days_ago, ok, ms in rows:
        SiteCheck.objects.create(site=site, ok=ok, response_ms=ms, checked_at=now - timedelta(days=days_ago))


def test_every_check_is_counted_into_its_day(make_site):
    site = make_site()
    checks(site, [(0, True, 100), (0, False, None), (0, True, 300), (2, False, 900)])
    today = DailySiteStat.objects.get(site=site, day=timezone.localdate())
    assert (today.checks, today.ok, today.response_ms_sum, today.response_ms_count) == (3, 2, 400, 2)
    earlier = DailySiteStat.objects.get(site=site, day=timezone.localdate() - timedelta(days=2))
    assert (earlier.checks, earlier.ok) == (1, 0)
    check = SiteCheck.objects.first()
    check.error = "edited"
    check.save()
    assert DailySiteStat.objects.get(site=site, day=timezone.localdate()).checks == 3, "an edit is not a new check"


def test_backfill_rebuilds_the_same_sums_from_history(make_site):
    site, other = make_site(), make_site("other.test")
    checks(site, [(0, True, 100), (0, False, None), (1, True, 50)])
    checks(other, [(5, True, 10)])
    before = sorted(DailySiteStat.objects.values_list("site_id", "day", "checks", "ok", "response_ms_sum",
                                                      "response_ms_count"))  # fmt: skip
    DailySiteStat.objects.all().delete()
    importlib.import_module("apps.monitoring.migrations.0003_backfill_daily_site_stats").backfill(django_apps, None)
    after = sorted(DailySiteStat.objects.values_list("site_id", "day", "checks", "ok", "response_ms_sum",
                                                     "response_ms_count"))  # fmt: skip
    assert after == before and len(after) == 3


def test_pages_read_the_sums_not_the_raw_checks(make_site, admin_api, fakes):
    from apps.infra.models import Server

    server = Server.objects.create(provider=fakes["hosting"], name="n", status=Server.Status.ACTIVE)
    site = make_site()
    site.server = server
    site.save()
    checks(site, [(0, True, 100), (0, False, 300), (1, True, 200), (10, False, 50)])
    mon = admin_api.get("/api/monitoring/?days=7").json()
    row = admin_api.get("/api/monitoring/sites/?days=7").json()["results"][0]
    assert row["checks"] == 3 and row["uptime_pct"] == 66.67 and row["avg_response_ms"] == 200
    assert row["daily"][-1] == 50.0 and row["daily"][-2] == 100.0
    assert mon["summary"]["checks"] == 3
    dash = admin_api.get("/api/dashboard/?days=7").json()
    assert dash["kpis"]["uptime"]["checks"] == 3 and dash["daily"][-1]["uptime_pct"] == 50.0
    # The raw history no longer matters to these pages: deleting it changes nothing they show.
    SiteCheck.objects.all().delete()
    assert admin_api.get("/api/monitoring/sites/?days=7").json()["results"][0]["uptime_pct"] == 66.67
