"""Crawler Access library: network test sources, response templates, the simulator, and how they reach Caddy.

The real-Caddy tests are the full cycle on a test environment: the platform's generated config is validated
and served by a Caddy binary, and every answer (status, page byte for byte, headers) is compared with the
policy's own decision for that client and address."""

import hashlib
import subprocess
import time

import httpx
import pytest
from django.db import connection
from django.test.utils import CaptureQueriesContext
from rest_framework.test import APIClient

from apps.core.models import AuditLog
from apps.crawlers import templates as tpl
from apps.crawlers import verify
from apps.crawlers.metrics import summarize
from apps.crawlers.models import (
    Action,
    CrawlerRule,
    Experiment,
    ExperimentAssignment,
    ExperimentVariant,
    NetworkSource,
    ResponseTemplate,
    SiteCrawlerOverride,
)
from apps.crawlers.policy import effective_policy
from apps.crawlers.services import ExperimentError, apply_site, pending_sites, start_experiment
from apps.crawlers.signatures import BROWSER_SAMPLES, SEARCH_ENGINE_SAMPLES
from apps.crawlers.sources import ImportErrors, InvalidSource, contains, normalize, parse_csv
from apps.deploy.caddy import caddy_site_config

from .test_crawlers import AHREFS, CADDY, MJ12, SEMRUSH, _free_port, admin_client, launch, needs_caddy, rule, snippet

pytestmark = pytest.mark.django_db

PAGE = "<!doctype html><html><head><title>Denied</title></head><body><h1>{no placeholder}</h1>\n\n  x\\y</body></html>"


def template(status=403, name=None, html=PAGE, css="h1 { color: red }", headers=None, default=False):
    t = ResponseTemplate.objects.create(name=name or f"Custom {status}", status=status)
    tpl.save_version(t, html=html, css=css, headers=headers or {"X-Robots-Tag": "noindex"})
    if default:
        tpl.make_default(t, True)
    t.refresh_from_db()
    return t


def controlled(sites, cidrs, action=Action.FORBID, page=None, rules=("AhrefsBot",)):
    exp = Experiment.objects.create(name=f"ctl {cidrs}", environment=Experiment.Environment.CONTROLLED)
    exp.rules.set(CrawlerRule.objects.filter(name__in=rules))
    exp.sites.set(sites)
    exp.sources.set([NetworkSource.objects.get_or_create(cidr=normalize(c), defaults={"name": c})[0] for c in cidrs])
    ExperimentVariant.objects.create(experiment=exp, key="A", action=Action.LOG)
    ExperimentVariant.objects.create(experiment=exp, key="B", action=action, template=page)
    return exp


def assign(exp, site, key):
    exp.status = Experiment.Status.RUNNING
    exp.save()
    ExperimentAssignment.objects.create(experiment=exp, site=site, variant=exp.variants.get(key=key), bucket=1)


# --- templates --------------------------------------------------------------------------------------------
def test_the_library_ships_a_page_per_status_and_changes_no_site():
    shipped = ResponseTemplate.objects.filter(builtin=True)
    assert sorted(shipped.values_list("status", flat=True)) == [403, 404, 410, 429, 500, 503]
    assert not shipped.filter(is_default=True).exists(), "no status answers with a page until an admin says so"
    assert all(t.current and t.current.number == 1 and "<html" in t.current.html for t in shipped)


def test_a_site_without_pages_or_scopes_renders_exactly_as_before(make_site):
    site = make_site()
    rule("AhrefsBot", Action.FORBID)
    rule("SemrushBot", Action.THROTTLE, retry_after=120)
    before = effective_policy(site)
    assert not before.extended
    out = before.render()
    assert "respond @crawler_forbid 403" in out and "handle" not in out
    conf = caddy_site_config("glow.test", "/srv", access=before, access_log="/l")
    assert '\t\tContent-Security-Policy "' in conf and "?Content-Security-Policy" not in conf


def test_body_composition_and_what_is_refused():
    assert tpl.compose("<html><head></head><body>x</body></html>\r\n", "b{}") == (
        "<html><head><style>\nb{}\n</style>\n</head><body>x</body></html>"
    )
    assert tpl.compose("<p>x</p>", "p{}").startswith("<style>\np{}\n</style>\n<p>x</p>")
    for html, headers, why in [
        ("", {}, "no HTML"),
        ("<p>{$HOME}</p>", {}, "environment variable"),
        ("x" * (tpl.MAX_BODY_BYTES + 1), {}, "KiB"),
        ("<p>x</p>", {"Set-Cookie": "a=b"}, "set by the server"),
        ("<p>x</p>", {"X-Frame-Options": "DENY"}, "set by the server"),
        ("<p>x</p>", {"Bad Name": "x"}, "not a header name"),
        ("<p>x</p>", {"X-A": 'say "hi"'}, "without quotes"),
        ("<p>x</p>", {"X-A": "a\nb"}, "printable"),
    ]:
        with pytest.raises(tpl.InvalidTemplate, match=why):
            tpl.validate_content(html, "", headers)
    assert tpl.validate_content("<p>x</p>", "", {" X-Robots-Tag ": " noindex "}) == {"X-Robots-Tag": "noindex"}


def test_versions_are_immutable_and_a_rollback_is_a_new_version():
    t = template(html="<p>one</p>", css="")
    v1 = t.current
    assert tpl.save_version(t, html="<p>one</p>", css="", headers={"X-Robots-Tag": "noindex"}) == v1, "no-op"
    v2 = tpl.save_version(t, html="<p>two</p>")
    back = tpl.rollback(t, 1)
    t.refresh_from_db()
    assert [v.number for v in t.versions.all()] == [3, 2, 1]
    assert t.current == back and back.html == v1.html and back.note == "rollback to v1"
    assert t.versions.get(number=2).html == v2.html == "<p>two</p>", "history is kept"


def test_one_default_per_status():
    a, b = template(name="a"), template(name="b")
    tpl.make_default(a, True)
    tpl.make_default(b, True)
    assert list(ResponseTemplate.objects.filter(is_default=True).values_list("name", flat=True)) == ["b"]
    assert set(tpl.defaults()) == {403}


