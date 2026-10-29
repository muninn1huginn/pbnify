"""Gates: a site open only to the clients chosen (bots by User-Agent, published IP lists, Network Sources groups);
everyone else, people and search engines included, gets the template's answer, and the platform always gets
through. The same decision in Python and in a real Caddy; published lists read from their URLs; the API."""

import httpx
import pytest
from django.utils import timezone

from apps.crawlers.models import AccessGate, Action, CrawlerRule, GateSite, NetworkSource
from apps.crawlers.policy import effective_policy, policies_for
from apps.crawlers.services import apply_site, pending_sites, reapply_gated
from apps.crawlers.signatures import BROWSER_SAMPLES, SEARCH_ENGINE_SAMPLES
from apps.deploy.caddy import caddy_site_config
from apps.traffic import ranges
from apps.traffic.models import BotRanges

from .test_crawler_library import _serve, _site_root, template
from .test_crawlers import AHREFS, admin_client, launch, needs_caddy, rule, snippet

pytestmark = pytest.mark.django_db

BROWSER = BROWSER_SAMPLES[0]
GOOGLEBOT = SEARCH_ENGINE_SAMPLES[0]
BING = "Mozilla/5.0 (compatible; bingbot/2.0; +http://www.bing.com/bingbot.htm)"
GOOGLE_IP, OFFICE_IP, OUTSIDE = "66.249.66.1", "198.51.100.7", "203.0.113.9"
PLATFORM_IP = "195.114.97.109"


@pytest.fixture(autouse=True)
def platform(settings):
    settings.PLATFORM_PUBLIC_IP = PLATFORM_IP


def ip_list(name="googlebot", cidrs=("66.249.64.0/27", "66.249.66.0/27", "2001:4860:4801:10::/64")):
    fields = {"cidrs": list(cidrs), "fetched_at": timezone.now(), "url": f"https://lists.test/{name}.json"}
    return BotRanges.objects.update_or_create(name=name, defaults=fields)[0]


def gate(sites, *, rules=(), lists=(), groups=(), status=403, **kw):
    g = AccessGate.objects.create(name=kw.pop("name", "Googlebot only"), template=template(status, name=f"g{status}"),
                                  groups=list(groups), **kw)  # fmt: skip
    g.rules.set(CrawlerRule.objects.filter(name__in=rules))
    g.lists.set(lists)
    for s in sites:
        GateSite.objects.create(gate=g, site=s)
    return g


def office():
    NetworkSource.objects.create(name="office", group="office", cidr="198.51.100.0/24")


# --- the decision -----------------------------------------------------------------------------------------
def test_a_gate_lets_in_only_what_it_names_and_answers_everyone_else_with_its_page(make_site):
    site = make_site()
    office()
    g = gate([site], rules=["AhrefsBot"], lists=[ip_list()], groups=["office"])
    policy = effective_policy(site)
    answered = policy.decide(BROWSER, OUTSIDE)
    assert (answered.status, answered.entry.category, answered.template.name) == (403, "gate", "g403"), "people too"
    assert policy.decide(BING, OUTSIDE).status == 403, "a search engine it does not name too"
    assert policy.decide(GOOGLEBOT, OUTSIDE).status == 403, "Googlebot's User-Agent alone: not named, not let in"
    assert policy.decide(GOOGLEBOT, GOOGLE_IP).status is None, "the list's addresses"
    assert policy.decide(BROWSER, "2001:4860:4801:10::5").status is None, "IPv6 of the list"
    assert policy.decide(BROWSER, OFFICE_IP).status is None, "the group's addresses"
    assert policy.decide(AHREFS, OUTSIDE).status is None, "the bot named by User-Agent, from anywhere"
    assert policy.decide(BROWSER, PLATFORM_IP).status is None, "the platform's checks always get through"
    assert policy.decide(BROWSER, "::1").status is None and policy.decide(BROWSER, "127.0.0.1").status is None
    assert policy.decide(BROWSER).status == 403, "no address: not let in"
    assert policy.logging

    rule("AhrefsBot", Action.FORBID)
    policy = effective_policy(site)
    assert policy.decide(AHREFS, OUTSIDE).status == 403 and policy.decide(AHREFS, OUTSIDE).entry.category != "gate", (
        "whom the gate lets in meets the site's ordinary rules"
    )
    out = policy.render()
    assert out.index("@crawler_gate") < out.index("crawler_forbid"), "the gate comes first"
    assert "not client_ip " in out and "66.249.66.0/27" in out and PLATFORM_IP in out and "::1/128" in out

    g.enabled = False
    g.save()
    assert effective_policy(site).gate is None, "switched off: the site as before"


