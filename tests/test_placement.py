import pytest
from django.contrib.auth import get_user_model
from rest_framework.test import APIClient

from apps.core.jobs import create_job, run_job
from apps.dns.models import DnsProvider
from apps.infra.models import HostingProvider, Server

pytestmark = pytest.mark.django_db


@pytest.fixture
def api(db):
    c = APIClient()
    c.force_authenticate(get_user_model().objects.create_user("boss", is_staff=True, is_superuser=True))
    return c


@pytest.fixture
def own(db):
    return HostingProvider.objects.create(name="own", api_type="manual")


def test_recommendation_explains_itself_and_warns(api, make_site, own):
    busy = Server.objects.create(provider=own, name="busy", ipv4="203.0.113.10", capacity=1, status="active")
    Server.objects.create(provider=own, name="calm", ipv4="203.0.113.11", capacity=6, status="active")
    neighbour = make_site("neighbour.test")
    neighbour.server = busy
    neighbour.save()
    site = make_site("new.test")

    p = api.get(f"/api/sites/{site.pk}/placement/").json()
    assert p["server"]["name"] == "calm" and not p["server"]["manual"]
    assert "smallest footprint" in p["server"]["reason"]
    warnings = {o["name"]: o["warnings"] for o in p["server"]["options"]}
    assert any("full" in w for w in warnings["busy"])
    assert any("same /24" in w for w in warnings["calm"])  # 203.0.113.0/24 is shared with the neighbour
    assert p["dns"]["id"] and "DNS account" in p["dns"]["reason"] and not p["dns"]["locked"]


def test_the_placement_card_asks_the_database_the_same_whatever_the_number_of_servers(api, make_site, own):
    from django.db import connection
    from django.test.utils import CaptureQueriesContext

    site = make_site("count.test")

    def queries():
        with CaptureQueriesContext(connection) as q:
            assert api.get(f"/api/sites/{site.pk}/placement/").status_code == 200
        return len(q)

    def servers(start, n):
        for i in range(start, start + n):
            Server.objects.create(provider=own, name=f"n{i}", ipv4=f"203.0.113.{10 + i}", asn=f"AS{i}", status="active")

    servers(0, 2)
    queries()  # the first one makes the placement policy's row
    few = queries()
    servers(2, 8)
    assert queries() == few  # not four counts a server: 400 servers took 1.6 s


def test_hand_picked_server_and_dns_are_kept_and_conflicts_refused(api, make_site, own, fakes):
    cf_a = DnsProvider.objects.create(name="cf-a", api_type="fake")
    cf_b = DnsProvider.objects.create(name="cf-b", api_type="fake")
    tunnel = Server.objects.create(provider=own, name="tun", ssh_host="10.0.60.20", ingress="cloudflare_tunnel",
                                   tunnel_provider=cf_a, tunnel_id="t1", status="active")  # fmt: skip
    site = make_site("pick.test")

    r = api.post(f"/api/sites/{site.pk}/placement/", {"server": tunnel.pk, "dns_provider": cf_b.pk}, format="json")
    assert r.status_code == 400 and "Tunnel" in r.json()["detail"]
    site.refresh_from_db()
    assert site.server_id is None and site.domain.dns_provider_id is None  # nothing half-saved

    p = api.post(f"/api/sites/{site.pk}/placement/", {"server": tunnel.pk}, format="json").json()
    assert p["server"]["manual"] and p["server"]["name"] == "tun"
    assert p["dns"]["id"] == cf_a.pk and "tunnel" in p["dns"]["reason"]  # follows the tunnel by itself

    p = api.post(f"/api/sites/{site.pk}/placement/", {"server": None}, format="json").json()
    assert not p["server"]["manual"]


def test_launch_follows_the_choice_and_locks_it_after_deploy(api, make_site, fakes):
    site = make_site("go.test")
    chosen = Server.objects.create(provider=fakes["hosting"], name="chosen", ipv4="198.51.100.7", status="active",
                                   provider_server_id="fake-chosen")  # fmt: skip
    Server.objects.create(provider=fakes["hosting"], name="emptier", ipv4="198.51.100.8", status="active")
    api.post(f"/api/sites/{site.pk}/placement/", {"server": chosen.pk}, format="json")
    job = create_job("launch_site", site)
    assert run_job(job.pk).status == "succeeded"
    site.refresh_from_db()
    assert site.server == chosen
    assert "set for this site" in job.steps.get(name="assign_server").output["why"]
    r = api.post(f"/api/sites/{site.pk}/placement/", {"server": None}, format="json")
    assert r.status_code == 409
    assert api.get(f"/api/sites/{site.pk}/placement/").json()["dns"]["locked"] is True


