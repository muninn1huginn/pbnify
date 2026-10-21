import json

import httpx
import pytest

from apps.core import http
from apps.core.jobs import create_job, run_job
from apps.dns.adapters import CloudflareDns, FakeDns
from apps.dns.models import DnsProvider
from apps.infra.models import Server
from apps.infra.security import parse

pytestmark = pytest.mark.django_db


@pytest.fixture(autouse=True)
def clean_fake_dns():
    FakeDns.zones.clear()
    FakeDns.tunnels.clear()


def tunnel_server(fakes, name="lxc-1"):
    server = Server.objects.create(provider=fakes["hosting"], name=name, ipv4="10.0.60.20", status="provisioning",
                                   ingress="cloudflare_tunnel", tunnel_provider=fakes["dns"])  # fmt: skip
    assert run_job(create_job("prepare_server", server).pk).status == "succeeded"
    server.refresh_from_db()
    return server


def test_site_on_a_tunnel_server_gets_a_proxied_cname_and_tunnel_route(make_site, fakes, settings):
    server = tunnel_server(fakes)
    assert server.status == "active" and server.tunnel_id == "tun-1"
    site = make_site("glow.test")
    site.domain.dns_provider = fakes["dns"]
    site.domain.save()
    job = create_job("launch_site", site)
    assert run_job(job.pk).status == "succeeded", job.error
    site.refresh_from_db()
    assert site.server == server
    records = FakeDns.zones["glow.test"]["records"]
    assert records == {
        ("CNAME", "glow.test"): "tun-1.cfargotunnel.com",
        ("CNAME", "www.glow.test"): "tun-1.cfargotunnel.com",
    }
    tunnel = FakeDns.tunnels["pbnify-lxc-1"]
    assert [r["hostname"] for r in tunnel["ingress"]] == ["glow.test", "www.glow.test"]
    caddy = (settings.LOCAL_DEPLOY_ROOT / server.name / "caddy" / "glow.test.caddy").read_text()
    assert "http://glow.test {" in caddy and "http://www.glow.test {" in caddy  # TLS ends at Cloudflare

    # moving to a server with a public IP turns the CNAMEs back into A records and frees the tunnel route
    direct = Server.objects.create(provider=fakes["hosting"], name="vps-1", ipv4="203.0.113.7", status="active")
    job = create_job("move_site", site, params={"server_id": direct.pk})
    assert run_job(job.pk).status == "succeeded", job.error
    assert FakeDns.zones["glow.test"]["records"] == {
        ("A", "glow.test"): "203.0.113.7",
        ("A", "www.glow.test"): "203.0.113.7",
    }
    assert FakeDns.tunnels["pbnify-lxc-1"]["ingress"] == []
    assert set(site.domain.dns_records.values_list("record_type", flat=True)) == {"A"}


def test_tunnel_needs_the_domain_on_the_same_cloudflare_account(make_site, fakes):
    tunnel_server(fakes)
    other = DnsProvider.objects.create(name="other-dns", api_type="fake")
    site = make_site("glow.test")
    site.domain.dns_provider = other
    site.domain.save()
    job = create_job("launch_site", site)
    run_job(job.pk)
    job.refresh_from_db()
    assert job.status == "failed" and "must use that DNS provider" in job.error


def test_audit_requires_cloudflared_on_tunnel_servers():
    probe = "\n".join([
        "nft_drop=1", "nft_enabled=enabled", "f2b_active=active", "f2b_sshd=yes", "ssh_password=no", "ssh_kbd=no",
        "ssh_root=prohibit-password", "updates_enabled=enabled", "updates_periodic=1", "key_unrestricted=0",
        "cloudflared=inactive",
    ])  # fmt: skip
    assert parse(probe)["ok"] is True  # direct servers do not need it
    result = parse(probe, tunnel=True)
    assert result["ok"] is False and result["checks"][-1]["key"] == "cloudflared"