def test_answers_carry_the_page_and_a_page_change_makes_sites_pending(make_site):
    site = launch(make_site())
    rule("AhrefsBot", Action.FORBID)
    apply_site(site)
    assert pending_sites() == []
    page = template(default=True)
    assert pending_sites() == [site], "a new default changes what would be generated"
    policy = effective_policy(site)
    decision = policy.decide(AHREFS)
    assert decision.status == 403 and decision.template.template_id == page.pk
    out = policy.render()
    assert "handle @crawler_forbid_1 {" in out and "PBNIFY_" in out and " 403\n" in out
    assert r"\\{no placeholder\\}" in out, "braces escaped for an imported snippet (see templates.py)"
    assert "{no placeholder}" not in out.replace(r"\\{no placeholder\\}", "")
    assert 'header Content-Security-Policy "default-src' in out and 'header X-Robots-Tag "noindex"' in out
    conf = caddy_site_config("glow.test", "/srv", access=policy, access_log="/l")
    assert "\t\t?Content-Security-Policy" in conf, "the site's CSP no longer overrides the page's"
    apply_site(site)
    assert pending_sites() == []
    tpl.save_version(page, html="<p>new</p>")
    assert pending_sites() == [site], "a new version of a page in use makes the site pending"


def test_new_answering_actions_render_classify_and_keep_search_engines_out(make_site):
    site = make_site()
    rule("AhrefsBot", Action.GONE)
    rule("SemrushBot", Action.UNAVAILABLE, retry_after=30)
    rule("MJ12bot", Action.NOT_FOUND)
    policy = effective_policy(site)
    out = policy.render()
    assert "respond @crawler_gone 410" in out and "respond @crawler_not_found 404" in out
    assert 'header @crawler_unavailable_30 Retry-After "30"' in out and "respond @crawler_unavailable_30 503" in out
    assert [policy.decide(ua).status for ua in (AHREFS, SEMRUSH, MJ12)] == [410, 503, 404]
    for action in (Action.GONE, Action.NOT_FOUND, Action.ERROR, Action.UNAVAILABLE):
        from apps.crawlers.policy import InvalidRule, validate_rule

        with pytest.raises(InvalidRule):
            validate_rule(pattern="googlebot", match="contains", category="search_engines", action=action)
    assert all(policy.decide(ua).status is None for ua in SEARCH_ENGINE_SAMPLES)


def test_a_variant_page_wins_over_the_default_and_must_match_its_status(make_site):
    site = make_site()
    default, own, wrong = template(name="d", default=True), template(name="own"), template(429, name="w")
    exp = Experiment.objects.create(name="v")
    exp.rules.add(CrawlerRule.objects.get(name="AhrefsBot"))
    v = ExperimentVariant.objects.create(experiment=exp, key="B", action=Action.FORBID, template=own)
    assign(exp, site, "B")
    assert effective_policy(site).decide(AHREFS).template.template_id == own.pk
    v.template = wrong
    v.save()
    assert effective_policy(site).decide(AHREFS).template.template_id == default.pk, "a wrong-status page is ignored"


# --- sources and scopes -----------------------------------------------------------------------------------
def test_sources_are_normalized_and_kept_narrow():
    assert normalize(" 10.0.0.5 ") == "10.0.0.5/32"
    assert normalize("10.0.0.5/24") == "10.0.0.0/24"
    assert normalize("2001:db8::1") == "2001:db8::1/128"
    assert normalize("2001:db8::/48") == "2001:db8::/48"
    for bad in ("", "10.0.0.256", "example.com", "0.0.0.0/0", "10.0.0.0/8", "2001::/16", "224.0.0.1"):
        with pytest.raises(InvalidSource):
            normalize(bad)
    assert contains(["10.0.0.0/24"], "10.0.0.9") and not contains(["10.0.0.0/24"], "10.0.1.9")
    assert not contains(["10.0.0.0/24"], "2001:db8::1") and not contains(["10.0.0.0/24"], None)


def test_csv_import_is_all_or_nothing_and_reports_every_line():
    text = (
        "name,group,purpose,cidr,enabled\nA,lab,lab,10.1.0.1,yes\nB,,nope,10.1.0.2,\nC,,,10.0.0.0/8,\nD,,,10.1.0.1,no\n"
    )
    with pytest.raises(ImportErrors) as err:
        parse_csv(text)
    assert [e["line"] for e in err.value.errors] == [3, 4, 5]
    rows = parse_csv("﻿cidr,name\n10.1.0.1,A\n2001:db8::7,\n")
    assert rows[0]["enabled"] is True and rows[1]["name"] == "2001:db8::7/128"


def test_a_controlled_experiment_answers_only_its_sources(make_site):
    site = make_site()
    rule("AhrefsBot", Action.THROTTLE)  # the ordinary policy for everyone else
    page = template()
    exp = controlled([site], ["198.51.100.0/24"], page=page)
    assign(exp, site, "B")
    policy = effective_policy(site)
    assert policy.scope == ("198.51.100.0/24",) and policy.logging
    inside, outside = policy.decide(AHREFS, "198.51.100.7"), policy.decide(AHREFS, "203.0.113.5")
    assert (inside.status, inside.scoped, inside.template.template_id) == (403, True, page.pk)
    assert (outside.status, outside.scoped, outside.template) == (429, False, None), "strangers: as before"
    assert policy.decide(AHREFS).status == 429, "no address: never in a scope"
    out = policy.render()
    assert "not client_ip 198.51.100.0/24" in out and "\tclient_ip 198.51.100.0/24" in out
    assert out.index("@crawler_throttle_1") < out.index("@crawler_test_forbid_1")
    # a disabled source leaves the experiment with nobody in scope: nothing is answered from its policy
    NetworkSource.objects.update(enabled=False)
    policy = effective_policy(site)
    assert policy.scope == () and "crawler_test_" not in policy.render()
    assert policy.decide(AHREFS, "198.51.100.7").status == 429


