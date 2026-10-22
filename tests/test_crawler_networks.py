"""Network rules: every request from a Network Sources group answered alike, whatever its User-Agent.

The same decision in Python and in a real Caddy, ahead of User-Agent rules and experiments, never for a search
engine, never for the platform's own address; per-site overrides, sets for many sites, pending and applies."""

import httpx
import pytest

from apps.core.models import AuditLog
from apps.crawlers.metrics import summarize
from apps.crawlers.models import Action, NetworkRule, NetworkSource, SiteNetworkOverride
from apps.crawlers.policy import InvalidRule, check_network_group, effective_policy, policies_for
from apps.crawlers.services import apply_site, pending_sites
from apps.crawlers.signatures import BROWSER_SAMPLES, SEARCH_ENGINE_SAMPLES
from apps.deploy.caddy import caddy_site_config

from .test_crawler_library import _serve, _site_root, assign, controlled, template
from .test_crawlers import AHREFS, CURL, SEMRUSH, admin_client, launch, needs_caddy, rule, snippet

pytestmark = pytest.mark.django_db

BROWSER = BROWSER_SAMPLES[0]
GOOGLE = SEARCH_ENGINE_SAMPLES[0]


def group(name="ahrefs", cidrs=("198.51.100.0/24", "2001:db8:a::/48"), enabled=True):
    for c in cidrs:
        NetworkSource.objects.create(name=f"{name} {c}", group=name, cidr=c, enabled=enabled)


def net_rule(name="Ahrefs IPs", grp="ahrefs", action=Action.FORBID, enabled=True, **kw):
    return NetworkRule.objects.create(name=name, group=grp, action=action, enabled=enabled, **kw)


# --- the decision -----------------------------------------------------------------------------------------
def test_a_network_rule_answers_its_addresses_whatever_they_send(make_site):
    site = make_site()
    group()
    net_rule()
    policy = effective_policy(site)
    for ua in (AHREFS, BROWSER, CURL, ""):
        d = policy.decide(ua, "198.51.100.7")
        assert (d.status, d.entry.name, d.entry.source) == (403, "Ahrefs IPs", "default"), ua
    assert policy.decide(BROWSER, "2001:db8:a::5").status == 403, "IPv6 too"
    assert policy.decide(GOOGLE, "198.51.100.7").status is None, "search engines are never answered instead"
    assert policy.decide(AHREFS, "203.0.113.9").status is None, "everyone else: as before"
    assert policy.decide(AHREFS).status is None, "no address: no network"
    out = policy.render()
    assert "client_ip 198.51.100.0/24 2001:db8:a::/48" in out and "handle @crawler_net_forbid_1" in out
    assert policy.logging


def test_network_rules_come_before_user_agent_rules_and_experiments(make_site):
    site = make_site()
    rule("UptimeRobot", Action.ALLOW)
    rule("SemrushBot", Action.THROTTLE)
    group()
    net_rule(action=Action.GONE)
    exp = controlled([site], ["198.51.100.0/24"], action=Action.FORBID)
    assign(exp, site, "B")
    policy = effective_policy(site)
    assert policy.decide("Mozilla/5.0+(compatible; UptimeRobot/2.0)", "198.51.100.7").status == 410, "beats Allow"
    assert policy.decide(SEMRUSH, "198.51.100.7").status == 410
    assert policy.decide(AHREFS, "198.51.100.7").status == 410, "and the experiment scoped to the same addresses"
    assert policy.decide(SEMRUSH, "203.0.113.9").status == 429
    out = policy.render()
    assert out.index("@crawler_net_gone_1") < out.index("@crawler_throttle_1") < out.index("@crawler_test_forbid_1")


def test_precedence_between_network_rules_and_logging_only(make_site):
    site = make_site()
    group("wide", ["198.51.100.0/24"])
    group("narrow", ["198.51.100.7/32"])
    net_rule("wide", "wide", Action.UNAVAILABLE, retry_after=120)
    net_rule("narrow", "narrow", Action.FORBID)
    policy = effective_policy(site)
    assert policy.decide(CURL, "198.51.100.7").status == 403, "403 before 503, as for User-Agents"
    assert policy.decide(CURL, "198.51.100.8").status == 503
    assert 'header Retry-After "120"' in policy.render()
    NetworkRule.objects.update(action=Action.LOG)
    rule("SemrushBot", Action.FORBID)
    policy = effective_policy(site)
    assert policy.classify(CURL, "198.51.100.7")[0] == Action.LOG and policy.logging
    assert policy.classify(SEMRUSH, "198.51.100.7")[0] == Action.FORBID, "logging changes nothing"
    assert "client_ip" not in policy.render()


