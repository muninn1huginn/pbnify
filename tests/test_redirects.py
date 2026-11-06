"""Redirects: sources and destinations, the rules as a graph (loops, chains, overlaps), the Caddy lines (on a real
Caddy when there is one: CADDY_BIN), the deploy through the site's snippet, CSV imports, the live tester and its
guards, proposals from Wayback and the AI Generator, and the API with its access."""

import shutil
import socket
import subprocess
import time
from pathlib import Path

import httpx
import pytest
from django.conf import settings as django_settings
from django.contrib.auth.models import User
from rest_framework.test import APIClient

from apps.builder.look import Look
from apps.core import http
from apps.core.jobs import create_job, run_job
from apps.core.models import Job
from apps.deploy.deployers import get_deployer
from apps.domains.models import domain_dir
from apps.notifications.models import NotificationEvent
from apps.redirects import auto, graph, importer, pipeline, render, services, tester
from apps.redirects.models import RedirectRevision, RedirectRule, RedirectSettings
from apps.redirects.urls import InvalidUrl, parse_destination, parse_source
from apps.sites.models import Site

S = RedirectRule.State
CADDY = django_settings.CADDY_BIN or shutil.which("caddy")


# --- sources and destinations (no database) ----------------------------------------------------------------


@pytest.mark.parametrize(
    "given, path, query",
    [
        ("/old/", "/old/", ""),
        ("old.html", "/old.html", ""),
        ("/caf%C3%A9/", "/café/", ""),  # kept decoded: Caddy compares the decoded path
        ("/café/", "/café/", ""),
        ("/a//b", "/a/b", ""),
        ("/p.php?b=2&a=1", "/p.php", "a=1&b=2"),  # pairs sorted: one query however it is written
        ("https://glow.test/x?y=1#top", "/x", "y=1"),
        ("/a:b/", "/a:b/", ""),
    ],
)
def test_a_source_is_kept_decoded_and_canonical(given, path, query):
    src = parse_source(given, "glow.test")
    assert (src.path, src.query) == (path, query)


@pytest.mark.parametrize(
    "given",
    [
        "",
        "/a b/",
        "/{x}/",
        "/a*/",
        "/a/../b",
        "https://other.test/x",
        "ftp://glow.test/x",
        '/"q"/',
        "javascript:alert(1)",
        "data:text/html,x",
    ],
)
def test_a_source_that_is_not_one(given):
    with pytest.raises(InvalidUrl):
        parse_source(given, "glow.test")


def test_destinations_are_paths_or_http_urls_never_scripts():
    assert parse_destination("https://glow.test/new/?a=1", "glow.test", allow_external=False).url == "/new/?a=1"
    assert parse_destination("/café/", "glow.test", allow_external=False).url == "/caf%C3%A9/"
    ext = parse_destination("https://Other.test/x", "glow.test", allow_external=True)
    assert ext.external and ext.url == "https://other.test/x"
    for bad in ("javascript:alert(1)", "data:text/html,x", "//evil.test/x", "https://user:pw@evil.test/",
                "/{http.request.host}/", "/a b/"):  # fmt: skip
        with pytest.raises(InvalidUrl):
            parse_destination(bad, "glow.test", allow_external=True)
    with pytest.raises(InvalidUrl, match="off"):
        parse_destination("https://other.test/", "glow.test", allow_external=False)
    with pytest.raises(InvalidUrl, match="https://example.com for another site"):  # not the page /example.com
        parse_destination("example.com", "glow.test", allow_external=True)
    with pytest.raises(InvalidUrl, match="/new.html for a page"):
        parse_destination("new.html", "glow.test", allow_external=True)


# --- the graph -----------------------------------------------------------------------------------------------


def R(key, path, dest, status=301, match="exact", query="", policy="preserve"):  # noqa: N802
    return graph.Rule(key, path, dest, status, match, query, policy)


def codes(issues, severity=None):
    return sorted(i.code for i in issues if severity is None or i.severity == severity)


