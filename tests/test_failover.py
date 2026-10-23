"""Automatic failover: a server down long enough has its sites moved to other servers, once, safely."""

from datetime import timedelta

import pytest
from django.utils import timezone
from rest_framework.test import APIClient

from apps.core.jobs import create_job, run_job
from apps.core.models import Job
from apps.deploy.deployers import LocalDeployer, get_deployer
from apps.dns.models import DnsProvider
from apps.infra import failover
from apps.infra.models import PlacementPolicy, Server
from apps.monitoring.models import Alert
from apps.notifications.models import NotificationEvent

pytestmark = pytest.mark.django_db


@pytest.fixture
def live_site(make_site):
    site = make_site("glow.test")
    assert run_job(create_job("launch_site", site).pk).status == "succeeded"
    site.refresh_from_db()
    return site


@pytest.fixture
def spare(fakes):
    return Server.objects.create(provider=fakes["hosting"], name="node-spare", ipv4="192.0.2.50", status="active")


@pytest.fixture
def dead(monkeypatch):
    """Servers that do not answer: removing a site from them fails like SSH to a dead host."""
    servers: set[int] = set()
    real = LocalDeployer.remove

    def remove(self, domain):
        if self.server.pk in servers:
            raise ConnectionError("no route to host")
        return real(self, domain)

    monkeypatch.setattr(LocalDeployer, "remove", remove)
    return servers


def down(server, hours: float) -> Alert:
    alert = Alert.objects.create(key=f"server:{server.pk}:down", event_type="monitoring.server_down", message="down",
                                 severity="critical")  # fmt: skip
    Alert.objects.filter(pk=alert.pk).update(opened_at=timezone.now() - timedelta(hours=hours))
    return alert


def policy(hours):
    p = PlacementPolicy.current()
    p.failover_after_hours = hours
    p.save()


def test_off_until_set_and_only_after_the_hours(live_site, spare, dead):
    down(live_site.server, 10)
    assert failover.run() == {"off": True}
    policy(12)
    assert failover.run() == {"moved": [], "blocked": []}, "down 10 hours, the policy says 12"
    assert not Job.objects.filter(job_type="move_site").exists()


def test_a_dead_servers_sites_move_and_the_old_copy_waits_for_the_server(
    live_site, spare, dead, django_capture_on_commit_callbacks
):
    old = live_site.server
    dead.add(old.pk)
    down(old, 4)
    policy(3)
    with django_capture_on_commit_callbacks(execute=True):
        assert failover.run() == {"moved": ["glow.test"], "blocked": []}
    job = Job.objects.get(job_type="move_site")
    assert job.status == Job.Status.SUCCEEDED, job.error
    assert job.steps.get(name="cleanup_old_server").output["left_on"] == old.name
    live_site.refresh_from_db()
    assert live_site.server == spare and live_site.status == "live"
    assert (get_deployer(spare).site_root("glow.test") / "current" / "index.html").is_file()
    old.refresh_from_db()
    assert old.pending_removals == ["glow.test"] and get_deployer(old).site_root("glow.test").exists()
    assert NotificationEvent.objects.filter(event_type="monitoring.site_failover").exists()
    # still down: nothing removed; back: the old copy goes
    assert failover.remove_leftovers() == {}
    dead.discard(old.pk)
    assert failover.remove_leftovers() == {old.name: ["glow.test"]}
    old.refresh_from_db()
    assert old.pending_removals == [] and not get_deployer(old).site_root("glow.test").exists()


def test_a_site_is_moved_at_most_once_a_day(live_site, spare, dead, django_capture_on_commit_callbacks):
    old = live_site.server
    dead.add(old.pk)
    down(old, 4).delete()
    policy(3)
    down(old, 4)
    with django_capture_on_commit_callbacks(execute=True):
        failover.run()
    Alert.objects.all().update(resolved_at=timezone.now())
    dead.add(spare.pk)
    down(spare, 4)  # the new server dies too: no ping-pong back
    assert failover.run() == {"moved": [], "blocked": []}


def test_targets_are_live_servers_with_room_that_can_serve_the_sites_dns(live_site, spare, fakes, dead):
    other_account = DnsProvider.objects.create(name="cf-2", api_type="fake")
    Server.objects.filter(pk=spare.pk).update(ingress=Server.Ingress.TUNNEL, tunnel_provider=other_account,
                                              tunnel_id="t-1")  # fmt: skip
    dying = Server.objects.create(provider=fakes["hosting"], name="node-dying", ipv4="192.0.2.60", status="active")
    Server.objects.create(provider=fakes["hosting"], name="node-full", ipv4="192.0.2.70", status="active", capacity=0)
    old = live_site.server
    down(old, 4)
    down(dying, 1)  # down too (not long enough to be moved off, but no place to move to)
    policy(3)
    r = failover.run()
    assert r == {"moved": [], "blocked": ["glow.test"]}, "the tunnel serves another account, the rest are out"
    event = NotificationEvent.objects.get(event_type="monitoring.failover_blocked")
    assert "add a server" in event.message
    failover.run()
    assert NotificationEvent.objects.filter(event_type="monitoring.failover_blocked").count() == 1, "once a day"


def test_one_site_down_on_a_healthy_server_stays(live_site, spare):
    Alert.objects.create(key=f"site:{live_site.pk}:down", event_type="monitoring.site_down", message="down")
    Alert.objects.filter(key__startswith="site:").update(opened_at=timezone.now() - timedelta(days=2))
    policy(1)
    assert failover.run() == {"moved": [], "blocked": []}


def test_the_setting_is_part_of_the_placement_rules(admin_user):
    c = APIClient()
    c.force_authenticate(admin_user)
    r = c.put("/api/servers/placement_policy/", {"failover_after_hours": 6}, format="json")
    assert r.status_code == 200 and r.json()["failover_after_hours"] == 6
    assert PlacementPolicy.current().failover_after_hours == 6