def test_a_gate_by_user_agent_alone_and_one_answering_503_with_retry_after(make_site):
    site = make_site()
    gate([site], rules=["AhrefsBot"], status=503, retry_after=120)
    policy = effective_policy(site)
    d = policy.decide(BROWSER, OUTSIDE)
    assert (d.status, d.action) == (503, Action.UNAVAILABLE)
    out = policy.render()
    assert 'header Retry-After "120"' in out and "not header_regexp User-Agent" in out


def test_sites_off_the_gate_are_untouched_and_policies_take_a_fixed_number_of_queries(
    make_site, django_assert_max_num_queries
):
    sites = [make_site(f"g{i}.test") for i in range(6)]
    office()
    gate(sites[:3], rules=["AhrefsBot"], lists=[ip_list()], groups=["office"])
    with django_assert_max_num_queries(25):
        policies = policies_for(sites)
    assert all(policies[s.pk].gate is not None for s in sites[:3])
    assert all(policies[s.pk].gate is None for s in sites[3:])
    assert policies[sites[0].pk] is policies[sites[1].pk], "the same settings share one policy"


# --- applies and refreshes ----------------------------------------------------------------------------------
def test_a_gate_reaches_the_servers_and_a_changed_list_is_applied_by_itself(make_site):
    site = launch(make_site())
    other = launch(make_site("free.test"))
    google = ip_list()
    gate([site], lists=[google])
    assert site in pending_sites() and other not in pending_sites()
    assert apply_site(site)["ok"]
    assert "@crawler_gate" in snippet(site).read_text() and site not in pending_sites()
    assert reapply_gated({"googlebot"}) == 0, "nothing new for the servers: nothing applied"

    google.cidrs = [*google.cidrs, "66.249.70.0/27"]
    google.save()
    assert reapply_gated({"bingbot"}) == 0, "a list no gate uses"
    assert reapply_gated({"googlebot"}) == 1
    assert "66.249.70.0/27" in snippet(site).read_text() and not pending_sites()

    BotRanges.objects.update_or_create(name="platform", defaults={"cidrs": ["198.51.100.99"]})
    assert reapply_gated({"platform"}) == 1, "a new platform address reaches every gated site"
    assert "198.51.100.99" in snippet(site).read_text()


def test_the_daily_refresh_applies_only_what_a_changed_list_changes(make_site, monkeypatch):
    from apps.traffic import tasks

    site = launch(make_site())
    google = ip_list()
    gate([site], lists=[google])
    rule("AhrefsBot", Action.FORBID)  # an admin's change, not applied yet
    monkeypatch.setattr(ranges, "refresh", lambda: {})
    assert tasks.refresh_ranges()["gated_sites_applied"] == 0, "no list changed: the admin applies it"
    assert site in pending_sites()

    def new_google():
        BotRanges.objects.filter(name="googlebot").update(cidrs=[*google.cidrs, "66.249.70.0/27"])
        return {}

    monkeypatch.setattr(ranges, "refresh", new_google)
    assert tasks.refresh_ranges()["gated_sites_applied"] == 1
    assert "66.249.70.0/27" in snippet(site).read_text()