def test_spreads_by_footprint_before_load(make_site, own):
    from apps.infra.placement import choose

    empty = Server.objects.create(provider=own, name="a", ipv4="203.0.113.10", status="active")
    twin = Server.objects.create(provider=own, name="twin", ipv4="203.0.113.11", capacity=1, status="active")
    used = Server.objects.create(provider=own, name="b", ipv4="198.51.100.10", status="active")
    for name, server in (("n1.test", twin), ("n2.test", used)):
        neighbour = make_site(name)
        neighbour.server = server
        neighbour.save()
    c = choose(make_site("new.test"))
    # 'a' is empty, its /24 holds 1 site; 'b' already hosts a site: sharing the server itself costs most
    assert c.server == empty and "0 network sites on it" in c.why and c.server != used


def test_five_sites_spread_over_servers_and_dns_accounts(make_site, own):
    from apps.infra.placement import recommend_dns
    from apps.infra.services import place_site

    servers = [
        Server.objects.create(provider=own, name=f"lxc{i}", ssh_host=f"10.0.60.{20 + i}", status="active")
        for i in range(5)
    ]  # fmt: skip  (tunnel-style: no public IP, nothing but the server tells them apart)
    for i in range(3):
        DnsProvider.objects.create(name=f"cf{i}", api_type="cloudflare")
    sites = [make_site(f"batch{i}.test") for i in range(5)]
    placed = {place_site(site).pk for site in sites}
    assert placed == {s.pk for s in servers}  # one each

    picks = {recommend_dns(make_site(f"spread{i}.test"))[0].name for i in range(12)}
    assert len(picks) > 1 and all(p.startswith("cf") for p in picks)  # random among real accounts, never fake
    again = make_site("stable.test")
    assert recommend_dns(again)[0] == recommend_dns(again)[0]  # the card and the launch agree


def test_rules_send_the_site_to_a_new_vps(make_site, own, fakes):
    from apps.infra.models import PlacementPolicy
    from apps.infra.placement import choose
    from apps.infra.services import place_site

    full_subnet = Server.objects.create(provider=own, name="s1", ipv4="203.0.113.10", status="active")
    neighbour = make_site("neighbour.test")
    neighbour.server = full_subnet
    neighbour.save()
    PlacementPolicy.objects.update_or_create(pk=1, defaults={"max_sites_per_subnet24": 1})
    site = make_site("new.test")
    c = choose(site)
    assert c.server is None and c.provider == fakes["hosting"] and "breaks a rule" in c.why
    server = place_site(site)
    assert server.provider == fakes["hosting"] and server != full_subnet

    PlacementPolicy.objects.filter(pk=1).update(max_sites_per_provider=0)
    other = make_site("third.test")
    c = choose(other)
    assert c.server is None and c.provider is None and "limit" in c.why


def test_asn_lookup_parses_team_cymru(monkeypatch):
    import httpx

    from apps.infra import asn

    class Resp:
        def json(self):
            return {"Answer": [{"data": '"13335 | 104.16.0.0/13 | US | arin | 2014-03-28"'}]}

    monkeypatch.setattr(asn.httpx, "get", lambda *a, **kw: Resp())
    assert asn.asn_for("104.21.18.78") == "AS13335"
    assert asn.asn_for("10.0.60.20") == "" and asn.asn_for("not an ip") == ""

    def down(*a, **kw):
        raise httpx.ConnectError("no network")

    monkeypatch.setattr(asn.httpx, "get", down)
    assert asn.asn_for("8.8.8.8") == ""  # a hint, never a blocker


