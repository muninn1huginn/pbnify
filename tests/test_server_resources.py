"""Resource snapshots of servers: read-only probe, parsing, warnings, the Collect stats endpoint."""

import pytest
from django.contrib.auth import get_user_model
from rest_framework.test import APIClient

from apps.infra.models import HostingProvider, Server
from apps.infra.resources import collect, parse

pytestmark = pytest.mark.django_db

GiB = 1024**3
PROBE_OUTPUT = f"""disk_root={40 * GiB} {36 * GiB} {4 * GiB}
disk_sites={40 * GiB} {36 * GiB} {4 * GiB} /
sites_bytes=123456789
mem=2000000 500000
load=0.50 0.40 0.30
cpus=2
uptime=86400.55
caddy=active
cloudflared=inactive
"""


def test_parse_reads_every_figure_and_warns_on_a_full_disk():
    r = parse(PROBE_OUTPUT, tunnel=True)
    assert r["disk"] == {"total": 40 * GiB, "used": 36 * GiB, "free": 4 * GiB, "pct": 90.0}
    assert r["sites_disk"]["mount"] == "/" and r["sites_bytes"] == 123456789
    assert r["memory"]["pct"] == 75.0 and r["memory"]["total"] == 2000000 * 1024
    assert r["load"] == {"1m": 0.5, "5m": 0.4, "15m": 0.3, "cpus": 2, "pct": 25.0}
    assert r["uptime_s"] == 86400
    assert r["services"] == {"caddy": "active", "cloudflared": "inactive"}
    # the sites directory on the root disk is not warned about twice
    assert r["warnings"] == ["Disk 90% full", "cloudflared is inactive"] and r["ok"] is False


def test_a_container_shows_its_own_cpu_not_its_hosts_load():
    second = 1_000_000_000  # ns
    out = PROBE_OUTPUT.replace("load=0.50", "load=12.00") + f"virt=lxc\ncg_cpu=1000000 1500000 0 {second}\n"
    load = parse(out + "cg_max=max 100000\n")["load"]
    assert load["host"] is True and load["1m"] == 12.0
    assert load["pct"] == 25.0, "half a CPU-second of 2 CPUs, not the host's 12 / 2"
    assert parse(out + "cg_max=50000 100000\n")["load"]["pct"] == 100.0, "of its quota: half a CPU"
    assert parse(out.replace("cg_cpu", "x"))["load"]["pct"] is None, "no cgroup figures: unknown, not the host's"
    assert "host" not in parse(PROBE_OUTPUT + "virt=none\n")["load"]


def test_parse_without_tunnel_ignores_cloudflared_and_tolerates_gaps():
    r = parse("disk_root=100 10 90\ncaddy=active\n")
    assert r["services"] == {"caddy": "active"} and r["ok"] is True
    assert r["memory"] is None and r["load"] is None and r["sites_bytes"] is None
    assert parse("")["warnings"] == ["caddy is unknown", "Disk usage could not be read"]


def test_a_separate_full_sites_disk_is_its_own_warning():
    out = PROBE_OUTPUT.replace(f"disk_root={40 * GiB} {36 * GiB} {4 * GiB}", "disk_root=100 10 90")
    out = out.replace(" /\n", " /srv\n")
    assert parse(out)["warnings"] == ["Sites disk (/srv) 90% full"]


def test_collect_on_a_fake_server_measures_this_machine(fakes, settings):
    server = Server.objects.create(provider=fakes["hosting"], name="node-1", status=Server.Status.ACTIVE)
    (settings.LOCAL_DEPLOY_ROOT / "node-1" / "sites").mkdir(parents=True)
    (settings.LOCAL_DEPLOY_ROOT / "node-1" / "sites" / "a.html").write_text("x" * 5000)
    r = collect(server)
    server.refresh_from_db()
    assert server.resources == r and r["fake"] and r["services"] == {}
    assert r["disk"]["total"] > 0 and r["memory"]["total"] > 0 and r["sites_bytes"] >= 5000