def test_the_rate_limiter_skips_what_the_network_rules_answer(make_site, settings):
    settings.CRAWLER_RATE_LIMIT_PLUGIN = True
    site = make_site()
    rule("SemrushBot", Action.THROTTLE)
    group()
    net_rule()
    out = effective_policy(site).render()
    zone = out[out.index("rate_limit {") :]
    assert "not client_ip 198.51.100.0/24 2001:db8:a::/48" in zone, "a limiter is not a handle: it would count them"
    assert out.index("@crawler_net_forbid_1") < out.index("rate_limit {")


def test_overrides_disabled_sources_and_empty_groups(make_site):
    a, b, c = make_site("a.test"), make_site("b.test"), make_site("c.test")
    group()
    r = net_rule(enabled=False)
    SiteNetworkOverride.objects.create(site=a, rule=r, action=Action.NOT_FOUND)
    policies = policies_for([a, b])
    assert policies[a.pk].decide(CURL, "198.51.100.1").status == 404 and policies[a.pk].networks[0].source == "site"
    assert policies[b.pk].decide(CURL, "198.51.100.1").status is None, "off: only where a site sets it"
    r.enabled = True
    r.save()
    SiteNetworkOverride.objects.create(site=c, rule=r, action=Action.ALLOW)
    assert effective_policy(c).networks == [] and effective_policy(c).render() == "", "Allow: exempt on that site"
    NetworkSource.objects.filter(cidr="198.51.100.0/24").update(enabled=False)
    assert effective_policy(b).decide(CURL, "198.51.100.1").status is None, "a disabled network answers nobody"
    assert effective_policy(b).decide(CURL, "2001:db8:a::1").status == 403
    NetworkSource.objects.update(enabled=False)
    assert effective_policy(b).networks == [] and not effective_policy(b).logging, "an empty group: nothing"


def test_metrics_count_a_network_answer_as_intended(make_site):
    site = make_site()
    group()
    net_rule()
    records = [{"ts": 1, "ip": "198.51.100.1", "uri": "/", "ua": BROWSER, "status": 403, "ms": 1},
               {"ts": 2, "ip": "203.0.113.1", "uri": "/", "ua": BROWSER, "status": 403, "ms": 1}]  # fmt: skip
    stats = summarize(records, effective_policy(site), [])
    assert stats["all"]["false_blocks"] == 1, "only the 403 outside the group should not have happened"


def test_policies_with_network_rules_take_a_fixed_number_of_queries(make_site, django_assert_max_num_queries):
    sites = [make_site(f"q{i}.test") for i in range(30)]
    group()
    r = net_rule()
    SiteNetworkOverride.objects.create(site=sites[0], rule=r, action=Action.LOG)
    with django_assert_max_num_queries(9):
        policies = policies_for(sites)
    assert policies[sites[0].pk].classify(CURL, "198.51.100.1")[0] == Action.LOG
    assert policies[sites[1].pk] is policies[sites[2].pk], "the same settings: one policy object"


def test_the_platform_address_never_joins_a_network_rules_group(settings):
    settings.PLATFORM_PUBLIC_IP = "198.51.100.50"
    group()
    with pytest.raises(InvalidRule, match="platform's own address"):
        check_network_group("ahrefs")
    check_network_group("other")


# --- the pending state and applies --------------------------------------------------------------------------
def test_a_group_change_makes_the_sites_pending_and_an_apply_writes_it(make_site):
    site = launch(make_site())
    assert site not in pending_sites()
    group()
    net_rule()
    assert site in pending_sites()
    result = apply_site(site)
    assert result["ok"], result
    assert "client_ip 198.51.100.0/24 2001:db8:a::/48" in snippet(site).read_text()
    assert site not in pending_sites()
    NetworkSource.objects.create(name="more", group="ahrefs", cidr="203.0.113.0/24")
    assert site in pending_sites(), "a new address in the group reaches the servers with the next apply"
    NetworkSource.objects.create(name="elsewhere", group="other", cidr="192.0.2.0/24")
    apply_site(site)
    assert site not in pending_sites()