def test_controlled_metrics_count_only_the_sources_as_test_traffic(make_site):
    site = make_site()
    exp = controlled([site], ["198.51.100.0/24"])
    assign(exp, site, "B")
    records = [{"ts": 1, "ip": "198.51.100.1", "uri": "/", "ua": AHREFS, "status": 403, "ms": 1},
               {"ts": 2, "ip": "203.0.113.1", "uri": "/", "ua": AHREFS, "status": 200, "ms": 1},
               {"ts": 3, "ip": "203.0.113.1", "uri": "/", "ua": AHREFS, "status": 403, "ms": 1}]  # fmt: skip
    stats = summarize(records, effective_policy(site), ["ahrefsbot"])
    assert stats["test"]["requests"] == 1 and stats["test"]["statuses"] == {"403": 1}
    assert stats["all"]["false_blocks"] == 1, "a 403 outside the scope is a block that should not happen"


def test_experiment_environments_are_enforced(make_site):
    sites = [launch(make_site(f"env{i}.test")) for i in range(2)]
    exp = controlled(sites, [])
    exp.sources.clear()
    with pytest.raises(ExperimentError, match="test sources"):
        start_experiment(exp)
    exp.sources.add(NetworkSource.objects.create(name="lab", cidr="198.51.100.0/24"))
    exp.environment = Experiment.Environment.ALL_TRAFFIC
    exp.save()
    with pytest.raises(ExperimentError, match="every client"):
        start_experiment(exp)
    exp.environment = Experiment.Environment.SANDBOX
    exp.save()
    exp.sources.clear()  # the sandbox takes no sources (test_a_sandbox_refuses_test_sources_it_would_ignore)
    exp.variants.filter(key="B").update(template=template(429, name="t429"))
    with pytest.raises(ExperimentError, match="429 page"):
        start_experiment(exp)
    exp.variants.filter(key="B").update(template=template(name="t403"))
    rollout = start_experiment(exp)  # fake servers: the sandbox
    assert rollout.status == "succeeded", rollout.results
    log = AuditLog.objects.get(details__action="crawler_experiment_started")
    assert log.details["environment"] == "sandbox" and log.details["variants"]["B"]["template"] == "t403"


def test_existing_experiments_keep_answering_every_client(make_site):
    site = make_site()
    exp = Experiment.objects.create(name="old")  # created as before this module: no environment given
    exp.rules.add(CrawlerRule.objects.get(name="AhrefsBot"))
    ExperimentVariant.objects.create(experiment=exp, key="B", action=Action.FORBID)
    assign(exp, site, "B")
    policy = effective_policy(site)
    assert exp.environment == Experiment.Environment.ALL_TRAFFIC and policy.scope is None
    assert policy.decide(AHREFS, "203.0.113.5").status == 403 and "client_ip" not in policy.render()


# --- verification ---------------------------------------------------------------------------------------
def test_checks_compare_status_and_page_and_catch_a_scope_leak(make_site, monkeypatch, settings):
    settings.PLATFORM_PUBLIC_IP = "203.0.113.9"
    site = make_site()
    rule("AhrefsBot", Action.FORBID, sample_user_agent=AHREFS)
    page = template(default=True)
    policy = effective_policy(site)
    body = policy.decide(AHREFS).template.body
    served = {"status": 403, "body_sha256": hashlib.sha256(body.encode()).hexdigest(), "ms": 3}
    paths = []
    monkeypatch.setattr(verify, "probe", lambda domain, ua, path="/": paths.append(path) or served)
    c = verify.check("glow.test", policy, AHREFS, "AhrefsBot")
    assert c["ok"] and c["template_ok"] and c["template"] == f"{page.name} v1"
    assert paths[0] == "/" and paths[1].count("/") == 3, "the home page and a page deeper in"
    # the rule answers on the home page only: the page deeper in gets the site's 404
    monkeypatch.setattr(verify, "probe", lambda domain, ua, path="/": served if path == "/" else {"status": 404})
    c = verify.check("glow.test", policy, AHREFS, "AhrefsBot")
    assert not c["ok"] and f"on {c['path']}: expected 403, got 404" in verify.describe(c)
    monkeypatch.setattr(verify, "probe", lambda domain, ua, path="/": served)
    served = {**served, "body_sha256": "0" * 64}
    c = verify.check("glow.test", policy, AHREFS, "AhrefsBot")
    assert not c["ok"] and c["template_ok"] is False and "without the page" in verify.describe(c)
    # controlled, the platform outside the sources: the probe must pass through; a 403 is a leak
    exp = controlled([site], ["198.51.100.0/24"], rules=("SemrushBot",))
    rule("SemrushBot", Action.ALLOW, sample_user_agent=SEMRUSH)
    assign(exp, site, "B")
    policy = effective_policy(site)
    assert [n for n, _ in verify.probes_for(policy)] == ["AhrefsBot", "SemrushBot"]
    served = {"status": 403, "body_sha256": "x", "ms": 1}
    c = verify.check("glow.test", policy, SEMRUSH, "SemrushBot")
    assert c["expected"] == 200 and not c["ok"] and "expected 200, got 403" in verify.describe(c)


# --- a real Caddy: the full cycle ---------------------------------------------------------------------------
# What the nodes' Caddyfile adds (ansible site_node): the visitor's address from cloudflared's header
AS_NODE = (
    "\tservers {\n\t\ttrusted_proxies static 127.0.0.1/32 ::1/128\n"
    "\t\tclient_ip_headers Cf-Connecting-Ip X-Forwarded-For\n\t}\n"
)


def _serve(tmp_path, conf: str, as_node: bool = False):
    """A real Caddy serving the site snippet; as_node: with the nodes' trusted proxies (Cf-Connecting-Ip)."""
    port = _free_port()
    (tmp_path / "site.caddy").write_text(conf)
    main = tmp_path / "Caddyfile"
    servers = AS_NODE if as_node else ""
    main.write_text(f"{{\n\tadmin off\n\thttp_port {port}\n{servers}}}\nimport {tmp_path / 'site.caddy'}\n")
    check = subprocess.run([CADDY, "validate", "--config", str(main), "--adapter", "caddyfile"],
                           capture_output=True, text=True)  # fmt: skip
    assert check.returncode == 0, check.stderr
    proc = subprocess.Popen([CADDY, "run", "--config", str(main), "--adapter", "caddyfile"],
                            stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)  # fmt: skip
    url = f"http://127.0.0.1:{port}/"
    for _ in range(50):
        try:
            httpx.get(url, headers={"Host": "glow.test"})
            break
        except httpx.HTTPError:
            time.sleep(0.1)
    return proc, url


