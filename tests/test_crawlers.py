"""Crawler access: rules → Caddy config, the same decision in Python and in a real Caddy, safe applies with
rollback, gradual rollouts, reproducible experiments and their metrics."""

import json
import os
import shutil
import socket
import subprocess
import time
from pathlib import Path

import httpx
import pytest
from django.contrib.auth import get_user_model
from django.core.exceptions import ValidationError
from rest_framework.test import APIClient

from apps.core.jobs import create_job, run_job
from apps.core.models import AuditLog, Job
from apps.crawlers import metrics
from apps.crawlers.models import (
    Action,
    CrawlerRule,
    Experiment,
    ExperimentAssignment,
    ExperimentVariant,
    Rollout,
    SiteAccessState,
    SiteCrawlerOverride,
)
from apps.crawlers.policy import AccessPolicy, Entry, InvalidRule, effective_policy, validate_rule
from apps.crawlers.services import apply_site, pending_sites, start_experiment, start_rollout, waves
from apps.crawlers.signatures import BROWSER_SAMPLES, SEARCH_ENGINE_SAMPLES
from apps.crawlers.tasks import collect_metrics, results
from apps.deploy.caddy import caddy_site_config
from apps.deploy.deployers import LocalDeployer, parse_server_load
from apps.infra.models import HostingProvider, Server

pytestmark = pytest.mark.django_db

AHREFS = "Mozilla/5.0 (compatible; AhrefsBot/7.0; +http://ahrefs.com/robot/)"
SEMRUSH = "Mozilla/5.0 (compatible; SemrushBot/7~bl; +http://www.semrush.com/bot.html)"
MJ12 = "Mozilla/5.0 (compatible; MJ12bot/v1.4.8; http://mj12bot.com/)"
UPTIME = "Mozilla/5.0+(compatible; UptimeRobot/2.0; http://www.uptimerobot.com/)"
CURL = "curl/8.10.1"
CADDY = os.environ.get("CADDY_BIN") or shutil.which("caddy")
needs_caddy = pytest.mark.skipif(not CADDY, reason="no caddy binary (set CADDY_BIN)")


def rule(name, action, enabled=True, **kw):
    r = CrawlerRule.objects.get(name=name)
    r.action, r.enabled = action, enabled
    for k, v in kw.items():
        setattr(r, k, v)
    r.save()
    return r


def launch(site):
    job = create_job("launch_site", site)
    assert run_job(job.pk).status == Job.Status.SUCCEEDED, job.error
    site.refresh_from_db()
    return site


def snippet(site) -> Path:
    return LocalDeployer(site.server).node_root / "caddy" / f"{site.domain.name}.caddy"


def admin_client():
    user = get_user_model().objects.create_superuser("root", password="pw-12345")
    c = APIClient()
    c.force_authenticate(user)
    return c


# --- generator ------------------------------------------------------------------------------------------
def test_registry_starts_blocking_nothing(make_site):
    assert CrawlerRule.objects.count() > 20
    assert not CrawlerRule.objects.exclude(action=Action.ALLOW).exists(), "nothing blocks by default"
    assert set(CrawlerRule.objects.filter(enabled=True).values_list("category", flat=True)) == {"search_engines"}
    site = make_site()
    policy = effective_policy(site)
    assert policy.render() == "" and not policy.logging
    # with the seeded registry a site's config is exactly what it is without the module: the access log only
    # (every site writes one: Traffic counts from it)
    assert caddy_site_config("glow.test", "/srv/sites/glow.test", access=policy, access_log="/x.log") == (
        caddy_site_config("glow.test", "/srv/sites/glow.test", access_log="/x.log")
    )
    assert "output file /x.log" in caddy_site_config("glow.test", "/srv/sites/glow.test", access_log="/x.log")


def test_every_action_renders_and_matches_the_python_decision(make_site):
    site = make_site()
    rule("AhrefsBot", Action.FORBID)
    rule("SemrushBot", Action.THROTTLE, retry_after=120)
    rule("MJ12bot", Action.LOG)
    rule("UptimeRobot", Action.ALLOW)
    policy = effective_policy(site)
    conf = caddy_site_config("glow.test", "/srv/sites/glow.test", access=policy, access_log="/var/log/caddy/g.log")
    assert "respond @crawler_forbid 403" in conf
    assert 'header @crawler_throttle_120 Retry-After "120"' in conf and "respond @crawler_throttle_120 429" in conf
    assert "output file /var/log/caddy/g.log" in conf and "format json" in conf
    assert conf.index("respond @crawler_forbid") < conf.index("file_server")
    assert conf.count("not header_regexp User-Agent") == 2, "both blocking matchers exempt search engines"
    assert policy.classify(AHREFS)[0] == Action.FORBID
    assert policy.classify(SEMRUSH)[0] == Action.THROTTLE
    assert policy.classify(MJ12)[0] == Action.LOG
    assert policy.classify(UPTIME)[0] == Action.ALLOW
    assert policy.classify(BROWSER_SAMPLES[0]) == (None, None)
    for ua in SEARCH_ENGINE_SAMPLES:
        assert policy.classify(ua)[0] == Action.ALLOW, ua


