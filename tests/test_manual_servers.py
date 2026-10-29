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

    assert api.delete(f"/api/servers/{server.pk}/").status_code == 400  # no confirmation
    r = api.delete(f"/api/servers/{server.pk}/?confirm=lxc-demo")
    assert r.status_code == 200 and not Server.objects.filter(pk=server.pk).exists()
    from tests.conftest import FORGOTTEN_HOSTS

    assert FORGOTTEN_HOSTS == [("10.0.60.20", 22)], "a new machine on this address is trusted afresh"


GOOD = """nft_drop=1
nft_enabled=enabled
fw_ports=22,80,443
ssh_meter=2
f2b_active=active
f2b_sshd=yes
ssh_password=no
ssh_kbd=no
ssh_root=without-password
ssh_methods=publickey
ssh_users=deploy,root
ssh_forwarding=no
ssh_weak=
root_password=*
updates_enabled=enabled
updates_periodic=1
updates_vendors=2
auto_reboot=true
reboot_waits_days=
container=lxc
time_synced=yes
journal_capped=1
sysctl=1,0,1,1,1,1,0
caddy_admin=127.0.0.1:2019
caddy_behind=
key_unrestricted=0
foreign_keys=root ssh-ed25519 hetzner-console;admin ssh-rsa -
listening=22,80,443,2019
"""


def test_audit_parses_the_probe():
    from apps.infra.security import failures, parse

    good = parse(GOOD)
    assert good["ok"], failures(good)
    assert good["listening_ports"] == ["22", "80", "443", "2019"] and good["firewall_ports"] == ["22", "80", "443"]
    assert good["foreign_keys"] == ["root ssh-ed25519 hetzner-console", "admin ssh-rsa -"], "shown, not judged"
    assert "sysctl" not in {c["key"] for c in good["checks"]}, "a container cannot set the kernel's values"
    assert not parse(GOOD.replace("key_unrestricted=0", "key_unrestricted=1"))["ok"]  # key usable from anywhere
    bad = parse(GOOD.replace("f2b_sshd=yes", "f2b_sshd=no").replace("ssh_password=no", "ssh_password=yes"))
    assert not bad["ok"]
    assert failures(bad) == ("fail2ban guards SSH: the sshd jail is not running (got no); "
                             "SSH passwords off: PasswordAuthentication must be no (got yes)")  # fmt: skip


@pytest.mark.parametrize(
    "change, failing",
    [
        (("fw_ports=22,80,443", "fw_ports=22,80,443,3306"), "fw_ports"),  # a port nobody meant to open
        (("fw_ports=22,80,443", "fw_ports="), "fw_ports"),  # no rules read at all
        (("ssh_meter=2", "ssh_meter=0"), "ssh_meter"),
        (("ssh_methods=publickey", "ssh_methods=any"), "ssh_methods"),
        (("ssh_users=deploy,root", "ssh_users="), "ssh_users"),
        (("ssh_forwarding=no", "ssh_forwarding=no,yes"), "ssh_forwarding"),
        (("ssh_weak=", "ssh_weak=hmac-sha1"), "ssh_weak"),
        (("root_password=*", "root_password=$"), "root_password"),
        (("updates_vendors=2", "updates_vendors=0"), "updates_vendors"),
        (("auto_reboot=true", "auto_reboot=false"), "auto_reboot"),
        (("reboot_waits_days=", "reboot_waits_days=3"), "reboot_waits_days"),
        (("time_synced=yes", "time_synced=no"), "time_synced"),
        (("journal_capped=1", "journal_capped=0"), "journal_capped"),
        (("caddy_admin=127.0.0.1:2019", "caddy_admin=127.0.0.1:2019,*:2019"), "caddy_admin"),
        (("caddy_behind=", "caddy_behind=2.10.2 < 2.11.7"), "caddy_behind"),
        (("container=lxc", "container=none"), "sysctl"),  # a VM's own kernel: its values are checked
    ],
)
def test_each_check_fails_on_its_own(change, failing):
    from apps.infra.security import parse

    result = parse(GOOD.replace(*change))
    assert [c["key"] for c in result["checks"] if not c["ok"]] == [failing]


def test_the_firewall_check_follows_the_ssh_port_and_the_tunnel():
    from apps.infra.security import parse

    assert parse(GOOD.replace("fw_ports=22,80,443", "fw_ports=2222,80,443"), ssh_port=2222)["ok"]
    tunnel = GOOD.replace("fw_ports=22,80,443", "fw_ports=22") + "cloudflared=active\n"
    assert parse(tunnel, tunnel=True)["ok"]
    assert not parse(tunnel.replace("fw_ports=22", "fw_ports=22,80,443"), tunnel=True)["ok"], "no web ports"
    vm = GOOD.replace("container=lxc", "container=none").replace("sysctl=1,0,1,1,1,1,0", "sysctl=1,1,0,0,0,0,1")
    assert parse(vm)["ok"] and parse(vm.replace("container=none", "container="))["ok"]


