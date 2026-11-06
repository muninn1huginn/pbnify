"""Traffic: the node agent on real-shaped Caddy logs, and a collection into the database (docs/TRAFFIC.md).

The architecture review's acceptance criteria each have a test here: nothing doubles after a retry, rotation and
truncation never leave a wrong cursor, a lost period is marked incomplete, an unknown client is not a person, an
unverified Googlebot raises no alert, an agent failure leaves what was stored as it was.
"""

import gzip
import json
import os
import subprocess
import sys
from datetime import UTC, datetime, timedelta

import pytest
from django.db import transaction
from django.utils import timezone

from apps.deploy.deployers import get_deployer
from apps.traffic import agent, collect, report, store
from apps.traffic.models import TrafficDay, TrafficPage, TrafficServerState, TrafficSite
from apps.traffic.tasks import collect_all

BROWSER = "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 Chrome/130.0 Safari/537.36"
GOOGLEBOT = "Mozilla/5.0 (compatible; Googlebot/2.1; +http://www.google.com/bot.html)"
AHREFS = "Mozilla/5.0 (compatible; AhrefsBot/7.0; +http://ahrefs.com/robot/)"
BOTS = [["googlebot", "(?i)googlebot"], ["ahrefsbot", "(?i)ahrefsbot"]]
GOOGLE_IP, FAKE_IP = "66.249.66.1", "203.0.113.66"
RANGES = {"googlebot": ["66.249.64.0/19", "2001:4860:4801::/48"]}
T0 = datetime(2026, 10, 20, 10, 15, tzinfo=UTC).timestamp()
HOUR = str(int(T0 // 3600 * 3600))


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


def run(log, cursor=None, budget=1 << 20, **request):
    reply = agent.run({"sites": {"glow.test": {"log": str(log), "cursor": cursor or {}}}, "bots": BOTS,
                       "salt": "s", "top": 50, "budget": budget, **request})  # fmt: skip
    return reply["sites"]["glow.test"]


def total(result, key):
    return sum(h[key] for h in result["hours"].values())


def visitors(result):
    sketch = agent.hll_new()
    for h in result["hours"].values():
        if h["visitors_hll"]:
            agent.hll_merge(sketch, agent.hll_decode(h["visitors_hll"]))
    return agent.hll_count(sketch)


# --- the agent: who is who ---------------------------------------------------------------------------------
def test_known_bots_estimated_people_and_unknown_clients_apart(tmp_path):
    log = tmp_path / "glow.test.access.log"
    log.write_text("".join([
        line(uri="/", referer="https://www.google.com/search?q=x"),
        line(ts=T0 + 1, uri="/blog/post/?utm=1", referer="https://glow.test/"),  # internal: no referrer
        line(ts=T0 + 2, uri="/style.css"),  # a file, not a page
        line(ts=T0 + 3, uri="/old/", status=404),
        line(ts=T0 + 4, uri="/", ip="198.51.100.9"),
        line(ts=T0 + 5, uri="/", ua=GOOGLEBOT),
        line(ts=T0 + 6, uri="/", ua=AHREFS),
        line(ts=T0 + 7, uri="/", ua="curl/8.0"),  # says it is a program: a bot
        line(ts=T0 + 8, uri="/", ua=""),  # says nothing: unknown, not a person
        line(ts=T0 + 9, uri="/", ua="Dalvik/2.1.0 (Linux; U; Android 13)"),  # not a browser: unknown
        line(ts=T0 + 10, uri="/", method="HEAD"),
        line(ts=T0 + 3600, uri="/next-hour.html"),
        "not json\n",
    ]))  # fmt: skip
    r = run(log)
    assert sorted(r["hours"]) == [HOUR, str(int(HOUR) + 3600)]
    first = r["hours"][HOUR]
    assert first["requests"] == 11 and first["bytes"] == 11_000
    assert first["pageviews"] == 3, "/, /blog/post/ and / again; not the CSS, the 404, the bots, unknown or HEAD"
    assert first["human_requests"] == 6 and first["unknown_requests"] == 2
    assert first["pages"] == {"/": 2, "/blog/post/": 1} and first["referrers"] == {"google.com": 1}
    assert first["bots"] == {"googlebot": 1, "ahrefsbot": 1, "curl": 1}, "a bot not in the registry by its own name"
    assert first["status"] == {"2xx": 10, "404": 1} and first["not_found"] == {"/old/": 1}
    assert first["verified"] == {} and first["verified_last"] == {}, "no ranges: nobody is verified"
    assert first["bot_last"]["googlebot"] == T0 + 5
    assert agent.hll_count(agent.hll_decode(first["visitors_hll"])) == 2, "two addresses with one browser"
    assert total(r, "pageviews") == 4 and r["gap"] is False and r["complete"] is True


@pytest.mark.parametrize(
    "ua, name",
    [
        ("Mozilla/5.0 (compatible; MoonshotBot/1.0; +https://kimi.ai/)", "moonshotbot"),
        (
            "Mozilla/5.0 AppleWebKit/537.36 (KHTML, like Gecko; compatible; Claude-User/1.0; +claudebot@anthropic.com)",
            "claude-user",
        ),  # fmt: skip
        ("Mozilla/5.0 (compatible; cohere-ai; +https://cohere.com/crawler)", "cohere-ai"),
        ("SiteLockSpider [en] (WinNT; I ;Nav)", "sitelockspider"),
        (
            "Mozilla/5.0 (X11; Linux x86_64) AppleWebKit/537.36 (KHTML, like Gecko) HeadlessChrome/130.0 Safari/537.36",
            "headlesschrome",
        ),  # fmt: skip
        (
            "Mozilla/5.0 (Macintosh) AppleWebKit/537.36 Chrome/145.0 Safari/537.36 (compatible; meta-webindexer/1.1)",
            "meta-webindexer",
        ),  # fmt: skip
        ("python-httpx/0.28.1", "python-httpx"),
        ("Mozilla/5.0 uptime monitor", "other"),
    ],
)
def test_a_bot_not_in_the_registry_goes_by_the_name_it_gives(ua, name):
    assert agent.Classifier([], {}).kind(ua) == ("bot", name)


def test_made_up_bot_names_cannot_grow_without_end():
    who = agent.Classifier([], {})
    names = {who.kind(f"Scan{i}Bot/1.0")[1] for i in range(agent.BOT_NAMES_MAX + 50)}
    assert len(names) == agent.BOT_NAMES_MAX + 1 and "other" in names


def test_googlebot_is_verified_by_its_address_not_its_name(tmp_path):
    log = tmp_path / "glow.test.access.log"
    log.write_text(line(ua=GOOGLEBOT, ip=GOOGLE_IP, uri="/new/") + line(ts=T0 + 1, ua=GOOGLEBOT, ip=FAKE_IP)
                   + line(ts=T0 + 2, ua=GOOGLEBOT, ip="2001:4860:4801:10::1", uri="/x.css"))  # fmt: skip
    h = run(log, ranges=RANGES)["hours"][HOUR]
    assert h["bots"] == {"googlebot": 3} and h["verified"] == {"googlebot": 2}
    assert h["verified_last"] == {"googlebot": T0 + 2} and h["bot_last"] == {"googlebot": T0 + 1 + 1}
    assert h["gb_pages"] == {"/new/": 1, "/x.css": 1}


def test_what_a_policy_turns_away_is_counted_by_kind_and_verified_bot(tmp_path):
    log = tmp_path / "glow.test.access.log"
    log.write_text(line(status=403) + line(ua=GOOGLEBOT, ip=GOOGLE_IP, status=403)
                   + line(ua=GOOGLEBOT, ip=GOOGLE_IP, status=503) + line(ua=GOOGLEBOT, ip=FAKE_IP, status=410)
                   + line(ua="", status=429) + line(ua=GOOGLEBOT, ip=GOOGLE_IP, status=404)
                   + line(status=200))  # fmt: skip
    h = run(log, ranges=RANGES)["hours"][HOUR]
    assert h["refused"] == {"human": 1, "bot": 3, "unknown": 1}, "a 404 or a 200 is no refusal"
    assert h["verified_refused"] == {"googlebot": 2}, "one only says it is Googlebot"


def test_cloudflares_visitor_header_is_believed_only_behind_this_servers_tunnel(tmp_path):
    log = tmp_path / "glow.test.access.log"
    log.write_text("".join(line(ts=T0 + i, ip="127.0.0.1", Cf_Connecting_Ip=f"203.0.113.{i}") for i in range(5)))
    assert visitors(run(log, trust_cf=True)) == 5
    assert visitors(run(log)) == 1, "elsewhere it is the client's own word: not used"
    spoofed = tmp_path / "s.access.log"
    spoofed.write_text(line(ua=GOOGLEBOT, ip="127.0.0.1", Cf_Connecting_Ip=GOOGLE_IP))
    assert run(spoofed, ranges=RANGES)["hours"][HOUR]["verified"] == {}, "a header does not make Googlebot"


def test_keys_are_cut_and_counters_bounded(tmp_path):
    log = tmp_path / "glow.test.access.log"
    log.write_text("".join(line(ts=T0 + i % 60, uri=f"/scan/{i}", status=404) for i in range(agent.KEYS_MAX + 50))
                   + line(uri="/" + "a" * 5000))  # fmt: skip
    h = run(log, top=2000)["hours"][HOUR]
    assert len(h["not_found"]) == agent.KEYS_MAX + 1 and h["not_found"][agent.OVERFLOW] == 50
    assert max(len(p) for p in h["pages"]) <= agent.PATH_MAX


# --- the agent: reading the log ----------------------------------------------------------------------------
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


def test_a_log_truncated_in_place_is_read_again_without_counting_twice(tmp_path):
    log = tmp_path / "glow.test.access.log"
    log.write_text(line() + line(ts=T0 + 1) + line(ts=T0 + 2))
    first = run(log)
    log.write_text(line(ts=T0 + 3))  # shorter than the cursor's offset, same kind of first line
    second = run(log, {**first["cursor"], "head": agent.head_of(str(log))})
    assert total(second, "requests") == 1 and second["truncated"] is True and second["cursor"]["offset"] == len(line())
    assert total(run(log, second["cursor"]), "requests") == 0, "not stuck past the end, not read again"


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


def test_a_damaged_rotated_file_is_passed_over_and_marks_a_gap(tmp_path):
    log = tmp_path / "glow.test.access.log"
    broken = tmp_path / "glow.test.access-2026-10-19T00-00-00.000.log.gz"
    whole = gzip.compress(("".join(line(ts=T0 + i) for i in range(50))).encode())
    broken.write_bytes(whole[: len(whole) // 2])  # cut short
    log.write_text(line(ts=T0 + 100))
    r = run(log)
    assert r["gap"] is True and r["complete"] is True
    assert total(r, "requests") >= 1, "the live file is read all the same"


def test_an_over_long_line_is_passed_over(tmp_path):
    log = tmp_path / "glow.test.access.log"
    log.write_text(line() + "x" * (agent.LINE_MAX * 3) + "\n" + line(ts=T0 + 1))
    r = run(log)
    assert total(r, "requests") == 2 and r["cursor"]["offset"] == log.stat().st_size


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
        if r["complete"]:
            break
        cursor = r["cursor"]
    assert seen == 60 and runs > 8


def test_out_of_time_the_agent_stops_and_says_which_sites_wait(tmp_path):
    a, b = tmp_path / "a.access.log", tmp_path / "b.access.log"
    a.write_text(line())
    b.write_text(line())
    reply = agent.run({"sites": {"a.test": {"log": str(a)}, "b.test": {"log": str(b)}}, "seconds": -1})
    assert reply["sites"] == {"a.test": {"skipped": "deadline"}, "b.test": {"skipped": "deadline"}}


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


def test_the_sketch_counts_many_visitors_within_a_few_percent_and_travels_small():
    sketch = agent.hll_new()
    for i in range(20_000):
        agent.hll_add(sketch, f"visitor-{i}".encode())
    assert abs(agent.hll_count(sketch) - 20_000) / 20_000 < 0.05
    assert agent.hll_decode(agent.hll_encode(sketch)) == sketch and agent.hll_encode(sketch)[0] == "d"
    small = agent.hll_new()
    for i in range(30):
        agent.hll_add(small, f"v{i}".encode())
    encoded = agent.hll_encode(small)
    assert encoded[0] == "s" and len(encoded) < 200 and agent.hll_decode(encoded) == small
    again = agent.hll_new()
    agent.hll_merge(again, bytes(sketch))
    agent.hll_merge(again, bytes(sketch))
    assert agent.hll_count(again) == agent.hll_count(sketch), "merging is idempotent"


def test_the_script_sent_to_a_node_runs_on_its_own_and_answers_the_same(tmp_path):
    log = tmp_path / "glow.test.access.log"
    log.write_text(line() + line(ts=T0 + 1, ua=GOOGLEBOT, ip=GOOGLE_IP))
    request = {"sites": {"glow.test": {"log": str(log), "cursor": {}}}, "bots": BOTS, "salt": "s", "ranges": RANGES}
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


@pytest.fixture
def google_ranges(db):
    from apps.traffic.models import BotRanges

    return BotRanges.objects.create(name="googlebot", cidrs=RANGES["googlebot"], fetched_at=timezone.now())


def test_a_collection_adds_into_the_day_once_and_carries_on_next_hour(live, google_ranges):
    now = timezone.now().timestamp()
    write_log(live, line(ts=now) + line(ts=now + 1, ip="198.51.100.2") + line(ts=now + 2, ua=GOOGLEBOT, ip=GOOGLE_IP)
              + line(ts=now + 2, ua=GOOGLEBOT, ip=FAKE_IP, uri="/fake/"))  # fmt: skip
    r = collect.collect_server(live.server)
    assert r["read"] == 1 and r["sites"] == 1 and r["status"] == "ok"
    day = TrafficDay.objects.get(site=live)
    assert (day.requests, day.pageviews, day.visitors, day.bot_requests) == (4, 2, 2, 2)
    assert (day.googlebot, day.googlebot_claimed) == (1, 2), "one verified, one only says so"
    assert day.day == timezone.localdate() and day.googlebot_last is not None and day.pages == {"/": 2}
    state = TrafficSite.objects.get(site=live)
    assert state.complete and state.last_batch and state.first_googlebot_at is not None
    assert list(TrafficPage.objects.filter(site=live).values_list("path", flat=True)) == ["/"], "verified only"
    assert TrafficServerState.objects.get(server=live.server).status == "ok"

    collect.collect_server(live.server)
    assert TrafficDay.objects.get(site=live).requests == 4, "nothing new: nothing added"
    write_log(live, line(ts=now + 3, ip="198.51.100.2"), mode="a")
    collect.collect_server(live.server)
    day = TrafficDay.objects.get(site=live)
    assert (day.requests, day.pageviews, day.visitors) == (5, 3, 2), "a visitor seen again is the same visitor"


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
        TrafficSite.objects.update_or_create(site=live, defaults={"head": "other", "offset": 1})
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
    assert store.tidy(today) == {"sketches": 1, "tops": 1, "bots": 0}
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
    days_of(live, {0: {"pageviews": 10, "bots": {"bingbot": 5}, "verified": {"bingbot": 3}}, 6: {"pageviews": 5},
                   8: {"pageviews": 4}})  # fmt: skip
    d = admin_api.get("/api/traffic/?days=7").json()
    assert d["now"]["pageviews"] == 15 and d["before"]["pageviews"] == 4 and d["now"]["bingbot"] == 3
    assert len(d["series"]) == 7 and d["series"][-1]["pageviews"] == 10 and d["sites"] == 1


def collected(site, **fields):
    """The site's data is current and whole: what a signal needs."""
    TrafficSite.objects.update_or_create(site=site, defaults={"collected_at": timezone.now(), "complete": True,
                                                              **fields})  # fmt: skip


def test_signals_googlebot_gone_traffic_zero_and_a_burst_of_404s(live, google_ranges):
    from apps.sites.models import Site

    collected(live)
    Site.objects.filter(pk=live.pk).update(went_live_at=timezone.now() - timedelta(days=60))
    days_of(live, {ago: {"googlebot": 5 if ago > 3 else 0, "pageviews": 50 if ago > 2 else 0,
                         "not_found": 400 if ago == 1 else 2} for ago in range(1, 18)})  # fmt: skip
    s = report.signals(Site.objects.filter(pk=live.pk))
    assert [x["domain"] for x in s.googlebot_gone] == [live.domain.name]
    assert s.traffic_zero[0]["before_per_day"] == 50
    assert s.not_found_spike[0] == {"id": live.pk, "domain": live.domain.name, "not_found": 400, "usual": 2,
                                    "cause": "scan", "paths": []}  # fmt: skip


def test_a_young_or_quiet_site_raises_no_signal(live):
    from apps.sites.models import Site

    Site.objects.filter(pk=live.pk).update(went_live_at=timezone.now() - timedelta(days=3))
    days_of(live, {ago: {"googlebot": 5 if ago > 3 else 0, "pageviews": 1 if ago > 2 else 0} for ago in range(1, 18)})
    collected(live)
    s = report.signals(Site.objects.filter(pk=live.pk))
    assert (s.googlebot_gone, s.traffic_zero, s.not_found_spike) == ([], [], [])


def test_no_signal_stands_on_unsure_data_or_an_unverified_googlebot(live, google_ranges):
    from apps.sites.models import Site

    Site.objects.filter(pk=live.pk).update(went_live_at=timezone.now() - timedelta(days=60))
    days_of(live, {ago: {"googlebot": 5 if ago > 3 else 0, "pageviews": 50 if ago > 2 else 0} for ago in range(1, 18)})
    site = Site.objects.filter(pk=live.pk)
    for state in ({"collected_at": timezone.now() - timedelta(days=1)},  # not read since the day ended: it may
                  {"complete": False},  # be the server, not the site; a backlog not read yet
                  {"error": "PermissionError"}):  # fmt: skip
        TrafficSite.objects.filter(site=live).delete()
        collected(live, **state)
        s = report.signals(site)
        assert (s.googlebot_gone, s.traffic_zero, s.unsure) == ([], [], 1), state
    collected(live, error="")
    TrafficDay.objects.filter(site=live, day=timezone.localdate() - timedelta(days=1)).update(gap=True)
    assert report.signals(site).traffic_zero == [], "a day with lost log is not a day without visitors"
    TrafficDay.objects.update(gap=False)
    google_ranges.delete()
    s = report.signals(site)
    assert s.googlebot_gone == [] and s.traffic_zero != [], "without Google's ranges Googlebot says nothing"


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


def test_the_daily_look_tells_once_and_closes_when_fine_again(live, google_ranges):
    from apps.notifications.models import NotificationEvent
    from apps.sites.models import Site
    from apps.traffic import alerts

    collected(live)
    Site.objects.filter(pk=live.pk).update(went_live_at=timezone.now() - timedelta(days=60))
    days_of(live, {ago: {"googlebot": 5 if ago > 3 else 0, "pageviews": 50} for ago in range(1, 18)})
    TrafficServerState.objects.create(server=live.server, error="PermissionError: /var/log/caddy")
    assert alerts.evaluate()["googlebot_gone"] == 1
    alerts.evaluate()  # the next day, still gone: the same incident, not a second one
    gone = NotificationEvent.objects.filter(event_type="traffic.googlebot_gone")
    assert gone.count() == 1 and gone.get().resolved_at is None
    assert NotificationEvent.objects.filter(event_type="traffic.collection_stale", resolved_at=None).count() == 1

    TrafficDay.objects.filter(site=live, day=timezone.localdate() - timedelta(days=1)).update(googlebot=2)
    TrafficServerState.objects.filter(server=live.server).update(collected_at=timezone.now(), error="", status="ok")
    assert alerts.evaluate()["closed"] == 2
    assert gone.get().resolved_at is not None
    assert NotificationEvent.objects.filter(event_type="traffic.googlebot_back").exists()


def test_a_search_engine_turned_away_is_told_and_closes_when_served_again(live, admin_api):
    from apps.notifications.models import NotificationEvent
    from apps.sites.models import Site
    from apps.traffic import alerts

    collected(live)
    days_of(live, {1: {"refused": {"bot": 9, "human": 1}, "verified_refused": {"googlebot": 5, "bingbot": 2,
                                                                              "gptbot": 40}}})  # fmt: skip
    s = report.signals(Site.objects.filter(pk=live.pk))
    assert s.search_engine_refused == [{"id": live.pk, "domain": live.domain.name, "refused": {"googlebot": 5}}], (
        "a search engine only, and more than a stray few"
    )
    assert alerts.evaluate()["search_engine_refused"] == 1
    refused = NotificationEvent.objects.get(event_type="traffic.search_engine_refused")
    assert "googlebot 5×" in refused.message and refused.resolved_at is None
    d = admin_api.get(f"/api/traffic/site/{live.pk}/?days=7").json()
    assert d["refused"] == {"bot": 9, "human": 1} and d["verified_refused"]["googlebot"] == 5

    TrafficDay.objects.filter(site=live).update(verified_refused={})
    assert alerts.evaluate()["closed"] == 1
    refused.refresh_from_db()
    assert refused.resolved_at is not None
    assert NotificationEvent.objects.filter(event_type="traffic.search_engine_served").exists()


def test_a_burst_of_404s_says_whether_a_link_is_broken_or_a_scanner_probed(live):
    from apps.notifications.models import NotificationEvent
    from apps.traffic import alerts

    collected(live)
    scanned = {"/.git/HEAD": 6, "/credentials.json": 4, "/api/v1/secrets": 4, "/wp-login.php": 3, "/old-1/": 1}
    days_of(live, {ago: {"not_found": 1213 if ago == 1 else 2, "not_found_paths": scanned if ago == 1 else {}}
                   for ago in range(1, 18)})  # fmt: skip
    alerts.evaluate()
    scan = NotificationEvent.objects.get(event_type="traffic.not_found_spike")
    assert scan.title.endswith(": a scanner") and scan.severity == "info", "nothing to fix: below Telegram"
    assert "/.git/HEAD" in scan.message and "nothing to fix" in scan.message

    TrafficDay.objects.filter(site=live, day=timezone.localdate() - timedelta(days=1)).update(
        not_found=300, not_found_paths={"/blog/old-post/": 240, "/.env": 30, "/menu/": 20})  # fmt: skip
    scan.delete()
    alerts.evaluate()
    broken = NotificationEvent.objects.get(event_type="traffic.not_found_spike")
    assert broken.title.endswith("a broken link?") and broken.severity == "warning"
    assert "/blog/old-post/, /menu/" in broken.message


def test_the_sites_list_and_the_dashboard_show_it(live, admin_api):
    from apps.notifications.events import emit

    days_of(live, {0: {"pageviews": 30, "visitors": 14, "googlebot": 6}, 10: {"pageviews": 99}})
    row = next(r for r in admin_api.get("/api/domains/").json()["results"] if r["site"])
    assert row["site"]["traffic"] == {"visitors_per_day": 2.0, "googlebot": 6, "pageviews": 30}
    emit("traffic.googlebot_gone", obj=live, title="gone")
    d = admin_api.get("/api/dashboard/?days=7").json()
    assert d["kpis"]["traffic"] == {"pageviews": 30, "pageviews_before": 99, "visitors_per_day": 2,
                                    "visitors_per_day_before": 0, "googlebot": 6, "googlebot_before": 0}  # fmt: skip
    assert d["attention"]["googlebot_gone"] == [{"id": live.pk, "domain": live.domain.name}]


def test_googlebot_gone_is_dismissed_off_the_dashboard_until_it_happens_again(live, admin_api, make_site):
    from django.contrib.auth import get_user_model
    from rest_framework.test import APIClient

    from apps.notifications.events import emit, open_incidents, resolve
    from apps.notifications.models import NotificationEvent

    other = make_site("other.test")
    for site in (live, other):
        emit("traffic.googlebot_gone", obj=site, title="gone")
    shown = lambda: [s["id"] for s in admin_api.get("/api/dashboard/?days=7").json()["attention"]["googlebot_gone"]]  # noqa: E731
    assert sorted(shown()) == sorted([live.pk, other.pk])

    # someone who cannot see the site changes nothing
    nobody = APIClient()
    nobody.force_authenticate(get_user_model().objects.create_user("op", password="pw"))
    assert nobody.post("/api/traffic/googlebot-gone/dismiss/", {"sites": [live.pk]}, format="json").json() == {
        "dismissed": 0
    }
    assert admin_api.post("/api/traffic/googlebot-gone/dismiss/", {"sites": "x"}, format="json").status_code == 400

    r = admin_api.post("/api/traffic/googlebot-gone/dismiss/", {"sites": [live.pk]}, format="json")
    assert r.json() == {"dismissed": 1}
    assert shown() == [other.pk], "off the Dashboard at once (its cache forgotten)"
    emit("traffic.googlebot_gone", obj=live, title="gone")  # the next daily look: the same incident, still hidden
    assert shown() == [other.pk]
    assert str(live.pk) in open_incidents("traffic.googlebot_gone"), "still open: the check closes it"

    resolve("traffic.googlebot_gone", obj=live)  # Googlebot back, then gone again: a new incident shows
    emit("traffic.googlebot_gone", obj=live, title="gone")
    assert sorted(shown()) == sorted([live.pk, other.pk])
    assert NotificationEvent.objects.filter(event_type="traffic.googlebot_gone", object_id=str(live.pk)).count() == 2


# --- the review's acceptance criteria ----------------------------------------------------------------------
def test_a_retried_store_counts_nothing_twice_counters_sketch_and_tops(live, google_ranges):
    now = timezone.now().timestamp()
    write_log(live, line(ts=now) + line(ts=now + 1, ip="198.51.100.2", uri="/a/"))
    sites = collect.collectable_sites(live.server)
    sent = {live.pk: store.cursor_of(None)}
    deployer = get_deployer(live.server)
    reply = collect.run_agent(deployer, collect.request_for(live.server, sites, sent, deployer))
    assert store.apply(sites, sent, reply)["read"] == 1
    before = TrafficDay.objects.values().get(site=live)
    again = store.apply(sites, sent, reply)  # the task retried after its transaction committed
    assert again["read"] == 0 and again["raced"] == [live.domain.name]
    assert TrafficDay.objects.values().get(site=live) == before
    batch = TrafficSite.objects.get(site=live).last_batch
    assert batch == store.batch_id(live.pk, sent[live.pk], reply["sites"][live.domain.name]["cursor"])


def test_an_agent_failure_leaves_what_was_stored_as_it_was(live, monkeypatch):
    write_log(live, line(ts=timezone.now().timestamp()))
    collect.collect_server(live.server)
    stored = (TrafficDay.objects.values().get(site=live), TrafficSite.objects.values().get(site=live))

    def broken(deployer, request):
        raise collect.CollectFailed("the agent died")

    monkeypatch.setattr(collect, "run_agent", broken)
    with pytest.raises(collect.CollectFailed):
        collect.collect_server(live.server)
    assert (TrafficDay.objects.values().get(site=live), TrafficSite.objects.values().get(site=live)) == stored
    assert TrafficServerState.objects.get(server=live.server).status == "failed"


def test_a_collection_that_missed_a_site_is_not_a_success(live, make_site, monkeypatch):
    from apps.core.jobs import create_job, run_job
    from apps.sites.models import Site

    other = make_site("other.test")
    run_job(create_job("launch_site", other).pk)
    other.refresh_from_db()
    real = collect.run_agent

    def one_fails(deployer, request):
        reply = real(deployer, request)
        reply["sites"]["other.test"] = {"error": "PermissionError: [Errno 13] /var/log/caddy/other.test.access.log"}
        return reply

    monkeypatch.setattr(collect, "run_agent", one_fails)
    for server in {live.server, other.server}:
        collect.collect_server(server)
    state = TrafficServerState.objects.get(server=other.server)
    assert state.status == "partial" and state.failed_sites == 1 and state.collected_at is None
    assert "PermissionError" in state.error
    assert report.quality(TrafficSite.objects.get(site=other)) == "error"
    assert other.server.name in [s["name"] for s in report.stale_servers(Site.objects.all())]


def test_hours_go_into_local_days_across_the_clock_change(settings):
    settings.TIME_ZONE = "Europe/Kyiv"
    timezone.activate("Europe/Kyiv")
    try:
        # 25 October 2026 has 25 hours in Kyiv: 21:00 UTC the day before to 22:00 UTC that day
        start = datetime(2026, 10, 24, 21, tzinfo=UTC).timestamp()
        days = [store._local_day(int(start) + 3600 * h) for h in range(26)]
        assert days.count(datetime(2026, 10, 25).date()) == 25 and days[-1] == datetime(2026, 10, 26).date()
    finally:
        timezone.deactivate()


def test_late_data_lands_in_its_own_day_and_a_dropped_sketch_is_not_merged_again(live, settings):
    old_day = timezone.localdate() - timedelta(days=settings.TRAFFIC_SKETCH_DAYS + 2)
    TrafficDay.objects.create(site=live, day=old_day, pageviews=5, visitors=3, visitors_hll=None)
    start = int(timezone.make_aware(datetime.combine(old_day, datetime.min.time()).replace(hour=12)).timestamp())
    start -= start % 3600
    sketch = agent.hll_new()
    agent.hll_add(sketch, b"late")
    with transaction.atomic():
        store._add_days(live, {str(start): {"pageviews": 2, "visitors_hll": agent.hll_encode(sketch)}}, False)
    day = TrafficDay.objects.get(site=live, day=old_day)
    assert (day.pageviews, day.visitors, day.visitors_hll) == (7, 3, None), "counts added; visitors kept as they were"


def test_traffic_runs_on_its_own_queue_never_the_deploy_workers(settings):
    assert settings.CELERY_TASK_ROUTES["apps.traffic.tasks.*"] == {"queue": "traffic"}


def test_a_sites_page_tells_quality_first_googlebot_new_pages_bots_and_deploys(live, admin_api, google_ranges):
    from apps.core.models import Job

    now = timezone.now()
    write_log(live, line(ts=now.timestamp(), ua=GOOGLEBOT, ip=GOOGLE_IP, uri="/fresh/")
              + line(ts=now.timestamp() + 1, ua=AHREFS))  # fmt: skip
    collect.collect_server(live.server)
    deployed = Job.objects.filter(job_type="launch_site").latest("pk")
    Job.objects.filter(pk=deployed.pk).update(finished_at=now - timedelta(days=3))
    days_of(live, {5: {"pageviews": 40, "googlebot": 4}, 1: {"pageviews": 10}})
    d = admin_api.get(f"/api/traffic/site/{live.pk}/?days=7").json()
    assert d["quality"] == "ok" and d["first_googlebot_at"] and d["googlebot_verified"] is True
    assert [p["path"] for p in d["new_pages"]] == ["/fresh/"]
    assert [b["bot"] for b in d["timeline"]] == ["ahrefsbot", "googlebot"]
    assert d["timeline"][1]["verified_last"] and d["timeline"][0]["verified_last"] is None
    deploy = d["deploys"][0]
    assert deploy["before"] == {"pageviews": 40, "googlebot": 4} and deploy["after"]["pageviews"] == 10


def test_the_platforms_own_checks_are_no_ones_traffic(tmp_path):
    log = tmp_path / "glow.test.access.log"
    own = "195.114.97.109"
    tunnelled = line(ts=T0 + 2, ip="127.0.0.1", Cf_Connecting_Ip=own)
    log.write_text(line(ip=own, ua=GOOGLEBOT) + line(ts=T0 + 1, ip=own) + tunnelled + line(ts=T0 + 3))
    h = run(log, own=[own], trust_cf=True)["hours"][HOUR]
    assert h["own_requests"] == 3 and h["requests"] == 1 and h["pageviews"] == 1 and h["bots"] == {}


def test_the_bot_ranges_and_the_platforms_address_are_refreshed_and_kept_when_a_refresh_fails(db, settings):
    import httpx

    from apps.traffic import ranges
    from apps.traffic.models import BotRanges

    google = {
        "prefixes": [{"ipv4Prefix": f"66.249.{i}.0/27"} for i in range(6)] + [{"ipv6Prefix": "2001:4860:4801:10::/64"}]
    }
    bing = {"prefixes": [{"ipv4Prefix": f"40.77.{i}.0/24"} for i in range(6)]}

    def answer(request):
        if "cdn-cgi/trace" in str(request.url):
            return httpx.Response(200, text="fl=1\nip=195.114.97.109\nts=1\n")
        return httpx.Response(200, json=google if "google" in str(request.url) else bing)

    out = ranges.refresh(httpx.Client(transport=httpx.MockTransport(answer)))
    assert (out["googlebot"], out["bingbot"], out["platform"]) == (7, 6, "195.114.97.109")
    assert "platform" not in ranges.current() and {"googlebot", "bingbot"} <= set(ranges.current()), (
        "the platform's address is not a bot's"
    )
    settings.PLATFORM_PUBLIC_IP = "203.0.113.1, 195.114.97.109"
    assert ranges.own() == ["195.114.97.109", "203.0.113.1"]

    broken = httpx.Client(transport=httpx.MockTransport(lambda r: httpx.Response(200, json={"prefixes": []})))
    out = ranges.refresh(broken)
    assert "only 0 prefixes" in out["googlebot"] and len(BotRanges.objects.get(name="googlebot").cidrs) == 7


def test_the_weeks_biggest_movers_leave_out_quiet_sites_and_weeks_with_lost_log(make_site):
    from apps.sites.models import Site

    names = ["falls.test", "rises.test", "new.test", "quiet.test", "gapped.test", "steady.test"]
    sites = {n: make_site(n) for n in names}

    def week(site, before, now, gap=False):
        days_of(site, {8: {"pageviews": before, "googlebot": 4}, 1: {"pageviews": now, "googlebot": 1, "gap": gap}})

    week(sites["falls.test"], 100, 20)
    week(sites["rises.test"], 40, 120)
    week(sites["new.test"], 0, 50)
    week(sites["quiet.test"], 10, 0)  # under 30 views a week: noise, not a fall
    week(sites["gapped.test"], 100, 5, gap=True)  # lost log is not a fall
    week(sites["steady.test"], 100, 110)
    m = report.movers(Site.objects.all())
    assert [x["domain"] for x in m["falling"]] == ["falls.test"]
    assert m["falling"][0] == {"id": sites["falls.test"].pk, "domain": "falls.test", "views": 20, "views_before": 100,
                               "change": -0.8, "googlebot": 1, "googlebot_before": 4}  # fmt: skip
    assert [x["domain"] for x in m["rising"]] == ["new.test", "rises.test"], "new first, then by how much"


def test_the_dashboard_tells_traffic_googlebot_movers_and_pages_in_google(live, admin_api):
    from apps.indexing.models import IndexCheck
    from apps.sites.models import Site

    Site.objects.filter(pk=live.pk).update(status=Site.Status.LIVE)
    IndexCheck.objects.create(site=live, state="indexed", pages_indexed=7)
    IndexCheck.objects.create(site=live, state="failed", pages_indexed=0)  # a failed check is no news
    days_of(live, {0: {"pageviews": 30, "googlebot": 5}, 1: {"pageviews": 10}})
    d = admin_api.get("/api/dashboard/?days=7").json()
    assert d["kpis"]["index"] == {"pages": 7, "sites_checked": 1, "sites_in_google": 1}
    assert d["kpis"]["traffic"]["googlebot"] == 5 and d["traffic_daily"][-1]["pageviews"] == 30
    assert set(d["movers"]) == {"falling", "rising"}