def test_search_engines_are_never_blocked(make_site):
    for action in (Action.FORBID, Action.THROTTLE):
        with pytest.raises(InvalidRule):
            validate_rule(pattern="googlebot", match="contains", category="search_engines", action=action)
        with pytest.raises(InvalidRule, match="search engine"):  # filed elsewhere, still a search engine
            validate_rule(pattern="bingbot", match="contains", category="custom", action=action)
    # A broad pattern that would also catch a search engine, set directly in the database: still exempt.
    CrawlerRule.objects.create(name="any bot", category="generic", pattern="bot", action=Action.FORBID, enabled=True)
    policy = effective_policy(make_site())
    assert policy.classify(AHREFS)[0] == Action.FORBID
    for ua in SEARCH_ENGINE_SAMPLES:
        assert policy.classify(ua)[0] == Action.ALLOW, ua
    # and a search-engine rule given a blocking action behind validation's back only logs
    rule("Googlebot", Action.FORBID)
    entry = next(e for e in effective_policy(make_site("b.test")).entries if e.name == "Googlebot")
    assert entry.action == Action.LOG


@pytest.mark.parametrize(
    ("pattern", "match"),
    [("Mozilla", "contains"), ("Safari", "contains"), ("ab", "contains"), ("x`y", "contains"), ('a"b', "contains"),
     ("(?=bot)", "regex"), ("(a)\\1", "regex"), ("a|", "regex"), ("[", "regex"), (".*", "regex")],
)  # fmt: skip
def test_rules_that_would_misfire_are_refused(pattern, match):
    with pytest.raises(InvalidRule):
        validate_rule(pattern=pattern, match=match, category="custom", action=Action.FORBID)


def test_regex_and_special_characters_are_escaped_for_both_engines(make_site):
    CrawlerRule.objects.create(name="odd", category="custom", pattern="Bot (v1.0)+", action=Action.FORBID, enabled=True)
    CrawlerRule.objects.create(name="re", category="custom", pattern=r"^libwww-perl/\d", match="regex",
                               action=Action.FORBID, enabled=True)  # fmt: skip
    policy = effective_policy(make_site())
    assert r"Bot \(v1\.0\)\+" in policy.render()
    assert policy.classify("x Bot (v1.0)+ y")[0] == Action.FORBID
    assert policy.classify("Bot v1.0")[0] is None
    assert policy.classify("libwww-perl/6.72")[0] == Action.FORBID
    assert policy.classify("my libwww-perl/6")[0] is None


def test_precedence_experiment_then_site_then_default(make_site):
    site, other = make_site(), make_site("other.test")
    ahrefs = rule("AhrefsBot", Action.LOG)
    SiteCrawlerOverride.objects.create(site=site, rule=ahrefs, action=Action.FORBID)
    assert effective_policy(site).classify(AHREFS)[0] == Action.FORBID
    assert effective_policy(other).classify(AHREFS)[0] == Action.LOG
    rule("AhrefsBot", Action.LOG, enabled=False)
    assert effective_policy(other).classify(AHREFS)[0] is None, "a rule that is off does nothing"
    assert effective_policy(site).classify(AHREFS)[0] == Action.FORBID, "an override applies even then"
    exp = Experiment.objects.create(name="t", status=Experiment.Status.RUNNING)
    exp.rules.add(ahrefs)
    v = ExperimentVariant.objects.create(experiment=exp, key="B", action=Action.THROTTLE)
    ExperimentAssignment.objects.create(experiment=exp, site=site, variant=v, bucket=1)
    policy = effective_policy(site)
    assert policy.classify(AHREFS)[0] == Action.THROTTLE and policy.in_experiment
    assert next(e for e in policy.entries if e.name == "AhrefsBot").source == f"experiment:{exp.pk}:B"


# --- a real Caddy -----------------------------------------------------------------------------------------
def _free_port() -> int:
    with socket.socket() as s:
        s.bind(("127.0.0.1", 0))
        return s.getsockname()[1]


