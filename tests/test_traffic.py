"""Traffic: the node agent on real-shaped Caddy logs, and a collection into the database (docs/TRAFFIC.md)."""

import gzip
import json
import os
import subprocess
import sys
from datetime import UTC, datetime, timedelta

import pytest
from django.utils import timezone

from apps.deploy.deployers import get_deployer
from apps.traffic import agent, collect, report, store
from apps.traffic.models import TrafficCursor, TrafficDay, TrafficServerState
from apps.traffic.tasks import collect_all

BROWSER = "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 Chrome/130.0 Safari/537.36"
GOOGLEBOT = "Mozilla/5.0 (compatible; Googlebot/2.1; +http://www.google.com/bot.html)"
AHREFS = "Mozilla/5.0 (compatible; AhrefsBot/7.0; +http://ahrefs.com/robot/)"
BOTS = [["googlebot", "(?i)googlebot"], ["ahrefsbot", "(?i)ahrefsbot"]]
T0 = datetime(2026, 10, 20, 10, 15, tzinfo=UTC).timestamp()


def line(ts=T0, uri="/", ua=BROWSER, ip="203.0.113.5", status=200, method="GET", referer="", size=1000, **headers):
    hdrs = {"User-Agent": [ua]} if ua else {}
    if referer:
        hdrs["Referer"] = [referer]
    hdrs.update({k.replace("_", "-"): [v] for k, v in headers.items()})
    entry = {"level": "info", "ts": ts, "logger": "http.log.access", "msg": "handled request",
             "request": {"remote_ip": ip, "client_ip": ip, "proto": "HTTP/2.0", "method": method,
                         "host": "glow.test", "uri": uri, "headers": hdrs},
             "duration": 0.001, "size": size, "status": status}  # fmt: skip
    return json.dumps(entry) + "\n"


def run(log, cursor=None, budget=1 << 20):
    reply = agent.run({"sites": {"glow.test": {"log": str(log), "cursor": cursor or {}}}, "bots": BOTS,
                       "salt": "s", "top": 50, "budget": budget})  # fmt: skip
    return reply["sites"]["glow.test"]


def total(result, key):
    return sum(h[key] for h in result["hours"].values())


def visitors(result):
    sketch = agent.hll_new()
    for h in result["hours"].values():
        if h["visitors_hll"]:
            agent.hll_merge(sketch, agent.hll_decode(h["visitors_hll"]))
    return agent.hll_count(sketch)