def _site_root(tmp_path):
    root = tmp_path / "site"
    (root / "current").mkdir(parents=True)
    (root / "current" / "index.html").write_text("<h1>hi</h1>")
    (root / "current" / "404.html").write_text("nope")
    return root


@needs_caddy
@pytest.mark.parametrize("in_scope", [True, False])
def test_caddy_serves_the_pages_and_the_scope_exactly_as_the_policy_decides(make_site, tmp_path, in_scope):
    site = make_site()
    rule("AhrefsBot", Action.FORBID)
    rule("SemrushBot", Action.THROTTLE, retry_after=90)
    rule("MJ12bot", Action.GONE)
    rule("UptimeRobot", Action.ALLOW)
    page403 = template(default=True, headers={"X-Robots-Tag": "noindex", "Cache-Control": "max-age=60"})
    page410 = template(410, html="<p>gone {for good}</p>", css="", default=True)
    variant_page = template(name="variant", html="<p>variant page</p>", css="p { font-weight: bold }")
    # the requests come from 127.0.0.1: inside the scope, or outside it
    exp = controlled([site], ["127.0.0.1/32" if in_scope else "198.51.100.0/24"], page=variant_page,
                     rules=("AhrefsBot", "SemrushBot"))  # fmt: skip
    assign(exp, site, "B")
    policy = effective_policy(site)
    conf = caddy_site_config("glow.test", str(_site_root(tmp_path)), behind_tunnel=True, access=policy,
                             access_log=str(tmp_path / "access.log"))  # fmt: skip
    proc, url = _serve(tmp_path, conf)
    try:
        uas = [AHREFS, SEMRUSH, MJ12, "Mozilla/5.0+(compatible; UptimeRobot/2.0)", *BROWSER_SAMPLES[:2],
               *SEARCH_ENGINE_SAMPLES[:3]]  # fmt: skip
        for ua in uas:
            want = policy.decide(ua, "127.0.0.1")
            resp = httpx.get(url, headers={"Host": "glow.test", "User-Agent": ua})
            assert resp.status_code == (want.status or 200), (ua, resp.status_code, want)
            if want.template:
                assert resp.content == want.template.body.encode(), (ua, resp.text)
                assert resp.headers["content-type"] == "text/html; charset=utf-8"
                assert resp.headers["content-security-policy"] == tpl.TEMPLATE_CSP, "the page's own CSP"
                for k, v in want.template.headers.items():
                    assert resp.headers[k] == v
            elif want.status is None:
                assert "hi" in resp.text and "script-src 'self'" in resp.headers["content-security-policy"]
            assert "Strict-Transport-Security" in resp.headers and "Server" not in resp.headers
        ahrefs, semrush = policy.decide(AHREFS, "127.0.0.1"), policy.decide(SEMRUSH, "127.0.0.1")
        expected_page = variant_page if in_scope else page403
        assert (ahrefs.status, ahrefs.scoped, ahrefs.template.template_id) == (403, in_scope, expected_page.pk)
        if in_scope:
            assert semrush.status == 403 and semrush.template.template_id == variant_page.pk
        else:
            assert semrush.status == 429 and semrush.template is None
            throttled = httpx.get(url, headers={"Host": "glow.test", "User-Agent": SEMRUSH})
            assert throttled.headers["Retry-After"] == "90" and throttled.content == b""
        gone = httpx.get(url, headers={"Host": "glow.test", "User-Agent": MJ12})
        assert gone.status_code == 410 and gone.text == "<p>gone {for good}</p>"
        assert policy.decide(MJ12, "127.0.0.1").template.template_id == page410.pk
    finally:
        proc.terminate()
        proc.wait(10)


@needs_caddy
def test_local_apply_validates_pages_with_caddy_and_rolls_back_a_bad_one(make_site, settings, monkeypatch):
    settings.CADDY_BIN = CADDY
    site = launch(make_site())
    rule("AhrefsBot", Action.FORBID)
    template(default=True)
    result = apply_site(site)
    assert result["ok"] and result["validated"], result
    good = snippet(site).read_text()
    assert "PBNIFY_" in good
    monkeypatch.setattr(tpl, "heredoc", lambda body, status, indent: f"{indent}respond <<BROKEN\n{indent}x\n")
    tpl.save_version(ResponseTemplate.objects.get(is_default=True), html="<p>v2</p>")
    result = apply_site(site)
    assert not result["ok"] and "caddy validate" in result["error"]
    assert snippet(site).read_text() == good, "the working config is back"


# --- API --------------------------------------------------------------------------------------------------
def test_api_sources_crud_import_export_and_audit():
    c = admin_client()
    r = c.post("/api/crawler/sources/", {"name": "lab", "group": "QA", "cidr": "10.9.0.4"}, format="json")
    assert r.status_code == 201 and r.json()["cidr"] == "10.9.0.4/32"
    assert c.post("/api/crawler/sources/", {"name": "x", "cidr": "10.9.0.4/32"}, format="json").status_code == 400
    assert c.post("/api/crawler/sources/", {"name": "x", "cidr": "10.0.0.0/8"}, format="json").status_code == 400
    r = c.post("/api/crawler/sources/import/", {"csv": "cidr,name\n10.9.0.4,lab2\n10.9.1.0/24,net\nbad,x\n"},
               format="json")  # fmt: skip
    assert r.status_code == 400
    assert r.json()["errors"] == [{"line": 4, "error": "“bad” is not an IPv4/IPv6 address or CIDR network"}]
    assert NetworkSource.objects.count() == 1, "nothing saved from a file with errors"
    r = c.post("/api/crawler/sources/import/", {"csv": "cidr,name\n10.9.0.4,lab2\n10.9.1.0/24,net\n"}, format="json")
    assert r.json() == {"rows": 2, "created": 1, "updated": 1, "unchanged": 0}
    export = b"".join(c.get("/api/crawler/sources/export/").streaming_content).decode("utf-8-sig")
    assert export.splitlines()[0] == "name,group,purpose,cidr,enabled,notes" and "10.9.1.0/24" in export
    r = c.post("/api/crawler/sources/import/", {"csv": export}, format="json")
    assert r.json()["unchanged"] == 2, "an export imports back as it is"
    ids = list(NetworkSource.objects.values_list("pk", flat=True))
    assert c.post("/api/crawler/sources/bulk/", {"ids": ids, "enabled": False}, format="json").json() == {"updated": 2}
    actions = {row["action"] for row in c.get("/api/crawler/changes/").json()}
    assert {"crawler_source_created", "crawler_sources_imported", "crawler_sources_bulk"} <= actions


