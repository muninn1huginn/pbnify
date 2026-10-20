import pytest
from rest_framework.test import APIClient

from apps.core.jobs import create_job, run_job
from apps.deploy.deployers import get_deployer
from apps.dns.models import DnsProvider
from apps.infra.models import Server

pytestmark = pytest.mark.django_db


@pytest.fixture
def api(admin_user):
    c = APIClient()
    c.force_authenticate(admin_user)
    return c


@pytest.fixture
def live_site(make_site):
    site = make_site("glow.test")
    assert run_job(create_job("launch_site", site).pk).status == "succeeded"
    site.refresh_from_db()
    return site


def test_move_to_another_server_without_downtime(api, live_site, fakes):
    old = live_site.server
    new = Server.objects.create(provider=fakes["hosting"], name="node-2", ipv4="192.0.2.20", status="active")
    assert api.post(f"/api/sites/{live_site.pk}/move/", {"server": old.pk}, format="json").status_code == 400
    job = api.post(f"/api/sites/{live_site.pk}/move/", {"server": new.pk}, format="json").json()
    assert job["status"] == "succeeded", job["error"]
    live_site.refresh_from_db()
    assert live_site.server == new and live_site.status == "live"
    assert (get_deployer(new).site_root("glow.test") / "current" / "index.html").is_file()
    assert not get_deployer(old).site_root("glow.test").exists()  # removed only after the new one is healthy
    assert set(live_site.domain.dns_records.values_list("content", flat=True)) == {"192.0.2.20"}
    rel = list(live_site.releases.values_list("name", "pruned"))
    assert rel[0] == (live_site.current_release, False) and all(p for _, p in rel[1:])


def test_move_refuses_full_or_unprepared_targets(api, live_site, fakes, make_site):
    full = Server.objects.create(provider=fakes["hosting"], name="full", ipv4="192.0.2.30", status="active", capacity=0)
    r = api.post(f"/api/sites/{live_site.pk}/move/", {"server": full.pk}, format="json")
    assert r.status_code == 400 and "full" in r.json()["detail"]
    draft = make_site("draft.test")
    r = api.post(f"/api/sites/{draft.pk}/move/", {"server": full.pk}, format="json")
    assert r.status_code == 400 and "Launch" in r.json()["detail"]


def test_change_dns_provider(api, live_site):
    cf2 = DnsProvider.objects.create(name="dns-2", api_type="fake")
    old_zone = live_site.domain.dns_zone_id
    job = api.post(f"/api/sites/{live_site.pk}/change_dns/", {"dns_provider": cf2.pk}, format="json").json()
    assert job["status"] == "succeeded", job["error"]
    domain = live_site.domain
    domain.refresh_from_db()
    assert domain.dns_provider == cf2 and domain.dns_zone_id and domain.dns_zone_id != "" and old_zone
    assert domain.dns_records.count() == 2
    again = api.post(f"/api/sites/{live_site.pk}/change_dns/", {"dns_provider": cf2.pk}, format="json")
    assert again.status_code == 400 and "already uses" in again.json()["detail"]