@needs_caddy
@pytest.mark.parametrize("in_group", [True, False])
def test_caddy_answers_the_group_exactly_as_the_policy_decides(make_site, tmp_path, in_group):
    site = make_site()
    rule("AhrefsBot", Action.FORBID)
    rule("SemrushBot", Action.THROTTLE, retry_after=90)
    rule("UptimeRobot", Action.ALLOW)
    page = template(503, name="busy", html="<p>busy {later}</p>", css="", default=True)
    # the requests come from 127.0.0.1: in the group, or not
    group("probe", ["127.0.0.1/32" if in_group else "198.51.100.0/24", "::1/128" if in_group else "2001:db8::/48"])
    net_rule("probe", "probe", Action.UNAVAILABLE, retry_after=120)
    exp = controlled([site], ["127.0.0.1/32"], action=Action.GONE, rules=("MJ12bot",))
    assign(exp, site, "B")
    policy = effective_policy(site)
    conf = caddy_site_config("glow.test", str(_site_root(tmp_path)), behind_tunnel=True, access=policy,
                             access_log=str(tmp_path / "access.log"))  # fmt: skip
    proc, url = _serve(tmp_path, conf)
    try:
        uas = [AHREFS, SEMRUSH, "Mozilla/5.0 (compatible; MJ12bot/v1.4.8)", "Mozilla/5.0+(compatible; UptimeRobot/2.0)",
               CURL, *BROWSER_SAMPLES[:2], *SEARCH_ENGINE_SAMPLES[:3]]  # fmt: skip
        for ua in uas:
            want = policy.decide(ua, "127.0.0.1")
            resp = httpx.get(url, headers={"Host": "glow.test", "User-Agent": ua})
            assert resp.status_code == (want.status or 200), (ua, resp.status_code, want)
            if want.template:
                assert resp.content == want.template.body.encode(), (ua, resp.text)
            if want.entry is not None and want.entry.category == "network":
                assert resp.headers["Retry-After"] == "120" and resp.text == "<p>busy {later}</p>"
        browser = policy.decide(BROWSER_SAMPLES[0], "127.0.0.1")
        assert browser.status == (503 if in_group else None)
        assert (browser.template.template_id if browser.template else None) == (page.pk if in_group else None)
        assert policy.decide(SEARCH_ENGINE_SAMPLES[0], "127.0.0.1").status is None
    finally:
        proc.terminate()
        proc.wait(10)


