import pytest
from django.contrib.auth import get_user_model
from rest_framework.test import APIClient

from apps.core.jobs import run_job
from apps.core.models import Job
from apps.deploy.deployers import SshDeployer
from apps.infra import services as infra
from apps.infra.models import HostingProvider, Server

pytestmark = pytest.mark.django_db


@pytest.fixture
def api(db):
    c = APIClient()
    c.force_authenticate(get_user_model().objects.create_user("boss", is_staff=True, is_superuser=True))
    return c


@pytest.fixture
def own(db):
    return HostingProvider.objects.create(name="proxmox", api_type="manual")


def test_add_prepare_and_remove_an_own_server(api, own, fakes, monkeypatch):
    r = api.post("/api/servers/", {"provider": fakes["hosting"].pk, "name": "x", "ipv4": "203.0.113.5"}, format="json")
    assert r.status_code == 400 and "Own server" in str(r.json())
    from apps.infra import security

    reached = []
    monkeypatch.setattr(infra, "_ssh_open", lambda host, timeout=5: reached.append(host) or False)
    monkeypatch.setattr(security, "_ssh_root", lambda server, script: GOOD)
    r = api.post("/api/servers/", {"provider": own.pk, "name": "lxc-demo", "ipv4": "195.114.97.109",
                                   "ssh_host": "10.0.60.20", "capacity": 3}, format="json")  # fmt: skip
    assert r.status_code == 201, r.json()
    server = Server.objects.get(name="lxc-demo")
    assert server.status == "provisioning" and server.ssh_address == "10.0.60.20"
    assert SshDeployer(server).host.endswith("@10.0.60.20")  # deploys go to the LAN address

    job = api.post(f"/api/servers/{server.pk}/prepare/").json()  # the one the add started, still waiting
    assert job["status"] == "waiting" and "not open yet" in job["error"]  # retried while SSH is closed
    monkeypatch.setattr(infra, "_ssh_open", lambda host, timeout=5: True)
    ran = []
    monkeypatch.setattr(infra, "run_ansible", lambda servers, **kw: ran.append(servers[0].ssh_address) or "ok")
    assert run_job(job["id"]).status == Job.Status.SUCCEEDED
    server.refresh_from_db()
    assert server.status == "active" and ran == ["10.0.60.20"] and set(reached) == {"10.0.60.20"}

    own.auto_provision = True  # even if switched on, own servers are never "bought" by placement
    own.save()
    HostingProvider.objects.filter(pk=fakes["hosting"].pk).update(auto_provision=False)
    with pytest.raises(infra.PlacementError):
        infra.provider_for_new_server()

    assert api.delete(f"/api/servers/{server.pk}/").status_code == 204
    vultr = HostingProvider.objects.create(name="v", api_type="vultr")
    assert api.delete(f"/api/servers/{Server.objects.create(provider=vultr, name='v1').pk}/").status_code == 400


GOOD = """nft_drop=1
nft_enabled=enabled
f2b_active=active
f2b_sshd=yes
ssh_password=no
ssh_kbd=no
ssh_root=without-password
updates_enabled=enabled
updates_periodic=1
listening=22,80,443
"""


def test_audit_parses_the_probe():
    from apps.infra.security import failures, parse

    good = parse(GOOD)
    assert good["ok"] and good["listening_ports"] == ["22", "80", "443"] and len(good["checks"]) == 9
    bad = parse(GOOD.replace("f2b_sshd=yes", "f2b_sshd=no").replace("ssh_password=no", "ssh_password=yes"))
    assert not bad["ok"]
    assert failures(bad) == ("fail2ban guards SSH: the sshd jail is not running (got no); "
                             "SSH passwords off: PasswordAuthentication must be no (got yes)")  # fmt: skip


def test_adding_a_server_hardens_it_and_a_failed_audit_keeps_it_out(api, own, monkeypatch):
    from apps.infra import security

    monkeypatch.setattr(infra, "_ssh_open", lambda host, timeout=5: True)
    monkeypatch.setattr(infra, "run_ansible", lambda servers, **kw: "ok")
    monkeypatch.setattr(security, "_ssh_root", lambda server, script: GOOD.replace("nft_drop=1", "nft_drop=0"))
    r = api.post("/api/servers/", {"provider": own.pk, "name": "lxc-1", "ipv4": "195.114.97.109"}, format="json")
    assert r.status_code == 201
    server = Server.objects.get(name="lxc-1")
    job = Job.objects.get(job_type="prepare_server")  # started by the add itself
    assert job.status == Job.Status.FAILED and "security audit failed" in job.error and "Firewall" in job.error
    assert server.status == "provisioning" and server.security["ok"] is False  # never offered to sites
    assert infra.pick_server() is None

    monkeypatch.setattr(security, "_ssh_root", lambda server, script: GOOD)
    from apps.core.jobs import reset_step

    reset_step(job)
    assert run_job(job.pk).status == Job.Status.SUCCEEDED
    server.refresh_from_db()
    assert server.status == "active" and server.security["ok"]
    assert api.post(f"/api/servers/{server.pk}/audit/").json()["security"]["ok"]