def test_exact_before_prefix_the_longest_prefix_first_and_queries_by_their_pairs():
    rules = [R("a", "/old/", "/new/", match="prefix"), R("b", "/old/deep/", "/deep/", match="prefix"),
             R("c", "/old/x", "/x-exact"), R("q", "/p.php", "/three/", query="id=3")]  # fmt: skip
    assert graph.resolve(rules, "/old/x")[0].key == "c"
    assert graph.resolve(rules, "/old/deep/y") == (rules[1], "/deep/y")
    assert graph.resolve(rules, "/old/z/w") == (rules[0], "/new/z/w")
    assert graph.resolve(rules, "/p.php", "x=1&id=3")[0].key == "q", "every pair it requires, any order"
    assert graph.resolve(rules, "/p.php", "id=4") is None
    assert graph.resolve(rules, "/old") is None, "a trailing slash is part of the path"


def test_loops_of_two_and_more_are_errors():
    assert "loop" in codes(graph.validate([R("a", "/a", "/b"), R("b", "/b", "/a")]), "error")
    three = graph.validate([R("a", "/a", "/b"), R("b", "/b", "/c"), R("c", "/c", "/a")])
    loops = [i for i in three if i.code == "loop"]
    assert len(loops) == 1 and set(loops[0].rules) == {"a", "b", "c"}, "one loop, reported once"
    assert "same" in codes(graph.validate([R("a", "/a", "/a")]))
    assert "prefix_loop" in codes(graph.validate([R("a", "/a/", "/a/b/", match="prefix")]))


def test_a_chain_is_shown_and_shortened_only_when_it_is_safe():
    chain = graph.validate([R("a", "/a", "/b"), R("b", "/b", "/c")])
    issue = next(i for i in chain if i.code == "chain")
    assert issue.severity == "warning" and issue.suggestion == [{"rule": "a", "destination": "/c"}]
    long = next(i for i in graph.validate([R("a", "/a", "/b"), R("b", "/b", "/c"), R("c", "/c", "/d")])
                if i.code == "chain" and i.rules[0] == "a")  # fmt: skip
    assert long.suggestion == [{"rule": "a", "destination": "/d"}, {"rule": "b", "destination": "/d"}]
    for mixed in ([R("a", "/a", "/b", 302), R("b", "/b", "/c")], [R("a", "/a", "/b", 301), R("b", "/b", "/c", 308)],
                  [R("a", "/a", "/b"), R("b", "/b", "/c", policy="drop")]):  # fmt: skip
        issue = next(i for i in graph.validate(mixed) if i.code == "chain")
        assert issue.suggestion == [] and "not shortened" in issue.message


def test_what_else_a_set_of_rules_is_told():
    issues = graph.validate([
        R("1", "/x", "/y"), R("2", "/x", "/z"),  # one source, two destinations
        R("3", "/.well-known/acme", "/z"), R("4", "/old", "/new/", match="prefix"),
        R("5", "/q", "/n?a=1"), R("6", "/r", "/n", policy="explicit"),
        R("7", "/docs/", "/manual/", match="prefix"), R("8", "/docs/intro", "/start"),
    ], pages={"/x", "/start"})  # fmt: skip
    assert {"duplicate", "service", "prefix_slash", "query_policy"} <= set(codes(issues, "error"))
    assert {"overlap", "hides_page", "no_page"} <= set(codes(issues, "warning"))


# --- the Caddy lines --------------------------------------------------------------------------------------


LINES = [render.Line(1, "/p.php", "id=3", "exact", "/three/", "drop", 301),
         render.Line(2, "/café/", "", "exact", "/unicode/", "preserve", 308),
         render.Line(3, "/old/", "", "prefix", "/new/", "preserve", 301),
         render.Line(4, "/old/deep/", "", "prefix", "/deep/", "drop", 302),
         render.Line(5, "/a.b+c/", "", "prefix", "https://other.test/x/?ref=1", "explicit", 307),
         render.Line(6, "/gone.html", "", "exact", "/kept/", "drop", 302),
         render.Line(7, "/odd/", "", "exact", "/even/?a=1", "explicit", 301)]  # fmt: skip