# --- API --------------------------------------------------------------------------------------------------
def test_api_network_rules_sets_for_sites_and_the_site_policy(make_site):
    c = admin_client()
    sites = [launch(make_site(f"n{i}.test")) for i in range(4)]
    r = c.post("/api/crawler/network-rules/", {"name": "Ahrefs IPs", "group": "ahrefs"}, format="json")
    assert r.status_code == 400 and "group" in r.json(), "the group has to exist"
    group()
    NetworkSource.objects.create(name="off", group="ahrefs", cidr="203.0.113.0/24", enabled=False)
    r = c.post("/api/crawler/network-rules/", {"name": "Ahrefs IPs", "group": "ahrefs", "action": "throttle"},
               format="json")  # fmt: skip
    assert r.status_code == 400 and "action" in r.json(), "429 is a User-Agent rule's rate limit"
    r = c.post("/api/crawler/network-rules/", {"name": "Ahrefs IPs", "group": "ahrefs", "action": "forbid"},
               format="json")  # fmt: skip
    assert r.status_code == 201, r.json()
    assert r.json()["networks"] == 2, "answered with its counts, as the list shows it"
    pk = r.json()["id"]
    assert r.json()["enabled"] is False, "nothing answers until an admin turns it on or sets it for sites"
    rows = c.get("/api/crawler/network-rules/").json()
    assert (rows[0]["networks"], rows[0]["sites_overridden"]) == (2, 0), "enabled networks only"
    assert not pending_sites()

    body = {"all": True, "share": 50, "seed": "s1", "network_overrides": {str(pk): "forbid"}}
    preview = c.post("/api/crawler/overrides/bulk/", {**body, "dry_run": True}, format="json").json()
    assert (preview["sites"], preview["of"]) == (2, 4)
    assert c.post("/api/crawler/overrides/bulk/", body, format="json").json()["sample"] == preview["sample"]
    chosen = [s for s in sites if s.domain.name in preview["sample"]]
    assert sorted(s.pk for s in pending_sites()) == sorted(s.pk for s in chosen)
    assert c.get("/api/crawler/network-rules/").json()[0]["sites_overridden"] == 2

    policy = c.get(f"/api/sites/{chosen[0].pk}/crawler_policy/").json()
    assert policy["networks"] == [{"rule": pk, "name": "Ahrefs IPs", "action": "forbid", "source": "site",
                                   "networks": 2, "template": None}]  # fmt: skip
    assert policy["network_overrides"] == {str(pk): "forbid"} and policy["pending"]
    r = c.put(f"/api/sites/{chosen[0].pk}/crawler_policy/", {"network_overrides": {str(pk): "gone"}}, format="json")
    assert r.json()["networks"][0]["action"] == "gone"
    r = c.put(f"/api/sites/{chosen[0].pk}/crawler_policy/",
              {"overrides": {}, "network_overrides": {str(pk): "throttle"}}, format="json")  # fmt: skip
    assert r.status_code == 400 and SiteNetworkOverride.objects.get(site=chosen[0]).action == "gone"
    r = c.put(f"/api/sites/{chosen[0].pk}/crawler_policy/", {"network_overrides": {str(pk): None}}, format="json")
    assert r.json()["networks"] == [] and r.json()["network_overrides"] == {}

    assert c.post("/api/crawler/network-rules/bulk/", {"ids": [pk], "enabled": True}, format="json").status_code == 200
    assert len(pending_sites()) == 4
    r = c.post("/api/crawler/simulate/", {"site_id": sites[0].pk, "user_agents": [BROWSER]}, format="json")
    rows = {row["address"]: row for row in r.json()["rows"]}
    assert rows["ahrefs 198.51.100.0/24 (198.51.100.0/24)"]["status"] == 403
    assert rows["ahrefs 198.51.100.0/24 (198.51.100.0/24)"]["rule"] == "Ahrefs IPs"
    overview = c.get("/api/crawler/").json()
    assert (overview["network_rules"], overview["network_rules_enabled"]) == (1, 1)
    assert "throttle" not in {a["value"] for a in overview["network_actions"]}

    assert c.delete(f"/api/crawler/network-rules/{pk}/").status_code == 204
    actions = {row["action"] for row in c.get("/api/crawler/changes/").json()}
    assert {"crawler_network_rule_created", "crawler_network_overrides", "crawler_network_rules_bulk",
            "crawler_network_rule_deleted"} <= actions  # fmt: skip
    assert AuditLog.objects.filter(details__action="crawler_network_overrides").count() == 3


def test_api_keeps_the_platform_address_out_of_ruled_groups(settings):
    settings.PLATFORM_PUBLIC_IP = "203.0.113.50"
    c = admin_client()
    group()
    net_rule()
    r = c.post("/api/crawler/sources/", {"name": "x", "group": "ahrefs", "cidr": "203.0.113.0/24"}, format="json")
    assert r.status_code == 400 and "platform" in str(r.json())
    r = c.post("/api/crawler/sources/", {"name": "x", "group": "ahrefs", "cidr": "203.0.113.0/24", "enabled": False},
               format="json")  # fmt: skip
    assert r.status_code == 201, "a disabled source answers nobody"
    assert c.patch(f"/api/crawler/sources/{r.json()['id']}/", {"enabled": True}, format="json").status_code == 400
    r = c.post("/api/crawler/sources/add_many/", {"addresses": "203.0.113.50", "name": "x", "group": "ahrefs"},
               format="json")  # fmt: skip
    assert r.status_code == 400 and "platform" in str(r.json())
    r = c.post("/api/crawler/sources/import/", {"csv": "cidr,group\n203.0.113.50,ahrefs\n"}, format="json")
    assert r.status_code == 400 and "platform" in str(r.json())
    r = c.post("/api/crawler/sources/", {"name": "x", "group": "lab", "cidr": "203.0.113.50"}, format="json")
    assert r.status_code == 201, "another group: a test source as before"
    r = c.post("/api/crawler/network-rules/", {"name": "lab", "group": "lab"}, format="json")
    assert r.status_code == 400 and "platform" in str(r.json())