def test_published_lists_are_read_from_their_urls_shipped_ones_and_added_ones(db):
    def answer(request):
        if "cdn-cgi/trace" in str(request.url):
            return httpx.Response(200, text="ip=195.114.97.109\n")
        if "broken" in str(request.url):
            return httpx.Response(200, json={"prefixes": []})
        return httpx.Response(200, json={"prefixes": [{"ipv4Prefix": "192.0.2.0/28"}, {"ipv6Prefix": "2001:db8::/64"}]})

    client = httpx.Client(transport=httpx.MockTransport(answer))
    BotRanges.objects.create(name="mylist", url="https://lists.test/mine.json")
    out = ranges.refresh(client)
    assert set(ranges.BUILTIN) | {"mylist", "platform"} == set(out)
    assert out["googlebot"] == 2 and out["mylist"] == 2 and out["platform"] == "195.114.97.109"
    assert BotRanges.objects.get(name="google-special-crawlers").builtin
    broken = BotRanges.objects.get(name="mylist")
    broken.url = "https://lists.test/broken.json"
    broken.save()
    assert "only 0 prefixes" in ranges.fetch(broken, client)
    assert BotRanges.objects.get(name="mylist").cidrs == ["192.0.2.0/28", "2001:db8::/64"], "the last good one stays"


# --- a real Caddy -----------------------------------------------------------------------------------------
@needs_caddy
def test_caddy_lets_in_and_turns_away_exactly_as_the_policy_decides(make_site, tmp_path):
    site = make_site()
    office()
    rule("AhrefsBot", Action.FORBID)
    gate([site], rules=["UptimeRobot"], lists=[ip_list()], groups=["office"])
    policy = effective_policy(site)
    conf = caddy_site_config("glow.test", str(_site_root(tmp_path)), behind_tunnel=True, access=policy,
                             access_log=str(tmp_path / "access.log"))  # fmt: skip
    proc, url = _serve(tmp_path, conf, as_node=True)
    try:
        cases = [(ua, ip) for ip in (OUTSIDE, GOOGLE_IP, OFFICE_IP, PLATFORM_IP, "2001:4860:4801:10::5", None)
                 for ua in (BROWSER, GOOGLEBOT, BING, AHREFS, "Mozilla/5.0+(compatible; UptimeRobot/2.0)")]  # fmt: skip
        for ua, ip in cases:
            want = policy.decide(ua, ip or "127.0.0.1")
            headers = {"Host": "glow.test", "User-Agent": ua, **({"Cf-Connecting-Ip": ip} if ip else {})}
            resp = httpx.get(url, headers=headers)
            assert resp.status_code == (want.status or 200), (ua, ip, resp.status_code, want)
            if want.template:
                assert resp.content == want.template.body.encode(), (ua, ip)
        assert policy.decide(BROWSER, OUTSIDE).status == 403 and policy.decide(BROWSER, GOOGLE_IP).status is None
    finally:
        proc.terminate()
        proc.wait(10)