def test_the_lines_are_ordered_like_resolve_and_always_the_same():
    text = render.render(LINES)
    assert text == render.render(list(reversed(LINES))), "the same rules, the same text"
    order = [text.index("redir @redirect_1"), text.index("map {path}"), text.index("redir @redirect_4"),
             text.index("redir @redirect_3")]  # fmt: skip
    assert order == sorted(order), "exact with a query, exact, then the longest prefix first"
    assert "`/café/` `/unicode/{?query}` 308" in text and text.count("\tredir ") == 5, "plain exact rules: one map"
    assert "`^/a\\.b\\+c/(.*)$`" in text, "a prefix is literal: never a pattern from an operator"
    assert render.render([]) == ""
    for bad in ("/x/`\n}", "/x/{env.KEY}", "/a b/"):  # changed in the database, past urls.py: never config
        with pytest.raises(ValueError, match="not safe"):
            render.render([render.Line(9, "/s/", "", "exact", bad, "drop", 301)])


def test_served_is_every_address_caddys_file_matcher_finds():
    assert render.served(["index.html", "a/index.html", "a/b.css", "c.html"]) == {
        "/", "/index.html", "/a/", "/a", "/a/index.html", "/a/b.css", "/c.html"}  # fmt: skip


def test_an_existing_address_goes_only_through_the_rules_that_can_answer_it():
    existing = render.served(["gone.html", "old/a/index.html", "kept/index.html"])
    text = render.render(LINES, existing=existing)
    assert text == render.render(list(reversed(LINES)), existing=existing)
    page, missing = text.split("route @pbnify_page {")[1].split("route @pbnify_missing {")
    assert "`/gone.html` `/kept/` 302" in page and "redir @redirect_3 " in page, "a rule on a page, a prefix over one"
    assert "redirect_1 " not in page and "redirect_4 " not in page and "/café/" not in page
    assert missing.count("\tredir ") == 5, "an address that does not exist: every rule, in the same order"
    assert text.count("@redirect_3 path_regexp") == 1, "a matcher both routes use is named once"
    nothing_ahead = render.render(LINES, existing=render.served(["index.html"]))
    assert "@pbnify_page" not in nothing_ahead and "route @pbnify_missing {" in nothing_ahead


CASES = {"/p.php?id=3&x=1": (301, "/three/"), "/p.php?id=4": (404, ""),
         "/caf%C3%A9/?k=1": (308, "/unicode/?k=1"), "/old/a/b?z=1": (301, "/new/a/b?z=1"),
         "/old/deep/q?z=1": (302, "/deep/q"),
         "/a.b+c/z": (307, "https://other.test/x/z?ref=1"), "/aXb+c/z": (404, ""),
         "/gone.html?q=1": (302, "/kept/"), "/odd/?b=2": (301, "/even/?a=1"),
         "/CAF%C3%A9/": (404, ""), "/nothing/": (404, "")}  # the case counts, as in resolve  # fmt: skip


def _ask_caddy(tmp_path, lines: str, cases: dict) -> None:
    with socket.socket() as s:
        s.bind(("127.0.0.1", 0))
        port = s.getsockname()[1]
    conf = tmp_path / "Caddyfile"
    site = f"http://127.0.0.1:{port} {{\n\troot * {tmp_path / 'www'}\n{lines}\tfile_server\n}}\n"
    conf.write_text("{\n\tadmin off\n\tauto_https off\n}\n" + site)
    proc = subprocess.Popen([CADDY, "run", "--config", str(conf), "--adapter", "caddyfile"],
                            stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)  # fmt: skip
    try:
        for _ in range(50):
            try:
                httpx.get(f"http://127.0.0.1:{port}/", timeout=1)
                break
            except httpx.HTTPError:
                time.sleep(0.1)
        for path, (status, location) in cases.items():
            r = httpx.get(f"http://127.0.0.1:{port}{path}", follow_redirects=False)
            got = r.headers.get("location", "").replace(f"http://127.0.0.1:{port}", "")
            assert (r.status_code, got) == (status, location), path
    finally:
        proc.terminate()
        proc.wait(timeout=10)


@pytest.mark.skipif(not CADDY, reason="no Caddy binary (CADDY_BIN)")
def test_a_real_caddy_answers_as_resolve_says(tmp_path):
    (tmp_path / "www").mkdir()
    _ask_caddy(tmp_path, render.render(LINES), CASES)


