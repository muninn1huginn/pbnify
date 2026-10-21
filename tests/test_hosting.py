"""Hosting adapters against API responses shaped like the providers' documented payloads."""

import json
from decimal import Decimal

import httpx
import pytest

from apps.core import http
from apps.infra import services
from apps.infra.adapters import DigitalOceanHosting, HostingError, VultrHosting
from apps.infra.models import HostingProvider, Server

pytestmark = pytest.mark.django_db
PUB = "ssh-ed25519 AAAAC3NzaC1lZDI1NTE5AAAAIDeployKeyForTests pbnify-deploy"


class Api:
    """Tiny router: (method, path) -> handler; records requests."""

    def __init__(self, routes):
        self.routes, self.calls = routes, []

    def __call__(self, request: httpx.Request):
        self.calls.append((request.method, request.url.path, json.loads(request.content or b"null")))
        for (method, path), handler in self.routes.items():
            if request.method == method and request.url.path == path:
                status, body = handler(request) if callable(handler) else (200, handler)
                return httpx.Response(status, json=body)
        return httpx.Response(404, json={"error": "not found"})


@pytest.fixture
def api():
    def install(routes):
        recorder = Api(routes)
        http.TRANSPORT_OVERRIDE = httpx.MockTransport(recorder)
        return recorder

    yield install
    http.TRANSPORT_OVERRIDE = None


def provider(api_type, **kw):
    return HostingProvider.objects.create(name=api_type, api_type=api_type, credentials={"api_token": "t"}, **kw)


VULTR_PLANS = {"plans": [
    {"id": "vc2-1c-0.5gb-v6", "vcpu_count": 1, "ram": 512, "monthly_cost": 2.5, "type": "vc2", "locations": ["ewr"]},
    {"id": "vc2-1c-0.5gb", "vcpu_count": 1, "ram": 512, "monthly_cost": 3.5, "type": "vc2", "locations": ["ewr"]},
    {"id": "vc2-1c-1gb", "vcpu_count": 1, "ram": 1024, "monthly_cost": 5, "type": "vc2", "locations": ["ewr", "fra"]},
]}  # fmt: skip


def test_vultr_cheapest_plan_skips_ipv6_only_and_respects_region(api):
    api({("GET", "/v2/plans"): VULTR_PLANS})
    a = VultrHosting(provider("vultr"))
    assert a.cheapest_plan("ewr").plan_id == "vc2-1c-0.5gb"  # $2.50 plan is IPv6-only
    assert a.cheapest_plan("fra").monthly_cost == Decimal("5")
    with pytest.raises(HostingError):
        a.cheapest_plan("sgp")


def test_vultr_create_is_idempotent_and_uploads_key_once(api):
    created = []

    def create(req):
        created.append(json.loads(req.content))
        return 202, {"instance": {"id": "abc", "main_ip": "0.0.0.0", "status": "pending", "power_status": "stopped",
                                  "server_status": "none", "region": "ewr", "label": "node-1"}}  # fmt: skip

    recorder = api({
        ("GET", "/v2/instances"): {"instances": []},
        ("GET", "/v2/os"): {"os": [{"id": 477, "name": "Debian 11 x64 (bullseye)"}, {"id": 2136, "name": "Debian 12 x64 (bookworm)"}]},
        ("GET", "/v2/ssh-keys"): {"ssh_keys": []},
        ("POST", "/v2/ssh-keys"): {"ssh_key": {"id": "key-1"}},
        ("POST", "/v2/instances"): create,
    })  # fmt: skip
    info = VultrHosting(provider("vultr")).create_server(
        "node-1", region="ewr", plan="vc2-1c-0.5gb", image="debian-12", ssh_public_key=PUB
    )
    assert info.ipv4 is None and info.status != "running"  # 0.0.0.0 = not assigned yet
    body = created[0]
    assert body["os_id"] == 2136 and body["sshkey_id"] == ["key-1"] and body["label"] == "node-1"
    assert ("POST", "/v2/ssh-keys", {"name": "pbnify-deploy", "ssh_key": PUB}) in recorder.calls

    # Second attempt (e.g. after a crash): found by label, nothing is created again.
    api({("GET", "/v2/instances"): {"instances": [{"id": "abc", "label": "node-1", "main_ip": "203.0.113.5",
         "status": "active", "power_status": "running", "server_status": "ok", "region": "ewr"}]}})  # fmt: skip
    again = VultrHosting(provider("vultr2")).create_server(
        "node-1", region="ewr", plan="vc2-1c-0.5gb", image="debian-12", ssh_public_key=PUB
    )
    assert again.ipv4 == "203.0.113.5" and again.status == "running" and len(created) == 1