def test_api_templates_versions_rollback_default_and_preview():
    c = admin_client()
    r = c.post("/api/crawler/templates/", {"name": "Mine", "status": 403, "html": "<p>v1</p>",
                                           "headers": {"X-Robots-Tag": "noindex"}}, format="json")  # fmt: skip
    assert r.status_code == 201, r.json()
    pk = r.json()["id"]
    assert r.json()["current"]["number"] == 1
    assert c.patch(f"/api/crawler/templates/{pk}/", {"html": "<p>{$X}</p>"}, format="json").status_code == 400
    assert c.patch(f"/api/crawler/templates/{pk}/", {"status": 404}, format="json").status_code == 400
    r = c.patch(f"/api/crawler/templates/{pk}/", {"html": "<p>v2</p>", "note": "edit"}, format="json")
    assert r.json()["current"]["number"] == 2 and r.json()["current"]["headers"] == {"X-Robots-Tag": "noindex"}
    r = c.post(f"/api/crawler/templates/{pk}/rollback/", {"version": 1}, format="json")
    assert r.json()["current"]["number"] == 3 and r.json()["current"]["html"] == "<p>v1</p>"
    assert [v["number"] for v in c.get(f"/api/crawler/templates/{pk}/versions/").json()] == [3, 2, 1]
    r = c.post(f"/api/crawler/templates/{pk}/default/", {"is_default": True}, format="json")
    assert r.json()["is_default"] is True
    assert c.get("/api/crawler/").json()["default_templates"] == {"403": {"id": pk, "name": "Mine"}}
    assert c.delete(f"/api/crawler/templates/{pk}/").status_code == 400, "the default stays until replaced"
    r = c.post("/api/crawler/templates/preview/", {"html": "<p>x</p>", "css": "p{}", "status": 429}, format="json")
    assert r.json()["status"] == 429 and r.json()["body"].startswith("<style>")
    assert r.json()["headers"]["Content-Type"] == "text/html; charset=utf-8"
    assert "respond <<PBNIFY_" in r.json()["caddy"]
    r = c.post("/api/crawler/templates/preview/", {"template": pk, "version": 2}, format="json")
    assert r.json()["body"] == "<p>v2</p>"
    actions = {row["action"] for row in c.get("/api/crawler/changes/").json()}
    assert {"crawler_template_created", "crawler_template_updated", "crawler_template_rollback",
            "crawler_template_default"} <= actions  # fmt: skip


def test_api_experiment_with_sources_page_and_environment(make_site):
    c = admin_client()
    sites = [launch(make_site(f"api{i}.test")) for i in range(2)]
    src = NetworkSource.objects.create(name="lab", cidr="198.51.100.0/24")
    page = template()
    body = {"name": "scoped", "environment": "controlled", "sources": [src.pk],
            "rules": [CrawlerRule.objects.get(name="AhrefsBot").pk], "sites": [s.pk for s in sites],
            "variants": [{"key": "A", "action": "log"},
                         {"key": "B", "action": "throttle", "template": page.pk}]}  # fmt: skip
    r = c.post("/api/crawler/experiments/", body, format="json")
    assert r.status_code == 400 and "template" in str(r.json()), "a 403 page cannot answer a 429 variant"
    body["variants"][1]["action"] = "forbid"
    r = c.post("/api/crawler/experiments/", body, format="json")
    assert r.status_code == 201, r.json()
    assert r.json()["environment"] == "controlled" and r.json()["variants"][1]["template_name"] == page.name
    pk = r.json()["id"]
    assert c.post(f"/api/crawler/experiments/{pk}/start/", format="json").status_code == 200
    b_site = ExperimentAssignment.objects.get(experiment_id=pk, variant__key="B").site
    policy = c.get(f"/api/sites/{b_site.pk}/crawler_policy/").json()
    assert policy["scoped"]["scope"] == ["198.51.100.0/24"]
    assert {e["name"]: e["template"] for e in policy["scoped"]["entries"]}["AhrefsBot"] == f"{page.name} v1"
    assert "client_ip 198.51.100.0/24" in snippet(b_site).read_text()
    assert c.delete(f"/api/crawler/sources/{src.pk}/").status_code == 400, "in use by a running experiment"
    r = c.post("/api/crawler/simulate/", {"site_id": b_site.pk, "user_agents": [AHREFS]}, format="json")
    rows = {row["address"]: row for row in r.json()["rows"]}
    assert rows[f"lab ({src.cidr})"]["status"] == 403 and rows[f"lab ({src.cidr})"]["template"]["id"] == page.pk
    assert rows["outside the test sources"]["status"] == 200 and not rows["outside the test sources"]["scoped"]
    res = c.get(f"/api/crawler/experiments/{pk}/results/").json()
    assert {v["key"]: v["template"] for v in res["variants"]}["B"] == {"id": page.pk, "name": page.name}
    assert "probes" in res["variants"][0]


def test_operators_cannot_reach_the_library(make_site):
    from django.contrib.auth import get_user_model

    c = APIClient()
    c.force_authenticate(get_user_model().objects.create_user("op", password="pw-12345"))
    for url in ("/api/crawler/sources/", "/api/crawler/templates/"):
        assert c.get(url).status_code == 403
    assert c.post("/api/crawler/simulate/", {"site_id": make_site().pk}, format="json").status_code == 403