@pytest.mark.skipif(not CADDY, reason="no Caddy binary (CADDY_BIN)")
def test_a_real_caddy_answers_the_same_with_the_files_known(tmp_path):
    """The two routes give every request the answer one route gives: a rule over a page still wins, a prefix over
    a file still answers it, the site's pages are served."""
    files = ["index.html", "gone.html", "old/a/b", "old/deep/q", "page/index.html", "a.b+c/z"]
    for rel in files:
        (tmp_path / "www" / rel).parent.mkdir(parents=True, exist_ok=True)
        (tmp_path / "www" / rel).write_text("x")
    lines = render.render(LINES, existing=render.served(files))
    assert "route @pbnify_page" in lines
    _ask_caddy(tmp_path, lines, {**CASES, "/page/": (200, ""), "/page": (308, "/page/"), "/": (200, "")})


# --- deploys through the site's snippet ----------------------------------------------------------------


@pytest.fixture
def live(make_site, settings):
    settings.CADDY_BIN = CADDY or ""
    site = make_site()
    run_job(create_job("launch_site", site).pk)
    site.refresh_from_db()
    assert site.status == Site.Status.LIVE
    return site


@pytest.fixture
def admin(db):
    return User.objects.create_superuser("boss", password="x")


def snippet(site) -> str:
    deployer = get_deployer(site.server)
    return (Path(deployer.node_root) / "caddy" / f"{site.domain.name}.caddy").read_text()


def add(site, source, dest, user=None, **fields) -> RedirectRule:
    return services.save_rule(site, {"source": source, "destination_url": dest, **fields}, user)


pytestmark = pytest.mark.django_db


def test_rules_go_live_with_a_deploy_and_only_then(live, admin):
    rule = add(live, "/old-page/", "/ingredients/", admin)
    assert rule.state == S.DRAFT and rule.live is None
    assert "redirect" not in snippet(live), "a draft is not on the site"
    job = services.request_deploy(live, admin)  # eager: runs at once
    assert Job.objects.get(pk=job.pk).status == Job.Status.SUCCEEDED, Job.objects.get(pk=job.pk).error
    rule.refresh_from_db()
    assert rule.state == S.ACTIVE and rule.live["destination"] == "/ingredients/"
    assert "`/old-page/` `/ingredients/{?query}` 301" in snippet(live)
    assert RedirectRevision.objects.filter(site=live).count() == 1

    services.save_rule(live, {"destination_url": "/routine/"}, admin, rule)
    rule.refresh_from_db()
    assert rule.state == S.DRAFT and rule.live["destination"] == "/ingredients/", "edited: live as deployed"
    run_job(create_job("redeploy_site", live).pk)  # a release deploy writes what is live, not the edit
    assert "/ingredients/" in snippet(live) and "/routine/" not in snippet(live)

    services.delete_rule(rule, admin)
    assert "/ingredients/" in snippet(live), "deleted: still served until the deploy that takes it out"
    services.request_deploy(live, admin)
    assert not RedirectRule.objects.filter(pk=rule.pk).exists() and render.HEADER not in snippet(live)

    first = RedirectRevision.objects.filter(site=live).order_by("created_at").first()
    services.rollback(first, admin)
    back = RedirectRule.objects.get(site=live, source_path="/old-page/")
    assert back.state == S.ACTIVE and "`/old-page/` `/ingredients/" in snippet(live), "the first deploy again"


def test_the_snippet_sorts_the_rules_by_the_live_releases_files(live, admin):
    from apps.deploy.services import rollback

    look = Look.for_site(live)
    page = f"/{look.slugs['privacy']}/"
    add(live, page, "/elsewhere/", admin)
    add(live, "/never-was/", "/", admin)
    services.request_deploy(live, admin)
    conf = snippet(live)
    ahead = conf.split("route @pbnify_page {")[1].split("route @pbnify_missing {")[0]
    assert f"`{page}`" in ahead and "/never-was/" not in ahead, "a rule over a page answers it; the rest wait"
    first = live.current_release
    run_job(create_job("redeploy_site", live).pk)
    live.refresh_from_db()
    (domain_dir(django_settings.BUILD_ROOT, live.domain.name) / first / page.strip("/") / "index.html").unlink()
    rollback(live)
    assert "route @pbnify_page" not in snippet(live), "a rollback writes the snippet for the release it serves"