def test_digitalocean_cheapest_and_create(api):
    created = []

    def create(req):
        created.append(json.loads(req.content))
        return 202, {
            "droplet": {"id": 42, "status": "new", "networks": {"v4": [], "v6": []}, "region": {"slug": "fra1"}}
        }

    api({
        ("GET", "/v2/sizes"): {"sizes": [
            {"slug": "s-1vcpu-512mb-10gb", "price_monthly": 4, "vcpus": 1, "memory": 512, "regions": ["fra1"], "available": True},
            {"slug": "s-1vcpu-1gb", "price_monthly": 6, "vcpus": 1, "memory": 1024, "regions": ["fra1"], "available": True},
            {"slug": "legacy", "price_monthly": 1, "vcpus": 1, "memory": 512, "regions": ["fra1"], "available": False},
        ]},
        ("GET", "/v2/droplets"): {"droplets": []},
        ("GET", "/v2/account/keys"): {"ssh_keys": [{"id": 7, "public_key": PUB, "name": "x"}]},
        ("POST", "/v2/droplets"): create,
    })  # fmt: skip
    a = DigitalOceanHosting(provider("digitalocean"))
    assert a.cheapest_plan("fra1").plan_id == "s-1vcpu-512mb-10gb"
    info = a.create_server("node-2", region="fra1", plan="s-1vcpu-512mb-10gb", image="", ssh_public_key=PUB)
    assert info.provider_server_id == "42" and info.status == "new"
    assert created[0]["ssh_keys"] == [7] and created[0]["image"] == "debian-12-x64"  # existing key reused


def test_api_errors_surface_with_status(api):
    api({("GET", "/v2/account"): lambda r: (401, {"error": "Invalid API token"})})
    with pytest.raises(HostingError, match="HTTP 401"):
        VultrHosting(provider("vultr")).verify()


def test_prepare_server_waits_for_boot_then_ssh(api, monkeypatch, settings, tmp_path):
    settings.DEPLOY_SSH_KEY_PATH = str(tmp_path / "keys" / "deploy")
    prov = provider("vultr", auto_provision=True)
    server = Server.objects.create(provider=prov, name="node-1", provider_server_id="abc",
                                   status=Server.Status.PROVISIONING)  # fmt: skip
    state = {"status": "pending", "ip": "0.0.0.0"}
    api({("GET", "/v2/instances/abc"): lambda r: (200, {"instance": {
        "id": "abc", "main_ip": state["ip"], "status": "active" if state["status"] == "running" else "pending",
        "power_status": "running" if state["status"] == "running" else "stopped",
        "server_status": "ok" if state["status"] == "running" else "installingbooting", "region": "ewr"}})})  # fmt: skip
    ssh = {"open": False}
    monkeypatch.setattr(services, "_ssh_open", lambda ip, timeout=5: ssh["open"])
    monkeypatch.setattr(services, "run_ansible", lambda servers, **kw: "ansible ok")
    from apps.infra import security

    monkeypatch.setattr(security, "audit", lambda server: {"ok": True, "checks": []})

    with pytest.raises(services.ServerNotReady, match="installingbooting"):
        services.prepare_server(server)
    state.update(status="running", ip="203.0.113.9")
    with pytest.raises(services.ServerNotReady, match="SSH"):
        services.prepare_server(server)
    server.refresh_from_db()
    assert server.ipv4 == "203.0.113.9"  # picked up as soon as the provider assigned it
    ssh["open"] = True
    assert services.prepare_server(server) == "ansible ok"
    server.refresh_from_db()
    assert server.status == Server.Status.ACTIVE