def test_collect_over_ssh_runs_only_the_read_only_probe(monkeypatch):
    own = HostingProvider.objects.create(name="own", api_type="manual")
    server = Server.objects.create(provider=own, name="n1", ssh_host="203.0.113.5", status=Server.Status.ACTIVE)
    scripts = []
    monkeypatch.setattr("apps.infra.resources._ssh_root", lambda s, script: scripts.append(script) or PROBE_OUTPUT)
    assert collect(server)["disk"]["pct"] == 90.0
    assert "sites=/srv/sites" in scripts[0]
    for word in ("rm ", "mv ", "> /", "tee", "systemctl restart", "systemctl stop"):
        assert word not in scripts[0]

    def unreachable(s, script):
        raise RuntimeError("SSH to 203.0.113.5 failed: timeout")

    monkeypatch.setattr("apps.infra.resources._ssh_root", unreachable)
    r = collect(server)
    assert r["ok"] is False and "timeout" in r["error"]


def test_collect_stats_endpoint(fakes, settings):
    admin = get_user_model().objects.create_superuser("root", password="pw-12345")
    c = APIClient()
    c.force_authenticate(admin)
    a = Server.objects.create(provider=fakes["hosting"], name="a", status=Server.Status.ACTIVE)
    b = Server.objects.create(provider=fakes["hosting"], name="b", status=Server.Status.ACTIVE)
    r = c.post("/api/servers/collect_stats/", {"ids": [a.pk]}, format="json")
    assert r.status_code == 202 and r.json()["servers"] == [a.pk] and r.json()["started_at"]
    assert c.get(f"/api/servers/{a.pk}/").json()["resources"]["collected_at"] >= r.json()["started_at"]
    assert not c.get(f"/api/servers/{b.pk}/").json()["resources"]
    r = c.post("/api/servers/collect_stats/", {}, format="json")
    assert sorted(r.json()["servers"]) == sorted([a.pk, b.pk])
    assert c.get(f"/api/servers/{b.pk}/").json()["resources"]["collected_at"]


def test_audit_all_runs_in_the_background_and_lands_on_each_server(fakes):
    admin = get_user_model().objects.create_superuser("root", password="pw-12345")
    c = APIClient()
    c.force_authenticate(admin)
    a = Server.objects.create(provider=fakes["hosting"], name="a", status=Server.Status.ACTIVE)
    b = Server.objects.create(provider=fakes["hosting"], name="b", status=Server.Status.ACTIVE)
    r = c.post("/api/servers/audit_all/", {"ids": [a.pk]}, format="json")
    assert r.status_code == 202 and r.json()["servers"] == [a.pk]
    assert c.get(f"/api/servers/{a.pk}/").json()["security"]["checked_at"]
    assert not c.get(f"/api/servers/{b.pk}/").json()["security"]
    r = c.post("/api/servers/audit_all/", {}, format="json")
    assert sorted(r.json()["servers"]) == sorted([a.pk, b.pk])
    assert c.get(f"/api/servers/{b.pk}/").json()["security"]["checked_at"]


def test_many_servers_are_read_in_parallel(fakes, monkeypatch, settings):
    import threading
    import time

    from apps.infra.resources import collect_many

    settings.COLLECT_CONCURRENCY = 8
    running, peak, lock = 0, 0, threading.Lock()

    def slow(server):
        nonlocal running, peak
        with lock:
            running += 1
            peak = max(peak, running)
        time.sleep(0.05)
        with lock:
            running -= 1
        return {"collected_at": "now", "ok": True, "name": server.name}

    monkeypatch.setattr("apps.infra.resources.snapshot", slow)
    servers = [Server.objects.create(provider=fakes["hosting"], name=f"s{i}") for i in range(16)]
    results = collect_many(servers)
    assert peak > 1 and all(results[s.pk]["name"] == s.name for s in servers)
    assert Server.objects.get(name="s3").resources["name"] == "s3"