@needs_caddy
def test_caddy_validates_and_answers_as_the_policy_says(make_site, tmp_path):
    site = make_site()
    rule("AhrefsBot", Action.FORBID)
    rule("SemrushBot", Action.THROTTLE, retry_after=90)
    rule("MJ12bot", Action.LOG)
    rule("UptimeRobot", Action.ALLOW)
    CrawlerRule.objects.create(name="all bots", category="generic", pattern="bot", action=Action.FORBID, enabled=True)
    rule("curl", Action.THROTTLE)
    policy = effective_policy(site)
    root = tmp_path / "site"
    (root / "current").mkdir(parents=True)
    (root / "current" / "index.html").write_text("<h1>hi</h1>")
    (root / "current" / "404.html").write_text("nope")
    log = tmp_path / "logs" / "glow.test.access.log"
    conf = caddy_site_config("glow.test", str(root), behind_tunnel=True, access=policy, access_log=str(log))
    (tmp_path / "glow.caddy").write_text(conf)
    port = _free_port()
    main = tmp_path / "Caddyfile"
    main.write_text(f"{{\n\tadmin off\n\thttp_port {port}\n}}\nimport {tmp_path / 'glow.caddy'}\n")
    check = subprocess.run([CADDY, "validate", "--config", str(main), "--adapter", "caddyfile"],
                           capture_output=True, text=True)  # fmt: skip
    assert check.returncode == 0, check.stderr
    proc = subprocess.Popen([CADDY, "run", "--config", str(main), "--adapter", "caddyfile"],
                            stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)  # fmt: skip
    try:
        url = f"http://127.0.0.1:{port}/"
        for _ in range(50):
            try:
                httpx.get(url, headers={"Host": "glow.test"})
                break
            except httpx.HTTPError:
                time.sleep(0.1)
        expected = {Action.FORBID: 403, Action.THROTTLE: 429}
        uas = [AHREFS, SEMRUSH, MJ12, UPTIME, CURL, "SomeOtherBot/1.0", *BROWSER_SAMPLES, *SEARCH_ENGINE_SAMPLES]
        for ua in uas:
            resp = httpx.get(url, headers={"Host": "glow.test", "User-Agent": ua})
            want = expected.get(policy.classify(ua)[0], 200)
            assert resp.status_code == want, (ua, resp.status_code, want)
            if want == 200:
                assert "hi" in resp.text
            assert "Strict-Transport-Security" in resp.headers, "security headers on every answer"
        throttled = httpx.get(url, headers={"Host": "glow.test", "User-Agent": CURL})
        assert throttled.status_code == 429 and throttled.headers["Retry-After"] == "3600"
    finally:
        proc.terminate()
        proc.wait(10)
    records = metrics.parse(log.read_text())
    assert len(records) == len(uas) + 1 + 1  # + the readiness probe
    stats = metrics.summarize(records, policy, [r"ahrefsbot", r"semrushbot"])
    assert stats["all"]["false_blocks"] == 0 and stats["all"]["search_engines_blocked"] == 0
    # "all bots" (403) also catches SemrushBot: 403 wins over 429
    assert stats["test"]["requests"] == 2 and stats["test"]["statuses"] == {"403": 2}
    stats = metrics.summarize(records, policy, ["curl/"])
    assert stats["test"]["statuses"] == {"429": 2} and stats["test"]["repeats"] == 1, "curl asked twice"


@needs_caddy
def test_local_apply_refuses_a_config_caddy_rejects(make_site, settings, monkeypatch):
    settings.CADDY_BIN = CADDY
    site = launch(make_site())
    before = snippet(site).read_text()
    rule("AhrefsBot", Action.FORBID)
    monkeypatch.setattr("apps.crawlers.policy.AccessPolicy.render", lambda self, indent="\t": "\tnot_a_directive x\n")
    result = apply_site(site)
    assert not result["ok"] and "caddy validate" in result["error"]
    assert snippet(site).read_text() == before, "the previous config is back"
    assert SiteAccessState.objects.get(site=site).last_result["ok"] is False


# --- applying ---------------------------------------------------------------------------------------------
def test_deploy_records_what_is_applied_and_changes_show_as_pending(make_site):
    site = launch(make_site())
    state = SiteAccessState.objects.get(site=site)
    assert state.applied_hash == effective_policy(site).access_hash() and state.applied_config
    assert pending_sites() == []
    rule("AhrefsBot", Action.FORBID)
    assert pending_sites() == [site]
    result = apply_site(site)
    assert result["ok"] and not result["rolled_back"], result
    assert "respond @crawler_forbid 403" in snippet(site).read_text()
    state.refresh_from_db()
    assert "crawler_forbid" in state.applied_config and "crawler_forbid" not in state.previous_config
    assert pending_sites() == []


