"""One known_hosts for every SSH connection the platform makes, kept on the data volume (apps.core.ssh)."""

from pathlib import Path

import paramiko
import pytest

from apps.core import ssh

pytestmark = pytest.mark.django_db


def test_every_connection_uses_the_platform_known_hosts(settings, fakes, monkeypatch):
    from apps.deploy.deployers import SshDeployer
    from apps.infra import security, services
    from apps.infra.models import HostingProvider, Server

    known = f"UserKnownHostsFile={settings.SSH_KNOWN_HOSTS}"
    own = HostingProvider.objects.create(name="own", api_type="manual")
    server = Server.objects.create(provider=own, name="n", ssh_host="203.0.113.7", status=Server.Status.ACTIVE)
    assert known in SshDeployer(server).ssh_opts and "StrictHostKeyChecking=accept-new" in SshDeployer(server).ssh_opts

    seen = {}
    real_run = __import__("subprocess").run

    def capture(cmd, **kw):
        if cmd[0] not in ("ssh",) and not cmd[0].endswith("ansible-playbook"):
            return real_run(cmd, **kw)  # e.g. ssh-keygen making the platform's keys
        seen.update(cmd=cmd, env=kw.get("env"))
        raise RuntimeError("stop")

    monkeypatch.setattr(security.subprocess, "run", capture)
    with pytest.raises(RuntimeError):
        security._ssh_root(server, "true")
    assert known in seen["cmd"]
    seen.clear()
    monkeypatch.setattr(services.subprocess, "run", capture)
    with pytest.raises(RuntimeError):
        services.run_ansible([server])
    assert known in seen["env"]["ANSIBLE_SSH_COMMON_ARGS"]
    assert Path(settings.SSH_KNOWN_HOSTS).parent.is_dir(), "the store's directory is made on first use"


def test_first_contact_is_remembered_and_a_changed_key_is_not_trusted(settings):
    key1 = paramiko.RSAKey.generate(1024)
    key2 = paramiko.RSAKey.generate(1024)
    client = ssh.paramiko_client()
    policy = client._policy
    policy.missing_host_key(client, "203.0.113.7", key1)
    policy.missing_host_key(ssh.paramiko_client(), "[203.0.113.8]:2222", key2)  # another worker, another host
    stored = paramiko.HostKeys(settings.SSH_KNOWN_HOSTS)
    assert stored.check("203.0.113.7", key1) and stored.check("[203.0.113.8]:2222", key2), "neither write lost"
    fresh = ssh.paramiko_client()  # e.g. after a container rebuild: the file is what remains
    assert fresh.get_host_keys().check("203.0.113.7", key1)
    assert not fresh.get_host_keys().check("203.0.113.7", key2), "another key for a known host does not match"


def test_forgetting_a_removed_server_trusts_a_new_machine_on_its_address(settings):
    key = paramiko.RSAKey.generate(1024)
    client = ssh.paramiko_client()
    client._policy.missing_host_key(client, "203.0.113.7", key)
    client._policy.missing_host_key(client, "[203.0.113.7]:2222", key)
    ssh.forget("203.0.113.7")
    stored = paramiko.HostKeys(settings.SSH_KNOWN_HOSTS)
    assert stored.lookup("203.0.113.7") is None
    assert stored.lookup("[203.0.113.7]:2222") is not None, "only that address and port"


def test_ssh_failures_read_as_what_to_do():
    assert "run Prepare" in ssh.explain("root@10.0.60.20: Permission denied (publickey).", "root@10.0.60.20")
    assert "reinstalled" in ssh.explain("@@@ WARNING: REMOTE HOST IDENTIFICATION HAS CHANGED! @@@", "root@h")
    assert ssh.explain("ssh: connect to host h port 22: Connection timed out", "root@h") == (
        "root@h does not answer on its SSH port"
    )
    noisy = "Warning: Permanently added 'h' (ED25519) to the list of known hosts.\nsomething odd"
    assert ssh.explain(noisy, "root@h") == "something odd"