# --- the agent -------------------------------------------------------------------------------------------
def test_people_bots_pages_and_where_they_came_from(tmp_path):
    log = tmp_path / "glow.test.access.log"
    log.write_text("".join([
        line(uri="/", referer="https://www.google.com/search?q=x"),
        line(ts=T0 + 1, uri="/blog/post/?utm=1", referer="https://glow.test/"),  # internal: no referrer
        line(ts=T0 + 2, uri="/style.css"),  # a file, not a page
        line(ts=T0 + 3, uri="/old/", status=404),
        line(ts=T0 + 4, uri="/", ip="198.51.100.9"),
        line(ts=T0 + 5, uri="/", ua=GOOGLEBOT),
        line(ts=T0 + 6, uri="/", ua=AHREFS),
        line(ts=T0 + 7, uri="/", ua="curl/8.0"),  # not in the registry: a generic bot
        line(ts=T0 + 8, uri="/", ua=""),  # no User-Agent: a bot
        line(ts=T0 + 9, uri="/", method="HEAD"),
        line(ts=T0 + 3600, uri="/next-hour.html"),
        "not json\n",
    ]))  # fmt: skip
    r = run(log)
    assert sorted(r["hours"]) == [str(int(T0 // 3600 * 3600)), str(int(T0 // 3600 * 3600) + 3600)]
    first = r["hours"][str(int(T0 // 3600 * 3600))]
    assert first["requests"] == 10 and first["bytes"] == 10_000
    assert first["pageviews"] == 3, "/, /blog/post/ and / again; not the CSS, the 404, the bots or the HEAD"
    assert first["pages"] == {"/": 2, "/blog/post/": 1}
    assert first["referrers"] == {"google.com": 1}
    assert first["bots"] == {"googlebot": 1, "ahrefsbot": 1, "other": 2}
    assert first["status"] == {"2xx": 9, "404": 1} and first["not_found"] == {"/old/": 1}
    assert first["googlebot_last"] == T0 + 5
    assert agent.hll_count(agent.hll_decode(first["visitors_hll"])) == 2, "two addresses with one browser"
    assert total(r, "pageviews") == 4 and r["gap"] is False


def test_behind_a_tunnel_the_visitor_is_cloudflares_header_not_cloudflared(tmp_path):
    log = tmp_path / "glow.test.access.log"
    log.write_text("".join(line(ts=T0 + i, ip="127.0.0.1", Cf_Connecting_Ip=f"203.0.113.{i}") for i in range(5)))
    assert visitors(run(log)) == 5


def test_a_cursor_continues_where_it_stopped_and_leaves_a_half_written_line(tmp_path):
    log = tmp_path / "glow.test.access.log"
    log.write_text(line() + line(ts=T0 + 1) + line(ts=T0 + 2)[:40])  # the last one still being written
    first = run(log)
    assert total(first, "requests") == 2
    with log.open("a") as f:
        f.write(line(ts=T0 + 2)[40:] + line(ts=T0 + 3))
    second = run(log, first["cursor"])
    assert total(second, "requests") == 2, "the finished line and the new one, nothing again"
    assert total(run(log, second["cursor"]), "requests") == 0


@pytest.mark.parametrize("compressed", [True, False, "both"])
def test_rotation_loses_no_line_and_counts_none_twice(tmp_path, compressed):
    log = tmp_path / "glow.test.access.log"
    log.write_text(line() + line(ts=T0 + 1))
    first = run(log)
    with log.open("a") as f:  # written after the collection, before Caddy rolled the file
        f.write(line(ts=T0 + 2) + line(ts=T0 + 3))
    rotated = tmp_path / "glow.test.access-2026-10-20T11-00-00.000.log"
    os.rename(log, rotated)
    if compressed:
        with gzip.open(f"{rotated}.gz", "wb") as gz:
            gz.write(rotated.read_bytes())
        if compressed is True:
            rotated.unlink()
    log.write_text(line(ts=T0 + 4))
    second = run(log, first["cursor"])
    assert total(second, "requests") == 3, "two from the rolled file's tail, one from the new one"
    assert second["gap"] is False


def test_a_lost_file_is_read_again_without_counting_twice_and_flags_a_gap_only_when_lines_are_missing(tmp_path):
    log = tmp_path / "glow.test.access.log"
    log.write_text(line() + line(ts=T0 + 1))
    first = run(log)
    log.write_text(line() + line(ts=T0 + 1) + line(ts=T0 + 2))  # another file (the site moved), same lines and one
    moved = run(log, {**first["cursor"], "head": "not-there"})
    assert total(moved, "requests") == 1 and moved["gap"] is False
    log.write_text(line(ts=T0 + 50))  # what came between is gone
    lost = run(log, {**moved["cursor"], "head": "not-there"})
    assert total(lost, "requests") == 1 and lost["gap"] is True


def test_a_budget_spreads_a_big_backlog_over_collections_without_losing_lines(tmp_path):
    log = tmp_path / "glow.test.access.log"
    rotated = tmp_path / "glow.test.access-2026-10-19T00-00-00.000.log.gz"
    with gzip.open(rotated, "wt") as gz:
        gz.write("".join(line(ts=T0 + i) for i in range(30)))
    log.write_text("".join(line(ts=T0 + 100 + i) for i in range(30)))
    cursor, seen, runs = {}, 0, 0
    while True:
        r = run(log, cursor, budget=len(line()) * 7)
        seen, runs = seen + total(r, "requests"), runs + 1
        if r["cursor"] == cursor:
            break
        cursor = r["cursor"]
    assert seen == 60 and runs > 8


def test_an_unreadable_log_is_told_per_site(tmp_path):
    reply = agent.run({"sites": {"a.test": {"log": str(tmp_path / "missing" / "a.log"), "cursor": {}}}, "bots": []})
    assert reply["sites"]["a.test"]["hours"] == {}, "no log yet: nothing, not an error"
    locked = tmp_path / "b.access.log"
    locked.write_text(line())
    locked.chmod(0)
    if os.access(locked, os.R_OK):
        pytest.skip("running as root: permissions are not enforced")
    reply = agent.run({"sites": {"b.test": {"log": str(locked), "cursor": {}}}, "bots": []})
    assert reply["sites"]["b.test"]["error"].startswith("PermissionError")


def test_the_sketch_counts_many_visitors_within_a_few_percent():
    sketch = agent.hll_new()
    for i in range(20_000):
        agent.hll_add(sketch, f"visitor-{i}".encode())
    assert abs(agent.hll_count(sketch) - 20_000) / 20_000 < 0.05
    again = agent.hll_new()
    agent.hll_merge(again, bytes(sketch))
    agent.hll_merge(again, bytes(sketch))
    assert agent.hll_count(again) == agent.hll_count(sketch), "merging is idempotent"


def test_the_script_sent_to_a_node_runs_on_its_own_and_answers_the_same(tmp_path):
    log = tmp_path / "glow.test.access.log"
    log.write_text(line() + line(ts=T0 + 1, ua=GOOGLEBOT))
    request = {"sites": {"glow.test": {"log": str(log), "cursor": {}}}, "bots": BOTS, "salt": "s"}
    proc = subprocess.run([sys.executable, "-I", "-"], input=agent.remote_script(request), capture_output=True,
                          text=True, cwd=tmp_path, check=True)  # fmt: skip
    assert json.loads(proc.stdout) == json.loads(json.dumps(agent.run(request)))


# --- the platform ----------------------------------------------------------------------------------------
@pytest.fixture
def live(make_site):
    from apps.core.jobs import create_job, run_job

    site = make_site()
    run_job(create_job("launch_site", site).pk)
    site.refresh_from_db()
    return site


def write_log(site, text, mode="w"):
    path = get_deployer(site.server).access_log_path(site.domain.name)
    path.parent.mkdir(parents=True, exist_ok=True)
    with path.open(mode) as f:
        f.write(text)


def test_a_collection_adds_into_the_day_once_and_carries_on_next_hour(live):
    now = timezone.now().timestamp()
    write_log(live, line(ts=now) + line(ts=now + 1, ip="198.51.100.2") + line(ts=now + 2, ua=GOOGLEBOT))
    r = collect.collect_server(live.server)
    assert r["read"] == 1 and r["sites"] == 1
    day = TrafficDay.objects.get(site=live)
    assert (day.requests, day.pageviews, day.visitors, day.googlebot, day.bot_requests) == (3, 2, 2, 1, 1)
    assert day.day == timezone.localdate() and day.googlebot_last is not None and day.pages == {"/": 2}
    assert TrafficServerState.objects.get(server=live.server).error == ""

    collect.collect_server(live.server)
    assert TrafficDay.objects.get(site=live).requests == 3, "nothing new: nothing added"
    write_log(live, line(ts=now + 3, ip="198.51.100.2"), mode="a")
    collect.collect_server(live.server)
    day = TrafficDay.objects.get(site=live)
    assert (day.requests, day.pageviews, day.visitors) == (4, 3, 2), "a visitor seen again is the same visitor"


def test_hours_go_into_their_local_days(live):
    midnight = timezone.localtime().replace(hour=0, minute=0, second=0, microsecond=0)
    write_log(
        live,
        line(ts=(midnight - timedelta(minutes=5)).timestamp()) + line(ts=(midnight + timedelta(minutes=5)).timestamp()),
    )
    collect.collect_server(live.server)
    days = dict(TrafficDay.objects.filter(site=live).values_list("day", "requests"))
    assert days == {midnight.date() - timedelta(days=1): 1, midnight.date(): 1}


def test_a_reply_whose_cursor_moved_meanwhile_is_dropped(live, monkeypatch):
    now = timezone.now().timestamp()
    write_log(live, line(ts=now))
    real = collect.run_agent

    def slow(deployer, request):  # another collection of the same server stores first
        reply = real(deployer, request)
        TrafficCursor.objects.update_or_create(site=live, defaults={"head": "other", "offset": 1})
        return reply

    monkeypatch.setattr(collect, "run_agent", slow)
    r = collect.collect_server(live.server)
    assert r["raced"] == [live.domain.name] and not TrafficDay.objects.exists()


def test_one_collection_of_a_server_at_a_time(live):
    from django.core.cache import cache

    cache.add(collect.LOCK.format(live.server.pk), 1)
    assert collect.collect_server(live.server) == {"skipped": "busy"}
    cache.delete(collect.LOCK.format(live.server.pk))


def test_a_failing_server_is_recorded_and_the_task_carries_on(live, monkeypatch):
    def down(deployer, request):
        raise collect.CollectFailed("ssh: connect to host: timed out")

    monkeypatch.setattr(collect, "run_agent", down)
    from apps.traffic.tasks import collect_server

    assert "timed out" in collect_server(live.server.pk)["error"]
    state = TrafficServerState.objects.get(server=live.server)
    assert "timed out" in state.error and state.collected_at is None and state.attempted_at is not None


def test_the_hourly_run_spreads_a_task_per_server(live, monkeypatch):
    calls = []
    monkeypatch.setattr(
        "apps.traffic.tasks.collect_server.apply_async", lambda args, countdown: calls.append((args, countdown))
    )
    assert collect_all() == 1 and calls[0][0] == (live.server.pk,) and 0 <= calls[0][1] < 2400


def test_the_bots_come_from_the_crawler_registry_search_engines_first(db):
    from apps.crawlers.models import CrawlerRule

    CrawlerRule.objects.create(name="ZZBot", category="generic", pattern="zzbot")
    names = [n for n, _ in collect.bot_patterns()]
    assert names.index("googlebot") < names.index("zzbot")
    assert all(rx.startswith("(?i)") for _, rx in collect.bot_patterns())


def test_tidy_drops_old_sketches_and_tops_and_keeps_the_counts(live, settings):
    today = timezone.localdate()
    old = TrafficDay.objects.create(site=live, day=today - timedelta(days=settings.TRAFFIC_TOPS_RETENTION_DAYS + 1),
                                    pageviews=5, pages={"/": 5}, visitors_hll=b"x")  # fmt: skip
    recent = TrafficDay.objects.create(site=live, day=today - timedelta(days=1), pages={"/": 1}, visitors_hll=b"x")
    assert store.tidy(today) == {"sketches": 1, "tops": 1}
    old.refresh_from_db()
    recent.refresh_from_db()
    assert old.pages == {} and old.visitors_hll is None and old.pageviews == 5
    assert recent.pages == {"/": 1} and recent.visitors_hll is not None


def test_every_site_writes_its_access_log(live):
    from apps.deploy.services import site_web_config

    deployer = get_deployer(live.server)
    assert f"output file {deployer.access_log_path(live.domain.name)}" in site_web_config(live, deployer)


# --- the pages ---------------------------------------------------------------------------------------------
@pytest.fixture
def admin_api(db, settings):
    from django.contrib.auth import get_user_model
    from rest_framework.test import APIClient

    settings.REQUIRE_2FA = False
    c = APIClient()
    c.force_authenticate(get_user_model().objects.create_user("boss", password="x", is_staff=True, is_superuser=True))
    return c


def days_of(site, rows: dict[int, dict]):
    """rows: days ago -> fields."""
    today = timezone.localdate()
    for ago, fields in rows.items():
        TrafficDay.objects.create(site=site, day=today - timedelta(days=ago), **fields)


def test_the_head_compares_with_the_period_before_and_lists_the_days(live, admin_api):
    days_of(live, {0: {"pageviews": 10, "bots": {"bingbot": 3}}, 6: {"pageviews": 5}, 8: {"pageviews": 4}})
    d = admin_api.get("/api/traffic/?days=7").json()
    assert d["now"]["pageviews"] == 15 and d["before"]["pageviews"] == 4 and d["now"]["bingbot"] == 3
    assert len(d["series"]) == 7 and d["series"][-1]["pageviews"] == 10 and d["sites"] == 1


def test_signals_googlebot_gone_traffic_zero_and_a_burst_of_404s(live):
    from apps.sites.models import Site

    Site.objects.filter(pk=live.pk).update(went_live_at=timezone.now() - timedelta(days=60))
    days_of(live, {ago: {"googlebot": 5 if ago > 3 else 0, "pageviews": 50 if ago > 2 else 0,
                         "not_found": 400 if ago == 1 else 2} for ago in range(1, 18)})  # fmt: skip
    s = report.signals(Site.objects.filter(pk=live.pk))
    assert [x["domain"] for x in s["googlebot_gone"]] == [live.domain.name]
    assert s["traffic_zero"][0]["before_per_day"] == 50
    assert s["not_found_spike"][0] == {"id": live.pk, "domain": live.domain.name, "not_found": 400, "usual": 2}


def test_a_young_or_quiet_site_raises_no_signal(live):
    from apps.sites.models import Site

    Site.objects.filter(pk=live.pk).update(went_live_at=timezone.now() - timedelta(days=3))
    days_of(live, {ago: {"googlebot": 5 if ago > 3 else 0, "pageviews": 1 if ago > 2 else 0} for ago in range(1, 18)})
    assert report.signals(Site.objects.filter(pk=live.pk)) == {"googlebot_gone": [], "traffic_zero": [],
                                                               "not_found_spike": []}  # fmt: skip


def test_the_table_sorts_pages_and_reads_a_fixed_number_of_queries(make_site, admin_api, django_assert_max_num_queries):
    from apps.core.jobs import create_job, run_job

    sites = []
    for i in range(3):
        site = make_site(f"t{i}.test")
        run_job(create_job("launch_site", site).pk)
        sites.append(site)
    for i, site in enumerate(sites):
        days_of(site, {0: {"pageviews": 10 * (i + 1), "googlebot": 3 - i}, 1: {"pageviews": 1}})
    rows = admin_api.get("/api/traffic/sites/?days=7").json()["results"]
    assert [r["domain"] for r in rows] == ["t2.test", "t1.test", "t0.test"] and rows[0]["pageviews"] == 31
    assert rows[0]["trend"][-2:] == [1, 30]
    by_bot = admin_api.get("/api/traffic/sites/?sort=googlebot&dir=asc").json()["results"]
    assert [r["domain"] for r in by_bot] == ["t2.test", "t1.test", "t0.test"]
    assert [r["domain"] for r in admin_api.get("/api/traffic/sites/?q=t1").json()["results"]] == ["t1.test"]
    with django_assert_max_num_queries(8):
        admin_api.get("/api/traffic/sites/")
    csv = b"".join(admin_api.get("/api/traffic/sites/export/").streaming_content).decode()
    assert csv.count("\n") == 4 and "t2.test" in csv


def test_a_sites_page_merges_its_days_tops(live, admin_api):
    days_of(live, {0: {"pageviews": 3, "pages": {"/": 2, "/a/": 1}, "referrers": {"google.com": 2},
                       "bots": {"googlebot": 4}, "gap": True},
                   1: {"pageviews": 2, "pages": {"/": 2}, "bots": {"googlebot": 1, "ahrefsbot": 7}}})  # fmt: skip
    d = admin_api.get(f"/api/traffic/site/{live.pk}/?days=7").json()
    assert d["totals"]["pageviews"] == 5 and d["pages"] == {"/": 4, "/a/": 1}
    assert d["bots"] == {"ahrefsbot": 7, "googlebot": 5} and d["referrers"] == {"google.com": 2}
    assert d["incomplete_days"] == [str(timezone.localdate())]


def test_the_daily_look_tells_once_and_closes_when_fine_again(live):
    from apps.notifications.models import NotificationEvent
    from apps.sites.models import Site
    from apps.traffic import alerts

    Site.objects.filter(pk=live.pk).update(went_live_at=timezone.now() - timedelta(days=60))
    days_of(live, {ago: {"googlebot": 5 if ago > 3 else 0, "pageviews": 50} for ago in range(1, 18)})
    TrafficServerState.objects.create(server=live.server, error="PermissionError: /var/log/caddy")
    assert alerts.evaluate()["googlebot_gone"] == 1
    alerts.evaluate()  # the next day, still gone: the same incident, not a second one
    gone = NotificationEvent.objects.filter(event_type="traffic.googlebot_gone")
    assert gone.count() == 1 and gone.get().resolved_at is None
    assert NotificationEvent.objects.filter(event_type="traffic.collection_stale", resolved_at=None).count() == 1

    TrafficDay.objects.filter(site=live, day=timezone.localdate() - timedelta(days=1)).update(googlebot=2)
    TrafficServerState.objects.filter(server=live.server).update(collected_at=timezone.now(), error="")
    assert alerts.evaluate()["closed"] == 2
    assert gone.get().resolved_at is not None
    assert NotificationEvent.objects.filter(event_type="traffic.googlebot_back").exists()


def test_the_sites_list_and_the_dashboard_show_it(live, admin_api):
    from apps.notifications.events import emit

    days_of(live, {0: {"pageviews": 30, "visitors": 14, "googlebot": 6}, 10: {"pageviews": 99}})
    row = next(r for r in admin_api.get("/api/domains/").json()["results"] if r["site"])
    assert row["site"]["traffic"] == {"visitors_per_day": 2.0, "googlebot": 6, "pageviews": 30}
    emit("traffic.googlebot_gone", obj=live, title="gone")
    d = admin_api.get("/api/dashboard/?days=7").json()
    assert d["kpis"]["traffic"] == {"pageviews": 30, "pageviews_before": 99, "visitors_per_day": 2,
                                    "visitors_per_day_before": 0}  # fmt: skip
    assert d["attention"]["googlebot_gone"] == [{"id": live.pk, "domain": live.domain.name}]