def test_failed_health_check_rolls_the_config_back(make_site, monkeypatch):
    site = launch(make_site())
    before = snippet(site).read_text()
    rule("AhrefsBot", Action.FORBID)
    monkeypatch.setattr("apps.crawlers.services.local_health",
                        lambda deployer, domain: {"ok": False, "problems": ["status 502"]})  # fmt: skip
    result = apply_site(site)
    assert result == {**result, "ok": False, "rolled_back": True, "error": "status 502"}
    assert snippet(site).read_text() == before
    assert pending_sites() == [site], "still to be applied"


def test_rollback_endpoint_puts_the_previous_config_back(make_site):
    site = launch(make_site())
    original = snippet(site).read_text()
    rule("AhrefsBot", Action.FORBID)
    assert apply_site(site)["ok"]
    r = admin_client().post(f"/api/sites/{site.pk}/crawler_rollback/", format="json")
    assert r.status_code == 200 and r.json()["restored"], r.json()
    assert snippet(site).read_text() == original
    assert r.json()["policy"]["pending"] is True
    assert AuditLog.objects.filter(details__action="crawler_rollback").exists()


def test_rollout_goes_server_by_server_canary_first_and_halts_on_a_failure(make_site, monkeypatch):
    # fake servers hold 2 sites each: 5 sites on 3 servers
    sites = [launch(make_site(f"s{i}.test")) for i in range(5)]
    servers = list(dict.fromkeys(s.server_id for s in sites))
    assert len(servers) == 3
    assert waves([1, 2, 3, 4, 5, 6], 2) == [[1], [2, 3], [4, 5], [6]]
    rule("AhrefsBot", Action.FORBID)
    writes = []
    real_write = LocalDeployer.write_web

    def counting(self, configs):
        writes.append(sorted(configs))
        return real_write(self, configs)

    monkeypatch.setattr(LocalDeployer, "write_web", counting)
    on_second = {s.domain.name for s in sites if s.server_id == servers[1]}
    from apps.crawlers import services

    real_health = services._health

    def health(site, deployer, policy):
        return (["status 502"], [], []) if site.domain.name in on_second else real_health(site, deployer, policy)

    monkeypatch.setattr(services, "_health", health)
    rollout = start_rollout([s.pk for s in sites], "test", batch_size=1)
    assert rollout.status == Rollout.Status.HALTED
    assert len(writes) == 2 and all(len(w) == 2 for w in writes), "one write per server, both its sites at once"
    third = [s for s in sites if s.server_id == servers[2]]
    assert not any(str(s.pk) in rollout.results for s in third), "the server after the failure is never touched"
    failed = [rollout.results[str(s.pk)] for s in sites if s.domain.name in on_second]
    assert all(r["rolled_back"] and not r["ok"] for r in failed)
    assert all("crawler_forbid" not in snippet(s).read_text() for s in sites if s.domain.name in on_second)
    assert all("crawler_forbid" in snippet(s).read_text() for s in sites if s.server_id == servers[0])
    assert set(pending_sites()) == {s for s in sites if s.server_id != servers[0]}


# --- experiments ------------------------------------------------------------------------------------------
def _experiment(sites, rules=("AhrefsBot", "SemrushBot")):
    exp = Experiment.objects.create(name="Bots A/B/C", hypothesis="429 sheds load like 403 without errors")
    exp.rules.set(CrawlerRule.objects.filter(name__in=rules))
    exp.sites.set(sites)
    for key, act in (("A", Action.LOG), ("B", Action.THROTTLE), ("C", Action.FORBID)):
        ExperimentVariant.objects.create(experiment=exp, key=key, action=act)
    return exp


def test_assignment_is_reproducible_balanced_and_audited(make_site):
    sites = [launch(make_site(f"x{i}.test")) for i in range(7)]
    exp = _experiment(sites)
    rollout = start_experiment(exp)
    assert rollout.status == Rollout.Status.SUCCEEDED, rollout.results
    first = dict(exp.assignments.values_list("site_id", "variant__key"))
    counts = sorted(list(first.values()).count(k) for k in "ABC")
    assert counts == [2, 2, 3]
    for a in exp.assignments.all():
        assert a.bucket == exp.bucket(a.site_id)
    from apps.crawlers.services import assign

    assert dict((a.site_id, a.variant.key) for a in assign(exp)) == first, "same seed, same split"
    log = AuditLog.objects.get(details__action="crawler_experiment_started")
    assert log.details["seed"] == exp.seed and len(log.details["assignments"]) == 7
    for site in sites:
        key = first[site.pk]
        conf = snippet(site).read_text()
        assert ("crawler_forbid" in conf) == (key == "C") and ("crawler_throttle" in conf) == (key == "B")
        assert ".access.log" in conf, "every group is measured, A too"