def test_policy_api(api):
    assert api.get("/api/servers/placement_policy/").json()["max_sites_per_subnet24"] is None
    r = api.put("/api/servers/placement_policy/", {"max_sites_per_subnet24": 2, "max_sites_per_asn": 5,
                                                   "max_sites_per_provider": None}, format="json")  # fmt: skip
    assert r.status_code == 200 and r.json()["max_sites_per_asn"] == 5
    assert api.put("/api/servers/placement_policy/", {"max_sites_per_asn": -1}, format="json").status_code == 400


def test_capacity_defaults_to_25_and_can_be_changed(api, make_site, own):
    server = Server.objects.create(provider=own, name="big", ipv4="203.0.113.50", status="active")
    assert server.capacity == 25 and HostingProvider(name="x", api_type="vultr").default_capacity == 25
    site = make_site("on-it.test")
    site.server = server
    site.save()
    assert api.post(f"/api/servers/{server.pk}/capacity/", {"capacity": 0}, format="json").status_code == 400
    r = api.post(f"/api/servers/{server.pk}/capacity/", {"capacity": 30}, format="json")
    assert r.status_code == 200 and r.json()["capacity"] == 30


def _on_dns(site, provider, pair=("aspen.ns.cloudflare.com", "corey.ns.cloudflare.com")):
    site.domain.dns_provider, site.domain.dns_zone_id, site.domain.nameservers = provider, f"z{site.pk}", list(pair)
    site.domain.save()
    return site


def test_dns_goes_to_the_least_used_account_within_the_limit_per_ns_pair(api, make_site, own):
    from apps.infra.models import PlacementPolicy
    from apps.infra.placement import recommend_dns

    busy, used, empty = (DnsProvider.objects.create(name=n, api_type="cloudflare") for n in ("busy", "used", "empty"))
    for i in range(2):
        _on_dns(make_site(f"b{i}.test"), busy)
    _on_dns(make_site("u0.test"), used, ("kim.ns.cloudflare.com", "lou.ns.cloudflare.com"))
    site = make_site("new.test")
    provider, why, _ = recommend_dns(site)
    assert provider == empty and "least used of 3 DNS accounts (0 network sites" in why

    _on_dns(make_site("e0.test"), empty, ("ada.ns.cloudflare.com", "bob.ns.cloudflare.com"))
    provider, why, _ = recommend_dns(site)
    assert provider in (used, empty) and "1 network sites, NS " in why, "never the busiest while others have room"

    PlacementPolicy.objects.update_or_create(pk=1, defaults={"max_sites_per_dns_account": 1})
    provider, why, _ = recommend_dns(site)
    assert provider is None and "add a DNS account" in why, "every NS pair is at the limit: said, not broken"

    p = api.get("/api/servers/placement_policy/").json()
    rows = {r["name"]: r for r in p["dns_accounts"]}
    assert p["max_sites_per_dns_account"] == 1 and rows["busy"]["sites"] == 2
    assert rows["busy"]["nameservers"] == "aspen.ns.cloudflare.com + corey.ns.cloudflare.com"
    card = api.get(f"/api/sites/{site.pk}/placement/").json()["dns"]
    assert {o["name"]: o["sites"] for o in card["options"]}["busy"] == 2


def test_a_tunnel_server_counts_its_accounts_ns_pair(make_site, own):
    from apps.infra.models import PlacementPolicy
    from apps.infra.placement import choose, describe_server, recommend_dns

    cf_a = DnsProvider.objects.create(name="cf-a", api_type="cloudflare")
    tunnel = Server.objects.create(provider=own, name="tun", ssh_host="10.0.60.20", ingress="cloudflare_tunnel",
                                   tunnel_provider=cf_a, tunnel_id="t1", status="active")  # fmt: skip
    for i in range(2):
        s = _on_dns(make_site(f"t{i}.test"), cf_a)
        s.server = tunnel
        s.save()
    site = make_site("new.test")
    assert choose(site).server == tunnel and "cf-a" in recommend_dns(site)[0].name

    PlacementPolicy.objects.update_or_create(pk=1, defaults={"max_sites_per_dns_account": 2})
    c = choose(site)
    assert c.server is None and "DNS account 'cf-a'" in c.why, "the tunnel would put a third site on its NS pair"
    assert any("breaks the rule" in w for w in describe_server(tunnel, site)["warnings"])
    other = Server.objects.create(provider=own, name="own-ip", ipv4="198.51.100.7", status="active")
    assert choose(site).server == other
