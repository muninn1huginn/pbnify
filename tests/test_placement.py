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
    assert "least loaded" in p["server"]["reason"]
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
