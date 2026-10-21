"""Check that the platform can manage a server before it is added, and install its key with a one-time password.

The password is only used for this one login and is never stored or logged. Afterwards everything (Ansible,
audits, deploys) logs in with the platform's key.
"""

import shlex
import socket

import paramiko

from apps.core.ssh import paramiko_client

from .services import admin_identities, ensure_admin_key

SUPPORTED_OS = {"debian": 12, "ubuntu": 24}
CHANGED_HOST_KEY = ("The server presents another host key than the platform recorded for this address. If the machine "
                    "was reinstalled, delete the old server on the platform first; otherwise something stands in "
                    "between: do not go on")  # fmt: skip

PROBE = r"""
. /etc/os-release 2>/dev/null; echo "os=$ID $VERSION_ID"
echo "uid=$(id -u)"
echo "sudo=$(sudo -n true 2>/dev/null && echo yes || echo no)"
echo "python=$(command -v python3 >/dev/null && echo yes || echo no)"
"""


def _client(host: str, port: int, user: str, password: str | None) -> paramiko.SSHClient:
    client = paramiko_client()  # the platform's known_hosts: a server keeps the host key it showed first
    kwargs = {"hostname": host, "port": port, "username": user, "timeout": 15, "banner_timeout": 15,
              "auth_timeout": 15}  # fmt: skip
    if password:
        client.connect(**kwargs, password=password, look_for_keys=False, allow_agent=False)
    else:
        client.connect(**kwargs, key_filename=admin_identities(), look_for_keys=False, allow_agent=False)
    return client


def _run(client: paramiko.SSHClient, cmd: str) -> str:
    _, stdout, _ = client.exec_command(cmd, timeout=30)
    return stdout.read().decode(errors="replace")


def _install_key(host: str, port: int, user: str, password: str) -> None:
    key = shlex.quote(ensure_admin_key())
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


def _add(checks: list, label: str, ok: bool, value: str = "", hint: str = "") -> None:
    checks.append({"label": label, "ok": ok, "value": value, **({} if ok else {"hint": hint})})


def result(checks: list) -> dict:
    return {"ok": bool(checks) and all(c["ok"] for c in checks), "checks": checks}


def _port_check(host: str, port: int) -> dict:
    checks: list = []
    try:
        socket.create_connection((host, port), timeout=5).close()
    except OSError as exc:
        _add(
            checks,
            "SSH port reachable",
            False,
            f"{host}:{port}",
            f"Nothing answers on {host}:{port} ({exc.strerror or exc})",
        )
        return checks[0]
    _add(checks, "SSH port reachable", True, f"{host}:{port}")
    return checks[0]


def install_key_checks(host: str, port: int, user: str, password: str) -> list:
    """The web app's half: log in with the password once and install the public admin key (no private key needed)."""
    checks = [_port_check(host, port)]
    if not checks[0]["ok"]:
        return checks
    try:
        _install_key(host, port, user, password)
    except paramiko.AuthenticationException:
        _add(checks, "Password login", False, user, "Wrong password, or sshd does not allow password login for this "
             "user (for root: PermitRootLogin must be yes)")  # fmt: skip
        return checks
    except paramiko.BadHostKeyException:
        _add(checks, "Password login", False, user, CHANGED_HOST_KEY)
        return checks
    except (paramiko.SSHException, OSError) as exc:
        _add(checks, "Password login", False, user, str(exc)[:200])
        return checks
    _add(checks, "Password login, platform key installed", True, user)
    return checks


def probe_checks(host: str, port: int, user: str, port_checked: bool = False) -> list:
    """The provisioning worker's half: log in with the admin key and see what setup needs."""
    checks = [] if port_checked else [_port_check(host, port)]
    if checks and not checks[0]["ok"]:
        return checks
    try:
        client = _client(host, port, user, None)
    except paramiko.AuthenticationException:
        _add(checks, "Key login", False, user, "The platform key is not in this user's ~/.ssh/authorized_keys: add "
             "it, or enter the password once to install it")  # fmt: skip
        return checks
    except paramiko.BadHostKeyException:
        _add(checks, "Key login", False, user, CHANGED_HOST_KEY)
        return checks
    except (paramiko.SSHException, OSError) as exc:
        _add(checks, "Key login", False, user, str(exc)[:200])
        return checks
    try:
        values = dict(line.split("=", 1) for line in _run(client, PROBE).splitlines() if "=" in line)
    finally:
        client.close()
    _add(checks, "Key login", True, user)
    os = values.get("os", "").strip()
    _add(checks, "Supported system", _os_ok(os), os or "unknown", "Setup is tested on Debian 12+ and Ubuntu 24.04+")
    root = values.get("uid") == "0"
    _add(checks, "Admin rights", root or values.get("sudo") == "yes",
         "root" if root else f"sudo: {values.get('sudo', '?')}",
         "Log in as root, or give this user passwordless sudo (NOPASSWD)")  # fmt: skip
    _add(checks, "python3 installed", values.get("python") == "yes", "", "Setup runs Ansible: apt install python3")
    return checks


def check_connection(host: str, port: int = 22, user: str = "root", password: str | None = None) -> dict:
    """Log in, optionally installing the key first, and report what setup needs. ok means setup can start.

    Both halves in one process; the API runs the key half on the provisioning worker (see test_connection)."""
    checks = install_key_checks(host, port, user, password) if password else []
    if checks and not result(checks)["ok"]:
        return result(checks)
    return result(checks + probe_checks(host, port, user, port_checked=bool(password)))