def test_a_site_with_very_many_rules_hears_about_it():
    rules = [graph.Rule(str(i), f"/p{i}/", "/", 301) for i in range(graph.MANY_RULES + 1)]
    rules += [graph.Rule(f"q{i}", "/index.php", "/", 301, query=f"id={i}") for i in range(graph.MANY_MATCHERS + 1)]
    codes = {i.code: i.severity for i in graph.validate(rules)}
    assert codes.get("many_rules") == "warning" and codes.get("many_matchers") == "warning"
    assert "many_rules" not in {i.code for i in graph.validate(rules[:10])}


def test_a_deploy_refuses_rules_with_errors_and_nothing_to_deploy(live, admin):
    with pytest.raises(services.ValidationError, match="Nothing to deploy"):
        services.request_deploy(live, admin)
    add(live, "/a", "/b", admin)
    add(live, "/b", "/a", admin)
    with pytest.raises(services.ValidationError, match="loop"):
        services.request_deploy(live, admin)
    assert NotificationEvent.objects.filter(event_type="redirects.loop").exists()
    assert not Job.objects.filter(job_type=services.DEPLOY_JOB).exists()


@pytest.mark.skipif(not CADDY, reason="no Caddy binary (CADDY_BIN)")
def test_a_snippet_caddy_refuses_puts_the_old_one_back(live, admin, monkeypatch):
    add(live, "/fine/", "/ingredients/", admin)
    services.request_deploy(live, admin)
    before = snippet(live)
    bad = add(live, "/broken/", "/x/", admin)
    # past every check (urls.py, graph, render): lines Caddy itself must refuse
    monkeypatch.setattr(services, "candidate_config", lambda site: "\tno_such_directive /x/\n")
    job = services.request_deploy(live, admin)
    job.refresh_from_db()
    assert job.status == Job.Status.FAILED and "caddy validate" in job.error
    assert snippet(live) == before, "the working snippet back"
    bad.refresh_from_db()
    assert bad.state == S.FAILED and bad.live is None
    assert NotificationEvent.objects.filter(event_type="redirects.deploy_failed").exists()


def test_rules_wrong_on_the_live_site_put_the_old_snippet_back(live, admin, monkeypatch):
    add(live, "/fine/", "/ingredients/", admin)
    services.request_deploy(live, admin)
    before = snippet(live)
    rule = add(live, "/new-one/", "/routine/", admin)

    def wrong(rule, data=None):
        return tester.RedirectCheck.objects.create(rule=rule, url="x", ok=False, result="answered 200, not 301")

    monkeypatch.setattr(tester, "check", wrong)
    job = services.request_deploy(live, admin)
    job.refresh_from_db()
    assert job.status == Job.Status.FAILED and "answered 200" in job.error
    assert snippet(live) == before
    rule.refresh_from_db()
    assert rule.state == S.FAILED and rule.live is None
    assert NotificationEvent.objects.filter(event_type="redirects.verify_failed").exists()


def test_a_deploy_waits_for_the_sites_jobs_queued_before_it(live, admin):
    earlier = create_job("redeploy_site", live)  # queued, not run
    add(live, "/x/", "/ingredients/", admin)
    job = services.request_deploy(live, admin)
    job.refresh_from_db()
    assert job.status == Job.Status.WAITING and f"job #{earlier.pk}" in job.error
    run_job(earlier.pk)
    assert run_job(job.pk).status == Job.Status.SUCCEEDED


# --- CSV ---------------------------------------------------------------------------------------------------


