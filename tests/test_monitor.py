"""The hourly uptime check: probes in parallel, writes in one thread, reads certificates once a day."""

import threading
import time
from datetime import timedelta

import pytest
from django.utils import timezone

from apps.infra.models import HostingProvider, Server
from apps.monitoring.models import Alert, DailySiteStat, SiteCheck
from apps.monitoring.tasks import check_all_sites

pytestmark = pytest.mark.django_db


@pytest.fixture
def live_sites(make_site):
    own = HostingProvider.objects.create(name="own", api_type="manual")
    a = Server.objects.create(provider=own, name="a", ssh_host="203.0.113.1", status=Server.Status.ACTIVE)
    b = Server.objects.create(provider=own, name="b", ssh_host="203.0.113.2", status=Server.Status.ACTIVE)
    sites = []
    for i, server in enumerate([a, a, a, b, b]):
        site = make_site(f"live{i}.test")
        site.server, site.status = server, "live"
        site.save()
        sites.append(site)
    return sites


def test_probes_run_in_parallel_and_land_on_their_own_sites(live_sites, monkeypatch, settings):
    settings.MONITOR_CONCURRENCY = 5
    running, peak, lock = 0, 0, threading.Lock()

    def fake_http(domain, user_agent=None, *, read_cert=True):
        nonlocal running, peak
        with lock:
            running += 1
            peak = max(peak, running)
        time.sleep(0.05)
        with lock:
            running -= 1
        if domain == "live4.test":
            raise RuntimeError("resolver exploded")
        down = domain.startswith("live3")
        return {"ok": not down, "status_code": 502 if down else 200, "response_ms": 10 + int(domain[4]),
                "ssl_days_left": 60 if read_cert else None, "problems": ["status 502"] if down else []}  # fmt: skip

    monkeypatch.setattr("apps.deploy.services.http_health", fake_http)
    assert check_all_sites() == {"checked": 5, "failed": 2}
    assert peak > 1, "probes overlap"
    for site in live_sites:
        site.refresh_from_db()
    assert [s.last_health["ok"] for s in live_sites] == [True, True, True, False, False]
    assert [s.last_health.get("response_ms") for s in live_sites[:4]] == [10, 11, 12, 13], "each result on its site"
    assert "probe failed: resolver exploded" in live_sites[4].last_health["problems"]
    assert SiteCheck.objects.count() == 5 and DailySiteStat.objects.count() == 5
    # every site of server b is down: one alert for the server, none per site
    assert set(Alert.objects.values_list("key", flat=True)) == {f"server:{live_sites[3].server_id}:down"}


def test_a_run_still_going_makes_the_next_one_skip(live_sites, monkeypatch):
    from django.core.cache import cache

    from apps.monitoring.tasks import RUN_LOCK

    probed = []
    monkeypatch.setattr("apps.deploy.services.http_health", lambda d, u=None, *, read_cert=True: probed.append(d))
    cache.set(RUN_LOCK, "an hour ago")  # the previous run outlasted its hour
    assert check_all_sites() == {"skipped": True} and probed == [], "no site probed twice at once"
    cache.delete(RUN_LOCK)
    monkeypatch.setattr(
        "apps.deploy.services.http_health",
        lambda d, u=None, *, read_cert=True: {"ok": True, "status_code": 200, "problems": []},
    )
    assert check_all_sites() == {"checked": 5, "failed": 0}
    assert cache.get(RUN_LOCK) is None, "the lock goes with the run"


def test_certificates_are_read_about_once_a_day(live_sites, monkeypatch):
    reads = []

    def fake_http(domain, user_agent=None, *, read_cert=True):
        reads.append(read_cert)
        return {"ok": True, "status_code": 200, "response_ms": 5, "problems": [],
                **({"ssl_days_left": 80} if read_cert else {})}  # fmt: skip

    monkeypatch.setattr("apps.deploy.services.http_health", fake_http)
    check_all_sites()
    assert reads == [True] * 5
    reads.clear()
    check_all_sites()
    assert reads == [False] * 5, "an hour later the certificates are not read again"
    site = live_sites[0]
    site.refresh_from_db()
    assert site.last_health["ssl_days_left"] == 80, "the last known expiry is still shown"
    old = (timezone.now() - timedelta(hours=21)).isoformat()
    site.last_health = {**site.last_health, "ssl_checked_at": old}
    site.save()
    reads.clear()
    check_all_sites()
    assert reads.count(True) == 1


def test_a_run_writes_its_results_a_batch_at_a_time(live_sites, monkeypatch):
    from django.db import connection
    from django.test.utils import CaptureQueriesContext

    monkeypatch.setattr(
        "apps.deploy.services.http_health",
        lambda d, u=None, *, read_cert=True: {"ok": d != "live1.test", "status_code": 200, "response_ms": 10,
                                              "problems": []},
    )  # fmt: skip
    first = live_sites[0]
    DailySiteStat.objects.create(site=first, day=timezone.localdate(), checks=3, ok=2, response_ms_sum=30,
                                 response_ms_count=3)  # fmt: skip
    with CaptureQueriesContext(connection) as ctx:
        check_all_sites()
    writes = [q["sql"] for q in ctx if q["sql"].split()[0] in ("INSERT", "UPDATE")]
    assert sum("monitoring_sitecheck" in w for w in writes) == 1, "one INSERT for every check"
    assert sum("monitoring_dailysitestat" in w for w in writes) == 1, "one upsert for every day"
    assert sum(w.startswith('UPDATE "sites_site"') for w in writes) == 1
    day = DailySiteStat.objects.get(site=first)
    assert (day.checks, day.ok, day.response_ms_sum, day.response_ms_count) == (4, 3, 40, 4), "added to the day"
    assert DailySiteStat.objects.get(site=live_sites[1]).ok == 0
    first.refresh_from_db()
    assert first.last_health["response_ms"] == 10

    # the batch's write fails: the sites are written one by one and nothing is lost
    def broken(checks):
        raise RuntimeError("boom")

    monkeypatch.setattr(SiteCheck, "create_all", broken)
    check_all_sites()
    assert SiteCheck.objects.count() == 10 and DailySiteStat.objects.get(site=first).checks == 5