def test_experiment_refuses_what_cannot_be_compared(make_site):
    sites = [launch(make_site(f"y{i}.test")) for i in range(2)]
    exp = _experiment(sites)
    from apps.crawlers.services import ExperimentError

    with pytest.raises(ExperimentError, match="at least one site"):
        start_experiment(exp)
    exp.sites.add(launch(make_site("y2.test")))
    exp.rules.add(CrawlerRule.objects.get(name="Googlebot"))
    with pytest.raises(ExperimentError, match="Googlebot"):
        start_experiment(exp)


def _log_line(ts, ua, status, ms=2.0, uri="/"):
    request = {"client_ip": "198.51.100.1", "uri": uri, "headers": {"User-Agent": [ua]}}
    return json.dumps({"ts": ts, "status": status, "duration": ms / 1000, "request": request})


def test_metrics_are_collected_per_variant_with_the_same_measures(make_site, settings):
    sites = [launch(make_site(f"m{i}.test")) for i in range(3)]
    exp = _experiment(sites)
    start_experiment(exp)
    exp.refresh_from_db()
    t0 = exp.started_at.timestamp()
    for a in exp.assignments.select_related("site__domain", "site__server__provider", "variant"):
        log = LocalDeployer(a.site.server).access_log_path(a.site.domain.name)
        status = {"A": 200, "B": 429, "C": 403}[a.variant.key]
        lines = [_log_line(t0 - 100, AHREFS, 200)]  # before the start: not counted
        lines += [_log_line(t0 + i, AHREFS, status, ms=1 + i) for i in range(10)]
        lines += [_log_line(t0 + 1, BROWSER_SAMPLES[0], 200, uri=f"/p{i}") for i in range(5)]
        lines += [_log_line(t0 + 2, SEARCH_ENGINE_SAMPLES[0], 200)]
        log.write_text("\n".join(lines) + "\n" + '{"partial": ')  # a line still being written
    assert collect_metrics() == 3
    out = {v["key"]: v for v in results(exp)}
    for key, status in (("A", "200"), ("B", "429"), ("C", "403")):
        test = out[key]["test"]
        assert test["requests"] == 10 and test["statuses"] == {status: 10}
        assert test["p50_ms"] is not None and test["p95_ms"] >= test["p50_ms"]
        assert test["repeats"] == 9 and test["repeat_rate"] == 0.9
        assert out[key]["all"]["requests"] == 16
        assert out[key]["all"]["false_blocks"] == 0 and out[key]["all"]["search_engines_blocked"] == 0
        assert set(out[key]["server"]) >= {"cpu_pct", "ram_pct"}
    # the next collection reads only what is new
    assert collect_metrics() == 3 and all(v["test"]["requests"] == 10 for v in results(exp))


def test_metrics_flag_false_blocks_and_percentiles():
    policy = AccessPolicy(entries=[Entry(1, "Ahrefs", "seo_analytics", "ahrefsbot", Action.FORBID, "default")])
    recs = metrics.parse("\n".join([
        _log_line(1, AHREFS, 403), _log_line(2, BROWSER_SAMPLES[0], 403), _log_line(3, SEARCH_ENGINE_SAMPLES[0], 429),
    ]))  # fmt: skip
    stats = metrics.summarize(recs, policy, ["ahrefsbot"])["all"]
    assert stats["false_blocks"] == 2 and stats["search_engines_blocked"] == 1
    hist = [0] * metrics.BUCKETS
    for ms in range(1, 101):
        hist[metrics.bucket_of(ms)] += 1
    assert 45 <= metrics.percentile(hist, 0.5) <= 65 and 90 <= metrics.percentile(hist, 0.95) <= 120


def test_server_load_report_is_parsed():
    load = parse_server_load("4\n1.00 0.5 0.2 1/200 300\nMemTotal: 8000000 kB\nMemAvailable: 2000000 kB\n 51200  1.5\n")
    assert load == {"cpus": 4, "load1": 1.0, "cpu_pct": 25.0, "ram_pct": 75.0, "caddy_rss_mb": 50.0,
                    "caddy_cpu_pct": 1.5}  # fmt: skip
    assert parse_server_load("garbage") == {}