def test_a_csv_is_previewed_then_applied_as_confirmed(live, admin):
    existing = add(live, "/kept/", "/ingredients/", admin)
    text = ("﻿source_url,destination_url,status_code\n"
            "/old-guide/,/routine/,308\n"
            "/old-guide/,/skin-types/,301\n"  # the same source again
            "/kept/,/routine/,301\n"  # exists: skipped or updated
            "/loop-a/,/loop-b/,301\n/loop-b/,/loop-a/,301\n"
            "/bad/,javascript:alert(1),301\n/temp/,/routine/,303\n")  # fmt: skip
    batch = importer.preview(live, text, filename="r.csv", user=admin)
    rows = {r["line"]: r for r in batch.rows}
    assert rows[2]["action"] == "create" and rows[3]["action"] == "invalid" and "line 2" in rows[3]["errors"][0]
    assert rows[4]["action"] == "skip"
    assert rows[5]["action"] == rows[6]["action"] == "invalid" and "loop" in rows[5]["errors"][0].lower()
    assert rows[7]["action"] == "invalid" and rows[8]["action"] == "invalid"
    assert RedirectRule.objects.filter(site=live).count() == 1, "nothing applied by a preview"

    update = importer.preview(live, text, user=admin, mode="update")
    assert {r["line"]: r for r in update.rows}[4]["action"] == "update"
    out = importer.apply(update, admin, lines=[4])
    assert out["applied"] == 1
    existing.refresh_from_db()
    assert existing.destination_url == "/routine/"
    with pytest.raises(services.ValidationError):
        importer.apply(update, admin)
    assert NotificationEvent.objects.filter(event_type="redirects.batch_completed").exists()
    assert importer.apply(batch, admin)["applied"] == 1 and RedirectRule.objects.filter(site=live).count() == 2


def test_a_csv_that_is_not_one():
    for text in ("a,b\n1,2\n", "source_url\n/x\n"):
        with pytest.raises(services.ValidationError, match="Columns"):
            importer.read(text)


# --- the tester ------------------------------------------------------------------------------------------


def hosts(routes: dict):
    def handler(request: httpx.Request) -> httpx.Response:
        status, location = routes.get(str(request.url), (200, ""))
        return httpx.Response(status, headers={"location": location} if location else {})

    return httpx.MockTransport(handler)


def test_the_tester_follows_the_site_only_and_stops_at_loops(db, monkeypatch):
    cfg = RedirectSettings.current()
    monkeypatch.setattr(http, "TRANSPORT_OVERRIDE", hosts({
        "https://glow.test/a": (301, "/b"), "https://glow.test/b": (308, "https://glow.test/c"),
        "https://glow.test/l1": (301, "/l2"), "https://glow.test/l2": (301, "/l1"),
        "https://glow.test/out": (302, "https://elsewhere.test/x"),
        "https://glow.test/inside": (302, "http://127.0.0.1/admin"),
    }))  # fmt: skip
    t = tester.trace("https://glow.test/a", "glow.test", cfg)
    assert [h.status for h in t.hops] == [301, 308, 200] and t.final.url == "https://glow.test/c"
    assert tester.trace("https://glow.test/l1", "glow.test", cfg).stopped.startswith("a loop")
    out = tester.trace("https://glow.test/out", "glow.test", cfg)
    assert len(out.hops) == 1 and "not followed" in out.stopped, "another site: not followed by default"
    cfg.test_external = True
    inside = tester.trace("https://glow.test/inside", "glow.test", cfg)
    assert len(inside.hops) == 1 and "not a public address" in inside.stopped, "never into the platform's network"
    cfg.max_hops = 1
    assert "more than 1" in tester.trace("https://glow.test/a", "glow.test", cfg).stopped


def test_the_tester_says_what_the_site_answered(live, admin, monkeypatch):
    rule = add(live, "/p.php?id=3", "/three/", admin, query_policy="drop")
    live.server.provider.api_type = "manual"
    live.server.provider.save()
    monkeypatch.setattr(http, "TRANSPORT_OVERRIDE", hosts({"https://glow.test/p.php?id=3": (301, "/three/")}))
    result = tester.check(rule, services.snapshot(rule))
    assert result.ok and result.observed_location == "https://glow.test/three/" and result.hops == 1
    monkeypatch.setattr(http, "TRANSPORT_OVERRIDE", hosts({"https://glow.test/p.php?id=3": (302, "/elsewhere/")}))
    wrong = tester.check(rule, services.snapshot(rule))
    assert not wrong.ok and "302, not 301" in wrong.result


# --- proposals ------------------------------------------------------------------------------------------