def test_the_daily_audit_alerts_on_drift_and_closes_it_once_fixed(own, monkeypatch):
    from apps.infra import security, tasks
    from apps.notifications.models import NotificationEvent

    server = Server.objects.create(provider=own, name="lxc-1", ipv4="195.114.97.109", status="active")
    Server.objects.create(provider=own, name="lxc-2", ipv4="195.114.97.110", status="provisioning")  # its job's
    probed = []
    out = {"probe": GOOD.replace("ssh_password=no", "ssh_password=yes")}
    monkeypatch.setattr(security, "_ssh_root", lambda s, script: probed.append(s.name) or out["probe"])
    assert tasks.audit_servers() == {"audited": 1, "failing": 1} and probed == ["lxc-1"]
    event = NotificationEvent.objects.get(event_type="monitoring.server_insecure")
    assert event.is_incident and "PasswordAuthentication" in event.message
    tasks.audit_servers()
    assert NotificationEvent.objects.filter(event_type="monitoring.server_insecure").count() == 1, "one incident"

    out["probe"] = GOOD
    assert tasks.audit_servers() == {"audited": 1, "failing": 0}
    event.refresh_from_db()
    assert event.resolved_at and NotificationEvent.objects.filter(event_type="monitoring.server_secure").exists()
    server.refresh_from_db()
    assert server.security["ok"]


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


def test_ssh_user_and_port_reach_ansible_audits_and_deploys(api, own, monkeypatch):
    import json
    import subprocess

    from apps.infra import security

    r = api.post("/api/servers/", {"provider": own.pk, "name": "lxc-sudo", "ipv4": "195.114.97.109",
                                   "ssh_host": "10.0.60.20", "ssh_user": "debian", "ssh_port": 2222},
                 format="json")  # fmt: skip
    assert r.status_code == 201, r.json()
    server = Server.objects.get(name="lxc-sudo")
    assert (server.ssh_user, server.ssh_port) == ("debian", 2222)

    seen = {}

    def fake_run(cmd, **kw):
        if "ansible-playbook" in cmd[0]:
            seen["inventory"] = json.load(open(cmd[cmd.index("-i") + 1]))
        else:
            seen["ssh"] = cmd
        return subprocess.CompletedProcess(cmd, 0, stdout=GOOD, stderr="")

    infra.ensure_deploy_key(), infra.ensure_admin_key()  # real ssh-keygen, before it is faked below
    monkeypatch.setattr(infra.subprocess, "run", fake_run)
    infra.run_ansible([server])
    host = seen["inventory"]["all"]["hosts"]["lxc-sudo"]
    assert (host["ansible_user"], host["ansible_port"], host["ssh_port"]) == ("debian", 2222, 2222)

    monkeypatch.setattr(security.subprocess, "run", fake_run)
    security._ssh_root(server, "true")
    assert "debian@10.0.60.20" in seen["ssh"] and seen["ssh"][-1] == "sudo -n sh -s"
    assert seen["ssh"][seen["ssh"].index("-p") + 1] == "2222"
    assert SshDeployer(server).ssh_opts[SshDeployer(server).ssh_opts.index("-p") + 1] == "2222"


def test_connection_check_reports_a_closed_port():
    from apps.infra.connect import check_connection

    r = check_connection("127.0.0.1", 1, "root")
    assert not r["ok"] and [c["label"] for c in r["checks"]] == ["SSH port reachable"]


def test_connection_check_installs_the_key_with_a_password_and_probes(monkeypatch):
    from apps.infra import connect

    sock = type("Sock", (), {"close": lambda self: None})
    monkeypatch.setattr(connect.socket, "create_connection", lambda *a, **kw: sock())
    installed = []
    monkeypatch.setattr(connect, "_install_key", lambda host, port, user, pw: installed.append((host, port, user, pw)))

    class Client:
        def close(self):
            pass

    monkeypatch.setattr(connect, "_client", lambda host, port, user, password: Client())
    monkeypatch.setattr(connect, "_run", lambda client, cmd: "os=debian 12\nuid=1000\nsudo=yes\npython=yes\n")
    r = connect.check_connection("10.0.60.20", 22, "debian", "s3cret")
    assert r["ok"], r
    assert installed == [("10.0.60.20", 22, "debian", "s3cret")]
    assert [c["label"] for c in r["checks"]][1] == "Password login, platform key installed"

    monkeypatch.setattr(connect, "_run", lambda client, cmd: "os=centos 7\nuid=1000\nsudo=no\npython=no\n")
    bad = {c["label"]: c for c in connect.check_connection("10.0.60.20", 22, "debian")["checks"]}
    assert not bad["Supported system"]["ok"] and not bad["Admin rights"]["ok"] and not bad["python3 installed"]["ok"]