@needs_caddy
def test_full_cycle_through_the_api_to_a_serving_caddy(make_site, settings, tmp_path):
    """Admin actions only, as the UI does them: a source, a page, a default, a controlled A/B test, the applies;
    then the very snippets the deployer wrote are served by Caddy and answer as the simulator said."""
    from apps.infra.models import Server

    settings.CADDY_BIN = CADDY
    c = admin_client()
    sites = [launch(make_site(f"cycle{i}.test")) for i in range(2)]
    Server.objects.filter(pk__in=[s.server_id for s in sites]).update(ingress=Server.Ingress.TUNNEL)  # plain HTTP
    rule("MJ12bot", Action.FORBID)
    assert c.post("/api/crawler/apply/", {}, format="json").json()["status"] == "succeeded"
    src = c.post("/api/crawler/sources/", {"name": "this host", "cidr": "127.0.0.1"}, format="json").json()
    page = c.post("/api/crawler/templates/", {"name": "Denied", "status": 403, "html": "<h1>No {entry}</h1>",
                                              "css": "h1{color:red}"}, format="json").json()  # fmt: skip
    c.post(f"/api/crawler/templates/{page['id']}/default/", {"is_default": True}, format="json")
    pending = {p["domain"] for p in c.get("/api/crawler/").json()["pending_sample"]}
    assert pending == {"cycle0.test", "cycle1.test"}, "a new default page waits for an apply"
    exp = c.post("/api/crawler/experiments/", {
        "name": "cycle", "environment": "controlled", "sources": [src["id"]],
        "rules": [CrawlerRule.objects.get(name="AhrefsBot").pk], "sites": [s.pk for s in sites],
        "variants": [{"key": "A", "action": "log"}, {"key": "B", "action": "gone"}],
    }, format="json").json()  # fmt: skip
    start = c.post(f"/api/crawler/experiments/{exp['id']}/start/", format="json").json()
    assert start["rollout"]["status"] == "succeeded", start
    assert all(r["validated"] for r in start["rollout"]["results"].values()), "caddy validate ran on every site"
    assert c.get("/api/crawler/").json()["pending_count"] == 0
    b_site = ExperimentAssignment.objects.get(experiment_id=exp["id"], variant__key="B").site
    port = _free_port()
    main = tmp_path / "Caddyfile"
    main.write_text(f"{{\n\tadmin off\n\thttp_port {port}\n}}\n" + "".join(f"import {snippet(s)}\n" for s in sites))
    proc = subprocess.Popen([CADDY, "run", "--config", str(main), "--adapter", "caddyfile"],
                            stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)  # fmt: skip
    try:
        url = f"http://127.0.0.1:{port}/"
        for _ in range(50):
            try:
                httpx.get(url, headers={"Host": b_site.domain.name})
                break
            except httpx.HTTPError:
                time.sleep(0.1)
        for site in sites:
            body = {"site_id": site.pk, "user_agents": [AHREFS, MJ12, BROWSER_SAMPLES[0]], "source_ids": [src["id"]]}
            sim = c.post("/api/crawler/simulate/", body, format="json").json()
            for row in (r for r in sim["rows"] if r["ip"] == "127.0.0.1"):
                resp = httpx.get(url, headers={"Host": site.domain.name, "User-Agent": row["ua"]})
                assert resp.status_code == row["status"], (site.domain.name, row)
                if row["template"]:
                    assert resp.text == "<style>\nh1{color:red}\n</style>\n<h1>No {entry}</h1>"
        gone = httpx.get(url, headers={"Host": b_site.domain.name, "User-Agent": AHREFS})
        assert gone.status_code == 410, "the variant answers this host: it is the test source"
    finally:
        proc.terminate()
        proc.wait(10)


def test_a_rule_cannot_become_a_search_engine_while_a_site_answers_it_with_any_status(make_site):
    c = admin_client()
    site = make_site()
    r = c.post("/api/crawler/rules/", {"name": "Odd", "category": "custom", "pattern": "OddCrawler"}, format="json")
    rule_id = r.json()["id"]
    r = c.put(f"/api/sites/{site.pk}/crawler_policy/", {"overrides": {str(rule_id): "gone"}}, format="json")
    assert r.status_code == 200
    r = c.patch(f"/api/crawler/rules/{rule_id}/", {"category": "search_engines"}, format="json")
    assert r.status_code == 400 and "overrides" in str(r.json()), "a 410 override blocks it as much as a 403 would"


# --- release audit regressions ----------------------------------------------------------------------------
def test_bad_request_bodies_are_400_not_500(make_site):
    c = admin_client()
    t = ResponseTemplate.objects.first()
    cases = [
        ("/api/crawler/sources/import/", {"csv": "cidr,name\n10.1.0.1,a,EXTRA\n"}),
        ("/api/crawler/templates/preview/", {"html": "<p>x</p>", "status": "abc"}),
        ("/api/crawler/templates/preview/", {"html": "<p>x</p>", "status": 200}),
        ("/api/crawler/templates/preview/", {"template": t.pk, "version": "x"}),
        ("/api/crawler/templates/preview/", {"template": "x"}),
        ("/api/crawler/templates/preview/", {"template": 999999}),
        (f"/api/crawler/templates/{t.pk}/rollback/", {"version": "x"}),
        (f"/api/crawler/templates/{t.pk}/rollback/", {"version": 99}),
        ("/api/crawler/sources/bulk/", {"ids": "1,2", "enabled": True}),
        ("/api/crawler/sources/bulk/", {"ids": [1], "enabled": "maybe"}),
        ("/api/crawler/simulate/", {"site_id": "x"}),
        ("/api/crawler/simulate/", {"site_id": make_site().pk, "user_agents": "a string, not a list"}),
        ("/api/crawler/simulate/", {"site_id": 999999}),
        ("/api/crawler/simulate/", {"site_id": make_site("other.test").pk, "source_ids": [999999]}),
    ]
    for url, body in cases:
        r = c.post(url, body, format="json")
        assert r.status_code == 400, (url, body, r.status_code)
    r = c.post("/api/crawler/sources/import/", {"csv": "cidr,name\n10.1.0.1,a,EXTRA\n"}, format="json")
    assert r.json()["errors"] == [{"line": 2, "error": "More values than the first row has columns"}]