def test_the_archives_addresses_with_a_query_are_proposed_as_drafts(live, admin):
    from apps.wayback.models import WaybackFile, WaybackSnapshotPlan

    plan = WaybackSnapshotPlan.objects.create(site=live, source_host="glow.test")
    WaybackFile.objects.create(plan=plan, file_id="page__qabc123def456.php", original_url="http://glow.test/page.php?id=3",
                               timestamp="20100101000000", status="saved")  # fmt: skip
    WaybackFile.objects.create(plan=plan, file_id="about/", original_url="http://glow.test/about/",
                               timestamp="20100101000000", status="saved")  # fmt: skip
    assert auto.wayback_addresses(live, admin) == 1
    rule = RedirectRule.objects.get(site=live)
    assert (rule.source, rule.destination_url, rule.query_policy, rule.state) == (
        "/page.php?id=3", "/page__qabc123def456.php/", "drop", S.DRAFT)  # fmt: skip
    assert auto.wayback_addresses(live, admin) == 0, "proposed once"


# --- the API --------------------------------------------------------------------------------------------


def test_the_api_and_who_may_use_it(live, admin):
    api = APIClient()
    api.force_authenticate(admin)
    r = api.post("/api/redirects/", {"site": live.pk, "source": "/old/", "destination_url": "/ingredients/"},
                 format="json")  # fmt: skip
    assert r.status_code == 201 and r.json()["state"] == S.DRAFT and r.json()["pending"]
    rid = r.json()["id"]
    assert api.post("/api/redirects/", {"site": live.pk, "source": "/old/", "destination_url": "/x/"},
                    format="json").status_code == 400, "one rule a source"  # fmt: skip
    assert api.post("/api/redirects/", {"site": live.pk, "source": "/y/", "destination_url": "javascript:x"},
                    format="json").json()["errors"]["destination_url"]  # fmt: skip
    assert api.get(f"/api/redirects/?site={live.pk}").json()["count"] == 1
    assert api.post("/api/redirects/deploy/", {"site": live.pk}, format="json").status_code == 200
    assert api.get(f"/api/redirects/history/?site={live.pk}").json()["revisions"]
    export = b"".join(api.get(f"/api/redirects/export/?site={live.pk}").streaming_content).decode()
    assert "/old/,/ingredients/,301" in export
    assert api.patch(f"/api/redirects/{rid}/", {"status_code": 302}, format="json").json()["pending"]
    assert api.put("/api/redirects/settings/", {"max_hops": 3}, format="json").json()["max_hops"] == 3

    operator = User.objects.create_user("op", password="x", is_staff=True)
    api.force_authenticate(operator)
    assert api.get("/api/redirects/").json()["count"] == 0, "only the rules of the sites they may see"
    assert api.patch(f"/api/redirects/{rid}/", {"status_code": 301}, format="json").status_code == 404
    assert api.post("/api/redirects/", {"site": live.pk, "source": "/z/", "destination_url": "/"},
                    format="json").status_code == 404  # fmt: skip
    assert api.put("/api/redirects/settings/", {"max_hops": 9}, format="json").status_code == 403


# --- many rules ---------------------------------------------------------------------------------------------


def test_tens_of_thousands_of_rules_are_checked_in_a_moment():
    rules = [R(str(i), f"/old-{i}.html", f"/new-{i}/") for i in range(20000)]
    rules += [R(f"c{i}", f"/new-{i}/", f"/final-{i}/") for i in range(0, 20000, 10)]  # chains
    rules += [R(f"p{i}", f"/cat-{i}/", f"/c/{i}/", match="prefix") for i in range(200)]
    started = time.monotonic()
    issues = graph.validate(rules, pages={f"/new-{i}/" for i in range(20000)})
    assert time.monotonic() - started < 3, "rules by path, not every rule against every other (was ~20 s)"
    assert len([i for i in issues if i.code == "chain"]) == 2000


def test_a_deploy_asks_the_rules_it_changed_and_a_few_others(live, admin, monkeypatch):
    for n in range(6):
        add(live, f"/kept-{n}/", "/ingredients/", admin)
    services.request_deploy(live, admin)
    new = add(live, "/new-one/", "/routine/", admin)
    asked = []
    real = tester.check
    monkeypatch.setattr(tester, "check", lambda rule, data=None, **kw: asked.append(rule.pk) or real(rule, data, **kw))
    monkeypatch.setattr(pipeline, "CANARY", 2)
    services.request_deploy(live, admin)
    assert new.pk in asked
    assert len(asked) == 3, "the changed rule and two unchanged ones, not all seven"