def test_connection_endpoint_never_logs_the_password(api, monkeypatch):
    from apps.core.models import AuditLog
    from apps.infra import connect

    calls = []
    ok = [{"label": "x", "ok": True, "value": ""}]
    monkeypatch.setattr(connect, "install_key_checks", lambda *a: calls.append(("install", *a)) or list(ok))
    monkeypatch.setattr(connect, "probe_checks", lambda *a, **kw: calls.append(("probe", *a)) or list(ok))
    r = api.post("/api/servers/test_connection/", {"host": "10.0.60.20", "port": 2222, "user": "debian",
                                                   "password": "s3cret"}, format="json")  # fmt: skip
    assert r.status_code == 200 and r.json()["ok"] and len(r.json()["checks"]) == 2
    # The password stays in the web app; the worker (key login) never gets it.
    assert calls == [("install", "10.0.60.20", 2222, "debian", "s3cret"), ("probe", "10.0.60.20", 2222, "debian")]
    assert "s3cret" not in str(list(AuditLog.objects.values_list("details", flat=True)))
    bad = api.post("/api/servers/test_connection/", {"host": "x", "user": "bad user"}, format="json")
    assert bad.status_code == 400


def test_removing_servers_cleans_up_everywhere(api, own, fakes, monkeypatch):
    from apps.core.models import AuditLog
    from apps.dns.adapters import FakeDns
    from apps.dns.models import DnsProvider
    from apps.infra import adapters as infra_adapters
    from apps.infra import security

    cf = DnsProvider.objects.create(name="cf", api_type="fake")
    FakeDns.tunnels["pbnify-lxc-t"] = {"id": "tun-9", "ingress": []}
    scripts = []
    monkeypatch.setattr(security, "_ssh_root", lambda server, script: scripts.append(script) or "released\n")
    lxc = Server.objects.create(provider=own, name="lxc-t", ssh_host="10.0.60.20", ingress="cloudflare_tunnel",
                                tunnel_provider=cf, tunnel_id="tun-9", status="active")  # fmt: skip
    r = api.delete(f"/api/servers/{lxc.pk}/?confirm=lxc-t").json()
    assert r["platform_access_removed"] and r["tunnel_deleted"] == "tun-9" and "pbnify-lxc-t" not in FakeDns.tunnels
    assert (
        "/pbnify-deploy/d" in scripts[0] and "/pbonica-deploy/d" in scripts[0] and "cloudflared" in scripts[0]
    )  # no way back in
    assert AuditLog.objects.filter(kind="server_delete", details__server="lxc-t").exists()

    vultr = HostingProvider.objects.create(name="v", api_type="vultr")
    vps = Server.objects.create(provider=vultr, name="v1", provider_server_id="abc", status="active")
    destroyed = []
    monkeypatch.setattr(infra_adapters.VultrHosting, "delete_server", lambda self, sid: destroyed.append(sid))
    assert api.delete(f"/api/servers/{vps.pk}/?confirm=v1").json()["destroyed_at_provider"] == "abc"
    assert destroyed == ["abc"]

    def refused(self, sid):
        raise RuntimeError("Vultr API: 503")

    vps2 = Server.objects.create(provider=vultr, name="v2", provider_server_id="def", status="active")
    monkeypatch.setattr(infra_adapters.VultrHosting, "delete_server", refused)
    r = api.delete(f"/api/servers/{vps2.pk}/?confirm=v2")
    assert r.status_code == 502 and Server.objects.filter(pk=vps2.pk).exists()  # still listed: retry


def test_ssh_deploy_sends_whole_files(own, monkeypatch, tmp_path):
    server = Server.objects.create(provider=own, name="n1", ipv4="203.0.113.9", status="active")
    deployer = SshDeployer(server)
    ran = []
    monkeypatch.setattr(deployer, "_run", lambda cmd, input_text=None, timeout=600: ran.append(cmd) or "")
    deployer.upload("glow.test", "r1", tmp_path)
    rsync = next(c for c in ran if c[0] == "rsync")
    assert "--whole-file" in rsync and "--link-dest=../../current/" in rsync


@pytest.mark.parametrize("field,value", [
    ("ssh_user", "-oProxyCommand=x"), ("ssh_user", "{{ x }}"), ("ssh_host", "-ox"), ("ssh_host", "a b"),
    ("ssh_host", "{{ x }}"), ("name", "-x"), ("name", "{{ x }}"),
])  # fmt: skip
def test_ssh_values_are_plain_names(api, own, field, value):
    data = {"provider": own.pk, "name": "lxc-ok", "ipv4": "195.114.97.109", field: value}
    assert api.post("/api/servers/", data, format="json").status_code == 400
    if field != "name":
        check = {"host": "10.0.0.1", "user": "root", field.removeprefix("ssh_"): value}
        assert api.post("/api/servers/test_connection/", check, format="json").status_code == 400


def test_servers_list_in_one_page_and_by_provider(api, own, fakes):
    for i in range(60):
        Server.objects.create(provider=own if i % 2 else fakes["hosting"], name=f"n{i:02d}", ipv4=f"203.0.113.{i}")
    assert len(api.get("/api/servers/").json()["results"]) == 50, "the default page"
    every = api.get("/api/servers/?page_size=500").json()
    assert every["count"] == 60 and len(every["results"]) == 60
    mine = api.get(f"/api/servers/?provider={own.pk}&page_size=500").json()["results"]
    assert len(mine) == 30 and {s["provider"] for s in mine} == {own.pk}
