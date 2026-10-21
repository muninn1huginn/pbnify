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
    assert p["dns"]["id"] and "fewest zones" in p["dns"]["reason"] and not p["dns"]["locked"]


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

    empty_but_crowded = Server.objects.create(provider=own, name="a", ipv4="203.0.113.10", status="active")
    twin = Server.objects.create(provider=own, name="twin", ipv4="203.0.113.11", capacity=1, status="active")
    loaded_but_alone = Server.objects.create(provider=own, name="b", ipv4="198.51.100.10", status="active")
    for name, server in (("n1.test", twin), ("n2.test", twin), ("n3.test", loaded_but_alone)):
        neighbour = make_site(name)
        neighbour.server = server
        neighbour.save()
    c = choose(make_site("new.test"))
    # 'a' is empty but its /24 already holds 2 sites; 'b' holds 1 site and nothing else shares its /24
    assert c.server == loaded_but_alone and "/24 with 1" in c.why
    assert c.server != empty_but_crowded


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