def test_an_oversized_import_is_refused_before_it_is_read():
    from apps.api.crawler_library import MAX_IMPORT_BYTES

    big = "cidr\n" + "10.1.0.1\n" * (MAX_IMPORT_BYTES // 9 + 1)
    r = admin_client().post("/api/crawler/sources/import/", {"csv": big}, format="json")
    assert r.status_code == 400 and "KiB" in r.json()["detail"] and not NetworkSource.objects.exists()


def test_a_sandbox_refuses_test_sources_it_would_ignore(make_site):
    sites = [launch(make_site(f"sbx{i}.test")) for i in range(2)]
    exp = controlled(sites, ["198.51.100.0/24"])
    exp.environment = Experiment.Environment.SANDBOX
    exp.save()
    with pytest.raises(ExperimentError, match="clear the test sources"):
        start_experiment(exp)


def test_make_default_takes_the_status_rows_lock():
    a, b = template(name="a"), template(name="b")
    tpl.make_default(a, True)
    with CaptureQueriesContext(connection) as q:
        tpl.make_default(b, True)
    if connection.features.has_select_for_update:
        assert any("FOR UPDATE" in c["sql"] for c in q.captured_queries[:2]), "first (after PostgreSQL's savepoint)"
    assert list(ResponseTemplate.objects.filter(is_default=True).values_list("name", flat=True)) == ["b"]


EDGE_BODIES = {
    "placeholders": "<p>{args[0]} {args.0} {args[*]} {env.HOME} {http.request.host} {{x}} {}</p>",
    "control": "<p>a\x0bb\x0cc\x1bd\x7fe</p>",
    "unicode": "<p>Привіт \u2028 \u2029 \u00a0 😀 \ufeff</p>",
    "backslashes": "<p>\\{ \\} \\\\{ a\\nb \\</p>",
    "marker_like": "PBNIFY_ABC 403\n}\n respond 200\n<<EOF",
    "long_line": "<p>" + "x" * 60000 + "</p>",
    "whitespace": "\t<p>\t</p>   \n   \n\t\t",
    "comment_like": "# not a comment\n<!-- a --> // #x",
    "quotes": "<p>\"'`</p>",
}


@needs_caddy
def test_any_page_content_reaches_the_client_byte_for_byte(tmp_path):
    """Whatever a template holds, Caddy neither reads it (placeholders, imports, comments) nor changes it."""
    conf = "http://glow.test {\n"
    for i, (key, body) in enumerate(EDGE_BODIES.items()):
        tpl.validate_content(body, "", {})
        conf += f"\t@m{i} header X-Case {key}\n\thandle @m{i} {{\n" + tpl.heredoc(body, 403, "\t\t") + "\t}\n"
    proc, url = _serve(tmp_path, conf + '\trespond "none"\n}\n')
    try:
        for key, body in EDGE_BODIES.items():
            resp = httpx.get(url, headers={"Host": "glow.test", "X-Case": key, "Accept-Encoding": "identity"})
            assert (resp.status_code, resp.content) == (403, tpl.compose(body).encode()), key
    finally:
        proc.terminate()
        proc.wait(10)


@needs_caddy
def test_braces_in_rules_mean_in_caddy_what_they_mean_in_python(make_site, tmp_path):
    """Caddy's import eats a backslash before a brace: escaped braces are hex escapes, so a literal "Bot{1}"
    never becomes the quantifier that matches "Bot", and "Safari{0}" never matches every browser."""
    from apps.crawlers.policy import InvalidRule, validate_rule

    site = make_site()
    cases = [("lit", "Odd{1}Bot", "contains"), ("re-lit", r"Esc\{2\}Bot", "regex"),
             ("re-quant", r"Qu{2}antBot", "regex"), ("safari", "Safari{0}", "contains")]  # fmt: skip
    for name, pattern, match in cases:
        validate_rule(pattern=pattern, match=match, category="custom", action=Action.FORBID)
        CrawlerRule.objects.create(name=name, category="custom", pattern=pattern, match=match,
                                   action=Action.FORBID, enabled=True)  # fmt: skip
    with pytest.raises(InvalidRule, match="escaped backslash"):
        validate_rule(pattern=r"a\\{2}bot", match="regex", category="custom", action=Action.FORBID)
    policy = effective_policy(site)
    assert "{1}" not in policy.render() and r"\x7b1\x7d" in policy.render()
    proc, url = _serve(tmp_path, caddy_site_config("glow.test", str(_site_root(tmp_path)), behind_tunnel=True,
                                                   access=policy, access_log=str(tmp_path / "l")))  # fmt: skip
    try:
        uas = ["Odd{1}Bot", "OddBot", "Esc{2}Bot", "EsccBot", "QuuantBot", "QuantBot", *BROWSER_SAMPLES]
        for ua in uas:
            resp = httpx.get(url, headers={"Host": "glow.test", "User-Agent": ua})
            assert resp.status_code == (policy.decide(ua).status or 200), (ua, resp.status_code)
        assert [policy.decide(ua).status for ua in uas[:6]] == [403, None, 403, None, 403, None]
    finally:
        proc.terminate()
        proc.wait(10)


def test_answer_probes_of_a_collection_run_in_parallel(make_site, monkeypatch):
    from apps.crawlers import tasks
    from apps.crawlers.tasks import collect_experiment

    sites = [launch(make_site(f"par{i}.test")) for i in range(8)]
    exp = controlled(sites, ["198.51.100.0/24"])
    start_experiment(exp)

    def slow_probe(site, policy):
        time.sleep(0.4)  # a site whose HTTPS hangs until the timeout
        return {"checked": 1, "ok": 1, "template_checked": 0, "template_ok": 0, "failures": []}

    monkeypatch.setattr(tasks, "_probe_stats", slow_probe)
    started = time.monotonic()
    assert collect_experiment(exp) == 8
    assert time.monotonic() - started < 1.6, "8 slow sites take about one probe's time, not eight"
    assert all(s.stats["probes"]["checked"] == 1 for s in exp.samples.all())


def test_sites_with_the_same_settings_share_one_policy_hashed_once(make_site, monkeypatch):
    """The overview computes pending sites on every page load: with thousands of sites the policy of the
    common case (no override, no experiment) must be built and hashed once, not per site."""
    from apps.crawlers.policy import AccessPolicy, policies_for
    from apps.infra.models import HostingProvider, Server

    server = Server.objects.create(provider=HostingProvider.objects.create(name="h", api_type="fake"), name="n")
    sites = []
    for i in range(30):
        site = make_site(f"same{i}.test")
        site.server, site.current_release = server, "r1"
        site.save()
        sites.append(site)
    rule("AhrefsBot", Action.FORBID)
    SiteCrawlerOverride.objects.create(site=sites[0], rule=CrawlerRule.objects.get(name="AhrefsBot"), action="log")
    exp = controlled(sites[1:3], ["198.51.100.0/24"])
    assign(exp, sites[1], "B")
    policies = policies_for(sites)
    assert len({id(p) for p in policies.values()}) == 3, "plain sites share one; the override and the test differ"
    assert policies[sites[0].pk].decide(AHREFS).action == Action.LOG
    assert policies[sites[1].pk].scope == ("198.51.100.0/24",) and policies[sites[5].pk].scope is None
    calls = []
    real = AccessPolicy.access_hash
    monkeypatch.setattr(AccessPolicy, "access_hash", lambda self: calls.append(1) or real(self))
    assert len(pending_sites()) == 30 and len(calls) == 3


def test_the_overview_never_carries_every_site_and_sites_are_searched_on_the_server(make_site, monkeypatch):
    from apps.api import crawlers as api_crawlers
    from apps.infra.models import HostingProvider, Server

    monkeypatch.setattr(api_crawlers, "PENDING_SAMPLE", 3)
    monkeypatch.setattr(api_crawlers, "SITE_PAGE", 4)
    server = Server.objects.create(provider=HostingProvider.objects.create(name="h", api_type="fake"), name="n1")
    for i in range(10):
        site = make_site(f"many{i:02d}.test")
        site.server, site.current_release = server, "r1"
        site.save()
    rule("AhrefsBot", Action.FORBID)
    c = admin_client()
    o = c.get("/api/crawler/").json()
    assert o["deployed_count"] == 10 and o["pending_count"] == 10 and "deployed_sites" not in o
    assert [s["domain"] for s in o["pending_sample"]] == ["many00.test", "many01.test", "many02.test"]
    r = c.get("/api/crawler/sites/", {"q": "many0"}).json()
    assert (
        r["count"] == 10
        and len(r["results"]) == 4
        and r["results"][0] == {"id": r["results"][0]["id"], "domain": "many00.test", "server": "n1"}
    )
    picked = [r["results"][1]["id"], r["results"][3]["id"]]
    r = c.get("/api/crawler/sites/", {"ids": ",".join(map(str, picked))}).json()
    assert sorted(s["id"] for s in r["results"]) == sorted(picked)
    assert c.get("/api/crawler/sites/", {"pending": "1", "q": "many09"}).json()["count"] == 1
    assert c.get("/api/crawler/sites/", {"ids": "1,x"}).status_code == 400
    assert c.get("/api/crawler/sites/", {"limit": "x"}).status_code == 400


def test_a_pool_of_addresses_is_added_at_once():
    from apps.crawlers.sources import expand

    found, bad = expand("198.51.100.7\n198.51.100.10-198.51.100.13, 2001:db8::1;  198.51.100.7  10.20.0.5/24")
    assert found == ["198.51.100.7/32", "198.51.100.10/31", "198.51.100.12/31", "2001:db8::1/128", "10.20.0.0/24"]
    assert bad == [], "lines, commas, semicolons, spaces; a range as the fewest networks; a repeat once"
    assert expand("1.2.3 198.51.100.9-198.51.100.1 10.0.0.0/8")[1] and len(expand("1.2.3")[1]) == 1

    api = admin_client()
    url = "/api/crawler/sources/add_many/"
    NetworkSource.objects.create(name="Old", cidr="203.0.113.5/32")
    pool = "203.0.113.5\n203.0.113.6\n203.0.113.8-203.0.113.11"
    preview = api.post(url, {"addresses": pool, "dry_run": True}, format="json").json()
    assert preview["new"] == ["203.0.113.6/32", "203.0.113.8/30"] and preview["listed"] == ["203.0.113.5/32"]
    assert NetworkSource.objects.count() == 1, "a dry run adds nothing"
    assert api.post(url, {"addresses": pool + "\nnope", "name": "Lab"}, format="json").status_code == 400, "all or none"
    r = api.post(url, {"addresses": pool, "name": "Lab", "group": "QA"}, format="json")
    assert r.status_code == 201 and r.json()["created"] == 2
    assert set(NetworkSource.objects.filter(group="QA", name="Lab").values_list("cidr", flat=True)) == {
        "203.0.113.6/32",
        "203.0.113.8/30",
    }
    assert AuditLog.objects.filter(details__action="crawler_sources_added").exists()
    assert api.post(url, {"addresses": pool, "name": "Lab"}, format="json").status_code == 400, "nothing new"


def test_an_expression_is_compiled_by_caddy_itself_when_saved(monkeypatch):
    from apps.crawlers import policy

    conditional = "(a)?(?(1)b|c)crawler"  # Python compiles it; Go's regexp (Caddy) refuses it
    monkeypatch.setattr(policy.shutil, "which", lambda name: None)
    policy.validate_pattern(conditional, "regex")  # no caddy here: the approximation alone

    seen = []

    def caddy(cmd, **kw):
        seen.append(open(cmd[-1]).read())
        error = "Error: ... compiling matcher regexp: error parsing regexp: invalid or unsupported Perl syntax: `(?(`"
        return subprocess.CompletedProcess(cmd, 1, "", error)

    monkeypatch.setattr(policy.shutil, "which", lambda name: "/usr/local/bin/caddy")
    monkeypatch.setattr(policy.subprocess, "run", caddy)
    with pytest.raises(policy.InvalidRule, match=r"Caddy refuses the expression: invalid or unsupported Perl syntax"):
        policy.validate_pattern(conditional, "regex")
    assert '"header_regexp"' in seen[0] and "(?i)(?:(a)?(?(1)b|c)crawler)" in seen[0], "as the nodes get it"


@pytest.mark.skipif(not __import__("shutil").which("caddy"), reason="no caddy binary here (the app image has one)")
def test_the_real_caddy_refuses_what_python_accepts():
    from apps.crawlers import policy

    with pytest.raises(policy.InvalidRule, match="Caddy refuses"):
        policy.validate_pattern("(a)?(?(1)b|c)crawler", "regex")
    policy.validate_pattern("ahrefs(bot)?", "regex")
