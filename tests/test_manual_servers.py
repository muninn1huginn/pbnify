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
    r = api.post("/api/servers/", {"provider": own.pk, "name": "lxc-demo", "ipv4": "195.114.97.109",
                                   "ssh_host": "10.0.60.20", "capacity": 3}, format="json")  # fmt: skip
    assert r.status_code == 201, r.json()
    server = Server.objects.get(name="lxc-demo")
    assert server.status == "provisioning" and server.ssh_address == "10.0.60.20"
    assert SshDeployer(server).host.endswith("@10.0.60.20")  # deploys go to the LAN address

    reached = []
    monkeypatch.setattr(infra, "_ssh_open", lambda host, timeout=5: reached.append(host) or False)
    job = api.post(f"/api/servers/{server.pk}/prepare/").json()
    assert job["status"] == "waiting" and "not open yet" in job["error"]  # retried while SSH is closed
    monkeypatch.setattr(infra, "_ssh_open", lambda host, timeout=5: True)
    ran = []
    monkeypatch.setattr(infra, "run_ansible", lambda servers, **kw: ran.append(servers[0].ssh_address) or "ok")
    assert run_job(job["id"]).status == Job.Status.SUCCEEDED
    server.refresh_from_db()
    assert server.status == "active" and ran == ["10.0.60.20"] and reached == ["10.0.60.20"]

    own.auto_provision = True  # even if switched on, own servers are never "bought" by placement
    own.save()
    HostingProvider.objects.filter(pk=fakes["hosting"].pk).update(auto_provision=False)
    with pytest.raises(infra.PlacementError):
        infra.provider_for_new_server()

    assert api.delete(f"/api/servers/{server.pk}/").status_code == 204
    vultr = HostingProvider.objects.create(name="v", api_type="vultr")
    assert api.delete(f"/api/servers/{Server.objects.create(provider=vultr, name='v1').pk}/").status_code == 400