def test_many_rules_are_asked_at_once_and_no_more_after_enough_failed(live, admin, monkeypatch):
    rules = [add(live, f"/r-{n}/", "/ingredients/", admin) for n in range(30)]
    monkeypatch.setattr(tester, "_fake", lambda rule: False)
    monkeypatch.setattr(tester, "trace", lambda url, domain, cfg=None: tester.Trace([tester.Hop(url, 200)]))
    monkeypatch.setattr(tester, "WORKERS", 1)
    checks = tester.check_many([(r, services.snapshot(r)) for r in rules], stop_after=3)
    assert len(checks) == 3 and not any(c.ok for c in checks)
    assert len(tester.check_many([(r, services.snapshot(r)) for r in rules[:5]])) == 5


def test_a_group_switch_checks_each_site_once(live, admin, monkeypatch):
    rules = [add(live, f"/g-{n}/", "/ingredients/", admin) for n in range(10)]
    calls = []
    real = services.validate
    monkeypatch.setattr(services, "validate", lambda site, user=None: calls.append(site.pk) or real(site, user))
    assert services.set_enabled(rules, False, admin) == 10
    assert calls == [live.pk]
    assert RedirectRule.objects.filter(site=live, state=S.DISABLED).count() == 10


def test_a_page_of_rules_costs_the_same_queries_however_many_rules(live, admin):
    from django.db import connection
    from django.test.utils import CaptureQueriesContext

    api = APIClient()
    api.force_authenticate(admin)

    def queries(n):
        for i in range(n):
            rule = add(live, f"/q-{n}-{i}/", "/ingredients/", admin)
            tester.RedirectCheck.objects.create(rule=rule, url="x", ok=True, result="ok")
        with CaptureQueriesContext(connection) as ctx:
            body = api.get(f"/api/redirects/?site={live.pk}").json()
        assert all(r["last_check"]["ok"] for r in body["results"])
        return len(ctx.captured_queries)

    assert queries(2) == queries(20), "the last checks in one query, not one a rule"


def test_one_rule_is_deleted_from_the_api_at_once_or_at_the_deploy(live, admin):
    api = APIClient()
    api.force_authenticate(admin)
    draft = add(live, "/draft/", "/ingredients/", admin)
    assert api.get(f"/api/redirects/?site={live.pk}").json()["results"][0]["live_on_site"] is False
    assert api.delete(f"/api/redirects/{draft.pk}/").json() == {"deleted": True, "remove_on_deploy": False}
    assert not RedirectRule.objects.filter(pk=draft.pk).exists(), "never on the site: gone at once"

    served = add(live, "/served/", "/ingredients/", admin)
    services.request_deploy(live, admin)
    assert api.get(f"/api/redirects/?site={live.pk}").json()["results"][0]["live_on_site"] is True
    assert api.delete(f"/api/redirects/{served.pk}/").json() == {"deleted": False, "remove_on_deploy": True}
    assert "/served/" in snippet(live), "on the site until the deploy that takes it out"
    waiting = api.get("/api/redirects/").json()["undeployed"]
    assert waiting == [{"site": live.pk, "domain": live.domain.name, "changes": 1}], "said above the list"
    services.request_deploy(live, admin)
    assert not RedirectRule.objects.filter(pk=served.pk).exists() and "/served/" not in snippet(live)
    assert api.get("/api/redirects/").json()["undeployed"] == []
    from apps.notifications.models import NotificationEvent

    done = NotificationEvent.objects.filter(event_type="redirects.deploy_succeeded").latest("pk")
    assert done.metadata["removed"] == 1 and "1 removed" in done.message


def test_a_draft_tested_on_the_live_site_says_it_is_not_deployed(live, admin, monkeypatch):
    api = APIClient()
    api.force_authenticate(admin)
    rule = add(live, "/old-home/", "/ingredients/", admin)
    monkeypatch.setattr(tester, "_fake", lambda rule: False)
    monkeypatch.setattr(tester, "trace", lambda url, domain, cfg=None: tester.Trace([tester.Hop(url, 200)]))
    r = api.post("/api/redirects/test/", {"rule": rule.pk}, format="json").json()
    assert not r["ok"] and r["result"].startswith("not on the site yet: a draft until deployed")
