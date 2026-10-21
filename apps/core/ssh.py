"""How the platform trusts servers' SSH host keys: one known_hosts for every connection it makes.

ssh and rsync (deploys, audits), Ansible (setup) and paramiko (connection tests, the file manager) all read and
write SSH_KNOWN_HOSTS, kept on the data volume so it outlives container rebuilds, and all follow OpenSSH's
StrictHostKeyChecking=accept-new: a server seen for the first time is trusted and remembered; one that later
presents another key is refused. Without the shared, persistent file every rebuild (and every worker) would
trust first contact again, and a server could be impersonated at that moment unnoticed.
"""

import shlex
import subprocess
from pathlib import Path

import paramiko
from django.conf import settings


def known_hosts() -> Path:
    path = Path(settings.SSH_KNOWN_HOSTS)
    path.parent.mkdir(mode=0o700, parents=True, exist_ok=True)
    return path


def openssh_options() -> list[str]:
    """Options for ssh (and rsync -e ssh) that use the platform's known_hosts."""
    return ["-o", "StrictHostKeyChecking=accept-new", "-o", f"UserKnownHostsFile={known_hosts()}"]


def openssh_args() -> str:
    """The same as one string (ANSIBLE_SSH_COMMON_ARGS)."""
    return shlex.join(openssh_options())


class AcceptNewHostKey(paramiko.MissingHostKeyPolicy):
    """paramiko's accept-new: a host seen for the first time is trusted and saved to the platform's known_hosts;
    a changed key still fails, as paramiko raises BadHostKeyException before asking a policy."""

    def missing_host_key(self, client, hostname, key):
        client.get_host_keys().add(hostname, key.get_name(), key)
        path = known_hosts()
        try:
            # re-read first: another worker may have added hosts since this client loaded the file
            stored = paramiko.HostKeys(str(path)) if path.exists() else paramiko.HostKeys()
            stored.add(hostname, key.get_name(), key)
            stored.save(str(path))
        except OSError:
            pass  # trusted for this connection; recorded on the next one


def paramiko_client() -> paramiko.SSHClient:
    client = paramiko.SSHClient()
    path = known_hosts()
    if path.exists():
        client.load_host_keys(str(path))
    client.set_missing_host_key_policy(AcceptNewHostKey())
    return client


def forget(address: str, port: int = 22) -> None:
    """Drop a removed server's host key, so a new machine on the same address is trusted on first contact again."""
    host = address if port == 22 else f"[{address}]:{port}"
    subprocess.run(["ssh-keygen", "-R", host, "-f", str(known_hosts())], capture_output=True, check=False)