SUDO_STUB = """#!/bin/sh
# stands in for sudo on a node: validate and reload succeed unless the test says otherwise
case "$*" in
  "-n -l -u caddy "*) exit 0 ;;
  "-n -u caddy "*)
    [ -n "${FAIL_VALIDATE:-}" ] && { echo "Error: adapting config: bad directive" >&2; exit 1; }
    exit 0 ;;
  *"reload caddy"*)  # with FAIL_RELOAD the first reload fails, the one after the restore succeeds
    echo reload >> "$RELOADS"
    [ -n "${FAIL_RELOAD:-}" ] && [ ! -e "$RELOADS.once" ] && { touch "$RELOADS.once"; exit 1; }
    exit 0 ;;
esac
exit 1
"""


@pytest.mark.parametrize("failure", [None, "FAIL_VALIDATE", "FAIL_RELOAD"])
def test_node_script_installs_a_batch_or_puts_every_snippet_back(tmp_path, failure):
    """The script SshDeployer sends, run by a real shell on a directory standing in for /etc/caddy/sites."""
    from apps.deploy.deployers import restore_script, write_script

    sites, bin_dir = tmp_path / "sites", tmp_path / "bin"
    sites.mkdir()
    bin_dir.mkdir()
    (bin_dir / "sudo").write_text(SUDO_STUB)
    (bin_dir / "sudo").chmod(0o755)
    (sites / "a.test.caddy").write_text("old a\n")  # b.test has no snippet yet
    env = {**os.environ, "PATH": f"{bin_dir}:{os.environ['PATH']}", "RELOADS": str(tmp_path / "reloads")}
    if failure:
        env[failure] = "1"
    new = {"a.test": "new a `$(touch pwned)` ' \" \\\n", "b.test": "new b\n"}
    proc = subprocess.run(["sh", "-s"], input=write_script(new, str(sites)), env=env, capture_output=True, text=True)
    reloads = (tmp_path / "reloads").read_text().count("reload") if (tmp_path / "reloads").exists() else 0
    assert not (sites / "pwned").exists() and not list(sites.glob("*.had")) and not list(sites.glob("*.new"))
    if failure is None:
        assert proc.returncode == 0 and "validated" in proc.stdout and reloads == 1
        assert (sites / "a.test.caddy").read_text() == new["a.test"], "content arrives byte for byte"
        assert (sites / "b.test.caddy").read_text() == "new b\n" and (
            sites / "a.test.caddy.prev"
        ).read_text() == "old a\n"
        out = subprocess.run(["sh", "-s"], input=restore_script(["a.test", "b.test"], str(sites)), env=env,
                             capture_output=True, text=True)  # fmt: skip
        assert out.stdout.split() == ["restored", "a.test"]
        assert (sites / "a.test.caddy").read_text() == "old a\n" and not (sites / "b.test.caddy").exists()
    else:
        assert proc.returncode == (3 if failure == "FAIL_VALIDATE" else 4)
        assert (sites / "a.test.caddy").read_text() == "old a\n" and not (sites / "b.test.caddy").exists()
        assert reloads == (0 if failure == "FAIL_VALIDATE" else 2), "a refused reload is followed by one of the old"


def test_node_writes_wait_for_each_other(tmp_path):
    """A write while another holds the node's lock waits for it, so their .prev/.had files never mix."""
    import fcntl

    from apps.deploy.deployers import LOCK, write_script

    sites, bin_dir = tmp_path / "sites", tmp_path / "bin"
    sites.mkdir()
    bin_dir.mkdir()
    (bin_dir / "sudo").write_text(SUDO_STUB)
    (bin_dir / "sudo").chmod(0o755)
    env = {**os.environ, "PATH": f"{bin_dir}:{os.environ['PATH']}", "RELOADS": str(tmp_path / "reloads")}
    with open(sites / LOCK, "w") as held:
        fcntl.flock(held, fcntl.LOCK_EX)
        proc = subprocess.Popen(["sh", "-s"], stdin=subprocess.PIPE, env=env, text=True)
        proc.stdin.write(write_script({"a.test": "new a\n"}, str(sites)))
        proc.stdin.close()
        time.sleep(0.5)
        assert proc.poll() is None and not (sites / "a.test.caddy").exists(), "it waits while the lock is held"
    assert proc.wait(10) == 0 and (sites / "a.test.caddy").read_text() == "new a\n"


def test_local_writes_wait_for_each_other(make_site):
    import threading

    site = launch(make_site())
    deployer, name = LocalDeployer(site.server), site.domain.name  # no database work in the thread
    done = threading.Event()
    with deployer._lock():
        t = threading.Thread(target=lambda: (deployer.write_web({name: "x {\n}\n"}), done.set()))
        t.start()
        assert not done.wait(0.5), "a second write waits for the first"
    t.join(10)
    assert done.is_set() and snippet(site).read_text() == "x {\n}\n"


