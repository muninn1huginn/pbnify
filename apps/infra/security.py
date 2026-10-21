"""Security audit of a server, independent of the Ansible role that set it up.

The platform logs in and asks the system itself (nft, systemctl, sshd -T, fail2ban-client) instead of
trusting that the playbook did its job. A server that fails the audit stays out of placement.
"""

import subprocess

from django.utils import timezone

from apps.core.ssh import explain, openssh_options

PROBE = r"""
echo "nft_drop=$(nft list chain inet filter input 2>/dev/null | grep -c 'policy drop')"
echo "nft_enabled=$(systemctl is-enabled nftables 2>/dev/null)"
echo "f2b_active=$(systemctl is-active fail2ban 2>/dev/null)"
echo "f2b_sshd=$(fail2ban-client status sshd >/dev/null 2>&1 && echo yes || echo no)"
echo "ssh_password=$(sshd -T 2>/dev/null | awk '/^passwordauthentication /{print $2}')"
echo "ssh_kbd=$(sshd -T 2>/dev/null | awk '/^kbdinteractiveauthentication /{print $2}')"
echo "ssh_root=$(sshd -T 2>/dev/null | awk '/^permitrootlogin /{print $2}')"
echo "updates_enabled=$(systemctl is-enabled unattended-upgrades 2>/dev/null)"
echo "updates_periodic=$(apt-config dump 2>/dev/null | grep -c 'APT::Periodic::Unattended-Upgrade "1"')"
echo "cloudflared=$(systemctl is-active cloudflared 2>/dev/null)"
keys=$(cat /root/.ssh/authorized_keys /home/*/.ssh/authorized_keys 2>/dev/null)
echo "key_unrestricted=$(echo "$keys" | grep -E 'pbnify-(deploy|admin)|pbonica-deploy' | grep -vc '^from=')"
echo "listening=$(ss -Hltn 2>/dev/null | awk '{n=split($4,a,":"); print a[n]}' | sort -un | paste -sd, -)"
"""

# key -> (label, test on the probed value, hint when it fails)
CHECKS = {
    "nft_drop": ("Firewall drops unsolicited traffic", lambda v: v not in ("", "0"),
                 "nftables input chain is missing or not 'policy drop'"),
    "nft_enabled": ("Firewall starts on boot", lambda v: v == "enabled", "systemctl enable nftables"),
    "f2b_active": ("fail2ban running", lambda v: v == "active", "fail2ban service is not active"),
    "f2b_sshd": ("fail2ban guards SSH", lambda v: v == "yes", "the sshd jail is not running"),
    "ssh_password": ("SSH passwords off", lambda v: v == "no", "PasswordAuthentication must be no"),
    "ssh_kbd": ("SSH keyboard-interactive off", lambda v: v == "no", "KbdInteractiveAuthentication must be no"),
    "ssh_root": ("Root logs in with keys only", lambda v: v in ("prohibit-password", "without-password", "no"),
                 "PermitRootLogin must be prohibit-password"),
    "updates_enabled": ("Security updates installed automatically", lambda v: v == "enabled",
                        "unattended-upgrades is not enabled"),
    "updates_periodic": ("Daily update schedule", lambda v: v not in ("", "0"),
                         "APT::Periodic::Unattended-Upgrade is not 1"),
    "key_unrestricted": ("Platform key works only from the platform", lambda v: v == "0",
                         "authorized_keys has the platform key without from=: re-apply the setup"),
}  # fmt: skip


TUNNEL_CHECKS = {
    "cloudflared": ("Cloudflare Tunnel connector running", lambda v: v == "active",
                    "cloudflared service is not active"),
}  # fmt: skip


def parse(output: str, *, tunnel: bool = False) -> dict:
    values = dict(line.split("=", 1) for line in output.splitlines() if "=" in line)
    checks = []
    for key, (label, test, hint) in (CHECKS | (TUNNEL_CHECKS if tunnel else {})).items():
        value = values.get(key, "").strip()
        ok = test(value)
        checks.append({"key": key, "label": label, "ok": ok, "value": value, **({} if ok else {"hint": hint})})
    return {
        "checked_at": timezone.now().isoformat(),
        "ok": all(c["ok"] for c in checks),
        "checks": checks,
        "listening_ports": [p for p in values.get("listening", "").split(",") if p],
    }


def _ssh_root(server, script: str) -> str:
    shell = "sh -s" if server.ssh_user == "root" else "sudo -n sh -s"
    from .services import admin_identities

    keys = [arg for key in admin_identities() for arg in ("-i", key)]
    cmd = ["ssh", "-o", "BatchMode=yes", *openssh_options(), "-o", "ConnectTimeout=20",
           "-p", str(server.ssh_port), *keys, f"{server.ssh_user}@{server.ssh_address}", shell]  # fmt: skip
    proc = subprocess.run(cmd, input=script, capture_output=True, text=True, timeout=120)
    if proc.returncode != 0 and not proc.stdout:
        raise RuntimeError(explain(proc.stderr, f"{server.ssh_user}@{server.ssh_address}"))
    return proc.stdout


def audit(server) -> dict:
    """Probe the server, store the result on it and return it."""
    if server.provider.is_fake:
        result = {"checked_at": timezone.now().isoformat(), "ok": True, "checks": [], "fake": True}
    else:
        try:
            result = parse(_ssh_root(server, PROBE), tunnel=server.uses_tunnel)
        except (RuntimeError, subprocess.TimeoutExpired, OSError) as exc:
            result = {"checked_at": timezone.now().isoformat(), "ok": False, "checks": [], "error": str(exc)[:300]}
    server.security = result
    server.save(update_fields=["security", "updated_at"])
    return result


def failures(result: dict) -> str:
    if result.get("error"):
        return result["error"]
    return "; ".join(
        f"{c['label']}: {c['hint']} (got {c['value'] or 'nothing'})" for c in result["checks"] if not c["ok"]
    )
