"""Check that the platform can manage a server before it is added, and install its key with a one-time password.

The password is only used for this one login and is never stored or logged. Afterwards everything (Ansible,
audits, deploys) logs in with the platform's key.
"""

import shlex
import socket

import paramiko
from django.conf import settings

from .services import ensure_deploy_key

SUPPORTED_OS = {"debian": 12, "ubuntu": 24}

PROBE = r"""
. /etc/os-release 2>/dev/null; echo "os=$ID $VERSION_ID"
echo "uid=$(id -u)"
echo "sudo=$(sudo -n true 2>/dev/null && echo yes || echo no)"
echo "python=$(command -v python3 >/dev/null && echo yes || echo no)"
"""


def _client(host: str, port: int, user: str, password: str | None) -> paramiko.SSHClient:
    client = paramiko.SSHClient()
    client.set_missing_host_key_policy(paramiko.AutoAddPolicy())  # same trust-on-first-use as accept-new
    kwargs = {"hostname": host, "port": port, "username": user, "timeout": 15, "banner_timeout": 15,
              "auth_timeout": 15}  # fmt: skip
    if password:
        client.connect(**kwargs, password=password, look_for_keys=False, allow_agent=False)
    else:
        client.connect(**kwargs, key_filename=settings.DEPLOY_SSH_KEY_PATH, look_for_keys=False, allow_agent=False)
    return client


def _run(client: paramiko.SSHClient, cmd: str) -> str:
    _, stdout, _ = client.exec_command(cmd, timeout=30)
    return stdout.read().decode(errors="replace")


def _install_key(host: str, port: int, user: str, password: str) -> None:
    key = shlex.quote(ensure_deploy_key())
    client = _client(host, port, user, password)
    try:
        _run(client, "umask 077; mkdir -p ~/.ssh && touch ~/.ssh/authorized_keys && "
                     f"(grep -qxF {key} ~/.ssh/authorized_keys || echo {key} >> ~/.ssh/authorized_keys)")  # fmt: skip
    finally:
        client.close()


def _os_ok(os: str) -> bool:
    name, _, version = os.partition(" ")
    try:
        return name in SUPPORTED_OS and int(version.split(".")[0]) >= SUPPORTED_OS[name]
    except ValueError:
        return False


def check_connection(host: str, port: int = 22, user: str = "root", password: str | None = None) -> dict:
    """Log in, optionally installing the key first, and report what setup needs. ok means setup can start."""
    checks = []

    def add(label: str, ok: bool, value: str = "", hint: str = "") -> None:
        checks.append({"label": label, "ok": ok, "value": value, **({} if ok else {"hint": hint})})

    def result() -> dict:
        return {"ok": bool(checks) and all(c["ok"] for c in checks), "checks": checks}

    try:
        socket.create_connection((host, port), timeout=5).close()
    except OSError as exc:
        add("SSH port reachable", False, f"{host}:{port}", f"Nothing answers on {host}:{port} ({exc.strerror or exc})")
        return result()
    add("SSH port reachable", True, f"{host}:{port}")

    if password:
        try:
            _install_key(host, port, user, password)
        except paramiko.AuthenticationException:
            add("Password login", False, user, "Wrong password, or sshd does not allow password login for this user "
                "(for root: PermitRootLogin must be yes)")  # fmt: skip
            return result()
        except (paramiko.SSHException, OSError) as exc:
            add("Password login", False, user, str(exc)[:200])
            return result()
        add("Password login, platform key installed", True, user)

    try:
        client = _client(host, port, user, None)
    except paramiko.AuthenticationException:
        add("Key login", False, user, "The platform key is not in this user's ~/.ssh/authorized_keys: add it, "
            "or enter the password once to install it")  # fmt: skip
        return result()
    except (paramiko.SSHException, OSError) as exc:
        add("Key login", False, user, str(exc)[:200])
        return result()
    try:
        values = dict(line.split("=", 1) for line in _run(client, PROBE).splitlines() if "=" in line)
    finally:
        client.close()
    add("Key login", True, user)
    os = values.get("os", "").strip()
    add("Supported system", _os_ok(os), os or "unknown", "Setup is tested on Debian 12+ and Ubuntu 24.04+")
    root = values.get("uid") == "0"
    add("Admin rights", root or values.get("sudo") == "yes", "root" if root else f"sudo: {values.get('sudo', '?')}",
        "Log in as root, or give this user passwordless sudo (NOPASSWD)")  # fmt: skip
    add("python3 installed", values.get("python") == "yes", "", "Setup runs Ansible: apt install python3")
    return result()