# --- API --------------------------------------------------------------------------------------------------
def test_api_gates_and_published_lists(make_site, monkeypatch):
    c = admin_client()
    sites = [launch(make_site(f"a{i}.test")) for i in range(3)]
    google = ip_list()
    unread = BotRanges.objects.create(name="never-read", url="https://lists.test/x.json")
    page = template(403, name="nginx 403")
    body = {"name": "Googlebot only", "template": page.pk, "site_ids": [sites[0].pk, sites[1].pk]}
    r = c.post("/api/crawler/gates/", body, format="json")
    assert r.status_code == 400, "a gate has to let someone in"
    r = c.post("/api/crawler/gates/", {**body, "lists": [unread.pk]}, format="json")
    assert r.status_code == 400 and "lists" in r.json(), "a list with no addresses yet would let nobody in"
    r = c.post("/api/crawler/gates/", {**body, "groups": ["nowhere"]}, format="json")
    assert r.status_code == 400 and "groups" in r.json()
    r = c.post("/api/crawler/gates/", {**body, "lists": [google.pk], "template": template(429, name="t429").pk},
               format="json")  # fmt: skip
    assert r.status_code == 400 and "template" in r.json()
    googlebot = CrawlerRule.objects.get(name="Googlebot").pk
    r = c.post("/api/crawler/gates/", {**body, "lists": [google.pk], "rules": [googlebot]}, format="json")
    assert r.status_code == 201, r.json()
    assert r.json()["site_ids"] == [sites[0].pk, sites[1].pk]
    gate_id = r.json()["id"]
    assert sorted(s.pk for s in pending_sites()) == [sites[0].pk, sites[1].pk]

    r = c.post("/api/crawler/gates/", {**body, "name": "Another", "lists": [google.pk]}, format="json")
    assert r.status_code == 400 and "a site has one gate" in str(r.json())
    r = c.patch(f"/api/crawler/gates/{gate_id}/", {"site_ids": [sites[2].pk]}, format="json")
    assert r.json()["site_ids"] == [sites[2].pk]
    policy = c.get(f"/api/sites/{sites[2].pk}/crawler_policy/").json()
    assert policy["gate"]["name"] == "Googlebot only" and policy["gate"]["status"] == 403
    assert policy["gate"]["template"] == "nginx 403 v1" and policy["gate"]["user_agents"] == 1
    assert c.get(f"/api/sites/{sites[0].pk}/crawler_policy/").json()["gate"] is None
    assert c.get("/api/crawler/").json()["gates"] == 1

    monkeypatch.setattr(ranges, "fetch", lambda row, client=None: setattr(row, "cidrs", ["192.0.2.0/28"]) or
                        row.save() or 1)  # fmt: skip
    lists = c.get("/api/crawler/ip-lists/").json()
    assert {"googlebot", "google-special-crawlers", "gptbot", "never-read"} <= {x["name"] for x in lists}
    r = c.post("/api/crawler/ip-lists/", {"name": "partner", "label": "Partner", "url": "http://p.test/x.json"},
               format="json")  # fmt: skip
    assert r.status_code == 400, "https only"
    r = c.post("/api/crawler/ip-lists/", {"name": "partner", "label": "Partner", "url": "https://p.test/x.json"},
               format="json")  # fmt: skip
    assert r.status_code == 201 and r.json()["prefixes"] == 1, "read at once"
    offered = {x["name"] for x in c.get("/api/crawler/ip-lists/catalogue/").json()}
    assert "ccbot" in offered and not any(
        "cloud.json" in x["url"] for x in c.get("/api/crawler/ip-lists/catalogue/").json()
    )
    c.post(
        "/api/crawler/ip-lists/",
        {"name": "ccbot", "label": "CCBot", "url": ranges.CATALOGUE["ccbot"][1]},
        format="json",
    )
    assert "ccbot" not in {x["name"] for x in c.get("/api/crawler/ip-lists/catalogue/").json()}, "added: not offered"
    assert c.delete(f"/api/crawler/ip-lists/{google.pk}/").status_code == 400, "a gate uses it"
    shipped = BotRanges.objects.get(name="gptbot").pk
    assert c.delete(f"/api/crawler/ip-lists/{shipped}/").status_code == 400, "a shipped one stays"
    assert c.delete(f"/api/crawler/ip-lists/{r.json()['id']}/").status_code == 204

    r = c.delete(f"/api/crawler/templates/{page.pk}/")
    assert r.status_code == 400 and "Googlebot only" in str(r.json()), "a gate answers with it"
    assert c.delete(f"/api/crawler/gates/{gate_id}/").status_code == 204
    actions = {row["action"] for row in c.get("/api/crawler/changes/").json()}
    assert {"crawler_gate_created", "crawler_gate_updated", "crawler_gate_deleted", "crawler_ip_list_added",
            "crawler_ip_list_deleted"} <= actions  # fmt: skip