def test_deploy_key_generated_once(settings, tmp_path):
    settings.DEPLOY_SSH_KEY_PATH = str(tmp_path / "keys" / "deploy")
    first = services.ensure_deploy_key()
    assert first.startswith("ssh-ed25519") and services.ensure_deploy_key() == first
    assert (tmp_path / "keys" / "deploy").stat().st_mode & 0o077 == 0  # private key not readable by others


def test_cheapest_provider_wins(fakes):
    HostingProvider.objects.filter(pk=fakes["hosting"].pk).update(monthly_cost=6)
    cheap = HostingProvider.objects.create(
        name="vultr", api_type="vultr", auto_provision=True, monthly_cost=Decimal("3.5")
    )
    assert services.provider_for_new_server() == cheap


def test_admin_and_deploy_keys_are_separate_when_configured(settings, tmp_path):
    settings.DEPLOY_SSH_KEY_PATH = str(tmp_path / "keys" / "deploy")
    settings.ADMIN_SSH_KEY_PATH = str(tmp_path / "keys" / "admin")
    deploy, admin = services.ensure_deploy_key(), services.ensure_admin_key()
    assert deploy != admin and admin.endswith("pbnify-admin")
    # Admin logins try the admin key first, then the deploy key that older servers still accept for root.
    assert services.admin_identities() == [settings.ADMIN_SSH_KEY_PATH, settings.DEPLOY_SSH_KEY_PATH]
    settings.ADMIN_SSH_KEY_PATH = settings.DEPLOY_SSH_KEY_PATH
    assert services.admin_identities() == [settings.DEPLOY_SSH_KEY_PATH]


def test_only_the_public_half_is_needed_to_read_a_key(settings, tmp_path):
    """The web app gets <key>.pub only: it must read it, never generate a pair of its own."""
    pub = tmp_path / "admin.pub"
    pub.write_text("ssh-ed25519 AAAA pbnify-admin\n")
    settings.ADMIN_SSH_KEY_PATH = str(tmp_path / "admin")
    assert services.ensure_admin_key() == "ssh-ed25519 AAAA pbnify-admin"
    assert not (tmp_path / "admin").exists()


def test_private_keys_stay_off_the_web_app():
    import yaml
    from django.conf import settings

    compose = yaml.safe_load((settings.BASE_DIR / "docker-compose.yml").read_text())
    private = {"deploy_key", "admin_key"}

    def secrets(service):
        return {s if isinstance(s, str) else s["source"] for s in compose["services"][service].get("secrets", [])}

    assert secrets("worker-provisioning") >= private
    assert secrets("worker-deploy") & private == {"deploy_key"}
    for service in ("web", "worker-generation", "worker-wayback", "worker-monitoring", "beat"):
        assert not secrets(service) & private, service


def test_leaving_the_platform_removes_both_keys_by_body(settings, tmp_path):
    import subprocess

    settings.DEPLOY_SSH_KEY_PATH = str(tmp_path / "deploy")
    settings.ADMIN_SSH_KEY_PATH = str(tmp_path / "admin")
    deploy, admin = services.ensure_deploy_key().split()[1], services.ensure_admin_key().split()[1]
    keys = tmp_path / "authorized_keys"
    keys.write_text(f"ssh-ed25519 {deploy} renamed\nfrom=\"10.0.0.1\",restrict ssh-ed25519 {admin} x\n"
                    "ssh-ed25519 AAAAmine me@laptop\n")  # fmt: skip
    sed = services.release_script().split("&& sed -i ", 1)[1].split(' "$f"')[0]
    subprocess.run(f"sed -i {sed} {keys}", shell=True, check=True)
    assert keys.read_text() == "ssh-ed25519 AAAAmine me@laptop\n"