def test_ssh_deployer_sends_one_script_per_batch(monkeypatch, make_site):
    from apps.deploy.deployers import SshDeployer

    calls = []
    monkeypatch.setattr(SshDeployer, "ssh", lambda self, cmd, input_text=None: calls.append((cmd, input_text))
                        or "validated\nrestored glow.test\n")  # fmt: skip
    site = make_site()
    own = HostingProvider.objects.create(name="own", api_type="manual")
    server = Server.objects.create(provider=own, name="n1", ipv4="203.0.113.9", status=Server.Status.ACTIVE)
    d = SshDeployer(server)
    out = d.configure_web(site.domain.name, access=effective_policy(site))
    assert out["validated"] and calls[0][0] == "sh -s" and "glow.test.caddy" in calls[0][1]
    assert d.restore_web(["glow.test"]) == ["glow.test"]
    with pytest.raises(ValidationError):
        d.access_log_path("x;rm -rf /")
    with pytest.raises(ValidationError):
        d.write_web({"x;rm -rf /": "boom"})


# --- API --------------------------------------------------------------------------------------------------
def test_api_rules_overrides_apply_and_change_log(make_site):
    c = admin_client()
    site = launch(make_site())
    r = c.post("/api/crawler/rules/", {"name": "Evil", "category": "custom", "pattern": "Mozilla",
                                       "action": "forbid"}, format="json")  # fmt: skip
    assert r.status_code == 400 and "browsers" in r.json()["pattern"][0]
    r = c.post("/api/crawler/rules/", {"name": "Evil", "category": "custom", "pattern": "EvilScraper",
                                       "action": "forbid", "enabled": True}, format="json")  # fmt: skip
    assert r.status_code == 201, r.json()
    google = CrawlerRule.objects.get(name="Googlebot")
    assert c.patch(f"/api/crawler/rules/{google.pk}/", {"action": "forbid"}, format="json").status_code == 400
    semrush = CrawlerRule.objects.get(name="SemrushBot")
    r = c.put(f"/api/sites/{site.pk}/crawler_policy/", {"overrides": {str(semrush.pk): "throttle"}}, format="json")
    assert r.status_code == 200 and r.json()["pending"] is True
    assert {e["name"]: e["source"] for e in r.json()["entries"]}["SemrushBot"] == "site"
    r = c.put(f"/api/sites/{site.pk}/crawler_policy/", {"overrides": {str(google.pk): "forbid"}}, format="json")
    assert r.status_code == 400
    assert c.get("/api/crawler/").json()["pending_sample"] == [{"id": site.pk, "domain": "glow.test"}]
    r = c.post("/api/crawler/apply/", {}, format="json")
    assert r.status_code == 201 and r.json()["status"] == "succeeded", r.json()
    assert c.get("/api/crawler/").json()["pending_count"] == 0
    conf = snippet(site).read_text()
    assert "EvilScraper" in conf and "semrushbot" in conf
    r = c.post("/api/crawler/rules/bulk/", {"ids": [semrush.pk, google.pk], "action": "forbid"}, format="json")
    assert r.status_code == 400, "a bulk change cannot block a search engine either"
    actions = [row["action"] for row in c.get("/api/crawler/changes/").json()]
    assert {"crawler_rule_created", "crawler_overrides", "crawler_rollout", "crawler_rollout_finished"} <= set(actions)


def test_api_experiment_lifecycle(make_site):
    c = admin_client()
    sites = [launch(make_site(f"e{i}.test")) for i in range(3)]
    ahrefs = CrawlerRule.objects.get(name="AhrefsBot")
    body = {"name": "A/B", "rules": [ahrefs.pk], "sites": [s.pk for s in sites],
            "variants": [{"key": "A", "action": "log"}, {"key": "B", "action": "throttle"},
                         {"key": "C", "action": "forbid"}]}  # fmt: skip
    r = c.post("/api/crawler/experiments/", body, format="json")
    assert r.status_code == 201, r.json()
    pk = r.json()["id"]
    r = c.post(f"/api/crawler/experiments/{pk}/start/", format="json")
    assert r.status_code == 200 and r.json()["rollout"]["status"] == "succeeded", r.json()
    assert c.patch(f"/api/crawler/experiments/{pk}/", {"name": "x"}, format="json").status_code == 400
    assert c.delete(f"/api/crawler/rules/{ahrefs.pk}/").status_code == 400, "a tested rule stays while running"
    assert c.post(f"/api/crawler/experiments/{pk}/collect/", format="json").json() == {"samples": 3}
    res = c.get(f"/api/crawler/experiments/{pk}/results/").json()
    assert [v["key"] for v in res["variants"]] == ["A", "B", "C"] and len(res["assignments"]) == 3
    r = c.post(f"/api/crawler/experiments/{pk}/stop/", format="json")
    assert r.status_code == 200 and r.json()["rollout"]["status"] == "succeeded"
    for site in sites:
        assert "crawler_" not in snippet(site).read_text(), "the experiment's rules are gone (the log stays: Traffic)"