def test_cloudflare_tunnel_and_record_calls():
    calls = []

    def handler(req):
        calls.append((req.method, req.url.path, json.loads(req.content) if req.content else None))
        path = req.url.path
        ok = lambda result: httpx.Response(200, json={"success": True, "result": result})  # noqa: E731
        if path.endswith("/cfd_tunnel") and req.method == "GET":
            return ok([])
        if path.endswith("/cfd_tunnel") and req.method == "POST":
            return ok({"id": "t-9", "token": "tok"})
        if path.endswith("/configurations"):
            return ok({})
        if path.endswith("/dns_records") and req.method == "GET":
            if req.url.params.get("type") == "CNAME":
                return ok([])
            return ok([{"id": "a1", "type": "A", "name": "glow.com"}, {"id": "m1", "type": "MX", "name": "glow.com"}])
        if req.method == "DELETE":
            return ok({"id": "a1"})
        if path.endswith("/dns_records") and req.method == "POST":
            return ok({"id": "c1"})
        return httpx.Response(404, json={"success": False, "errors": [{"message": path}]})

    http.TRANSPORT_OVERRIDE = httpx.MockTransport(handler)
    try:
        cf = CloudflareDns(DnsProvider.objects.create(name="cf", api_type="cloudflare",
                                                      credentials={"api_token": "t", "account_id": "acc"}))  # fmt: skip
        assert cf.ensure_tunnel("pbnify-lxc-1") == {"id": "t-9", "token": "tok"}
        cf.set_tunnel_ingress("t-9", ["glow.com", "www.glow.com"], "http://localhost:80")
        cf.clear_address_records("z1", "glow.com", keep={"CNAME"})
        assert cf.upsert_record("z1", "CNAME", "glow.com", "t-9.cfargotunnel.com", proxied=True) == "c1"
    finally:
        http.TRANSPORT_OVERRIDE = None
    assert (
        "POST",
        "/client/v4/accounts/acc/cfd_tunnel",
        {"name": "pbnify-lxc-1", "config_src": "cloudflare"},
    ) in calls
    ingress = next(c[2] for c in calls if c[1].endswith("/configurations"))["config"]["ingress"]
    assert ingress[-1] == {"service": "http_status:404"} and ingress[0]["service"] == "http://localhost:80"
    assert [c[1] for c in calls if c[0] == "DELETE"] == ["/client/v4/zones/z1/dns_records/a1"]  # the A, not the MX
    created = next(c[2] for c in calls if c[0] == "POST" and c[1].endswith("/dns_records"))
    assert created == {
        "type": "CNAME",
        "name": "glow.com",
        "content": "t-9.cfargotunnel.com",
        "ttl": 1,
        "proxied": True,
    }


def test_tunnel_from_before_the_rename_is_renamed_in_place(db):
    import json

    import httpx

    from apps.core import http
    from apps.dns.adapters import CloudflareDns, FakeDns
    from apps.dns.models import DnsProvider

    FakeDns.tunnels["pbonica-node"] = {"id": "tun-old", "ingress": []}
    fake = FakeDns(DnsProvider.objects.create(name="f", api_type="fake"))
    assert fake.ensure_tunnel("pbnify-node", "tun-old")["id"] == "tun-old"
    assert "pbnify-node" in FakeDns.tunnels and "pbonica-node" not in FakeDns.tunnels

    calls = []

    def handler(req):
        calls.append((req.method, req.url.path, json.loads(req.content) if req.content else None))
        if req.url.path.endswith("/cfd_tunnel/t-1") and req.method == "GET":
            return httpx.Response(200, json={"success": True, "result": {"id": "t-1", "name": "pbonica-node"}})
        if req.url.path.endswith("/cfd_tunnel/t-1/token"):
            return httpx.Response(200, json={"success": True, "result": "tok"})
        return httpx.Response(200, json={"success": True, "result": {"id": "t-1"}})

    http.TRANSPORT_OVERRIDE = httpx.MockTransport(handler)
    try:
        cf = CloudflareDns(DnsProvider.objects.create(name="cf", api_type="cloudflare",
                                                      credentials={"api_token": "t", "account_id": "acc"}))  # fmt: skip
        assert cf.ensure_tunnel("pbnify-node", "t-1") == {"id": "t-1", "token": "tok"}
    finally:
        http.TRANSPORT_OVERRIDE = None
    assert ("PATCH", "/client/v4/accounts/acc/cfd_tunnel/t-1", {"name": "pbnify-node"}) in calls
    assert not any(c[0] == "POST" for c in calls)  # no second tunnel