def test_policies_of_many_sites_take_a_fixed_number_of_queries(make_site, django_assert_max_num_queries):
    from apps.crawlers.policy import policies_for

    server = Server.objects.create(provider=HostingProvider.objects.create(name="h", api_type="fake"), name="n")
    sites = []
    for i in range(40):
        site = make_site(f"many{i}.test")
        site.server, site.current_release = server, "r1"
        site.save()
        sites.append(site)
    ahrefs = rule("AhrefsBot", Action.FORBID)
    SiteCrawlerOverride.objects.create(site=sites[0], rule=ahrefs, action=Action.LOG)
    exp = Experiment.objects.create(name="q", status=Experiment.Status.RUNNING)
    exp.rules.add(ahrefs)
    v = ExperimentVariant.objects.create(experiment=exp, key="B", action=Action.THROTTLE)
    ExperimentAssignment.objects.create(experiment=exp, site=sites[1], variant=v, bucket=1)
    with django_assert_max_num_queries(8):  # 6, the network rules (none: no more asked) and the gates (none, likewise)
        policies = policies_for(sites)
    assert policies[sites[0].pk].classify(AHREFS)[0] == Action.LOG
    assert policies[sites[1].pk].classify(AHREFS)[0] == Action.THROTTLE and policies[sites[1].pk].in_experiment
    assert policies[sites[2].pk].classify(AHREFS)[0] == Action.FORBID
    assert policies[sites[2].pk].access_hash() == effective_policy(sites[2]).access_hash()
    with django_assert_max_num_queries(11):
        assert len(pending_sites()) == 40


def test_a_rule_set_for_a_project_or_a_seeded_half_of_the_sites(make_site):
    from apps.domains.models import Domain
    from apps.projects.models import Project
    from apps.sites.models import Site

    api = admin_client()
    sites = [launch(make_site(f"h{i}.test")) for i in range(8)]
    mj = CrawlerRule.objects.get(name="MJ12bot")
    project = Project.objects.create(name="Casino", owner=get_user_model().objects.get(username="root"))
    Domain.objects.filter(site__in=sites[:3]).update(project=project)
    url = "/api/crawler/overrides/bulk/"

    r = api.post(url, {"project": project.pk, "overrides": {mj.pk: "forbid"}}, format="json").json()
    assert r["sites"] == r["of"] == 3
    assert set(SiteCrawlerOverride.objects.filter(rule=mj).values_list("site_id", flat=True)) == {
        s.pk for s in sites[:3]
    }

    half = api.post(url, {"all": True, "share": 50, "seed": "s1", "dry_run": True}, format="json").json()
    assert half["sites"] == 4 and half["of"] == 8 and half["seed"] == "s1"
    assert SiteCrawlerOverride.objects.count() == 3, "a dry run changes nothing"
    again = api.post(url, {"all": True, "share": 50, "seed": "s1", "dry_run": True}, format="json").json()
    assert again["sample"] == half["sample"], "the same seed picks the same half"
    other = api.post(url, {"all": True, "share": 50, "seed": "s2", "dry_run": True}, format="json").json()
    assert other["sample"] != half["sample"], "another seed, another half"

    r = api.post(url, {"all": True, "share": 50, "seed": "s1", "overrides": {mj.pk: "throttle"}}, format="json").json()
    throttled = set(
        Site.objects.filter(crawler_overrides__rule=mj, crawler_overrides__action="throttle").values_list(
            "domain__name", flat=True
        )
    )
    assert throttled == set(half["sample"]) and len(pending_sites()) >= 4, "they wait for an apply"
    r = api.post(url, {"all": True, "overrides": {mj.pk: None}}, format="json").json()
    assert r["sites"] == 8 and not SiteCrawlerOverride.objects.filter(rule=mj).exists(), "back to the platform default"
    assert api.post(url, {"overrides": {mj.pk: "forbid"}}, format="json").status_code == 400, "no sites picked"
