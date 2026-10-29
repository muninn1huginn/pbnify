"""Security audit of a server, independent of the Ansible role that set it up.

The platform logs in and asks the system itself (nft, systemctl, sshd -T, fail2ban-client) instead of
trusting that the playbook did its job. A server that fails the audit stays out of placement.
"""

import subprocess
from concurrent.futures import ThreadPoolExecutor

from django.conf import settings
from django.utils import timezone

from apps.core.ssh import explain, openssh_options

PROBE = r"""
sshd_t=$(sshd -T 2>/dev/null)
opt() { echo "$sshd_t" | awk -v k="$1" '$1 == k {print $2}' | sort -u | paste -sd, -; }
input=$(nft list chain inet filter input 2>/dev/null)
echo "nft_drop=$(echo "$input" | grep -c 'policy drop')"
echo "nft_enabled=$(systemctl is-enabled nftables 2>/dev/null)"
ports=$(echo "$input" | grep -oE 'dport (\{ [0-9, ]+ \}|[0-9]+)' | grep -oE '[0-9]+')
echo "fw_ports=$(echo "$ports" | sort -un | paste -sd, -)"
echo "ssh_meter=$(echo "$input" | grep -c '@ssh_meter')"
echo "f2b_active=$(systemctl is-active fail2ban 2>/dev/null)"
echo "f2b_sshd=$(fail2ban-client status sshd >/dev/null 2>&1 && echo yes || echo no)"
echo "ssh_password=$(opt passwordauthentication)"
echo "ssh_kbd=$(opt kbdinteractiveauthentication)"
echo "ssh_root=$(opt permitrootlogin)"
echo "ssh_methods=$(opt authenticationmethods)"
echo "ssh_users=$(opt allowusers)"
forwarding=$( (opt allowtcpforwarding; opt allowstreamlocalforwarding; opt permittunnel) | sort -u)
echo "ssh_forwarding=$(echo "$forwarding" | paste -sd, -)"
crypto=$( (opt kexalgorithms; opt ciphers; opt macs) | tr ',' '\n')
echo "ssh_weak=$(echo "$crypto" | grep -E 'sha1|cbc|md5|3des|arcfour' | paste -sd, -)"
echo "root_password=$(getent shadow root | cut -d: -f2 | cut -c1)"
echo "updates_enabled=$(systemctl is-enabled unattended-upgrades 2>/dev/null)"
echo "updates_periodic=$(apt-config dump 2>/dev/null | grep -c 'APT::Periodic::Unattended-Upgrade "1"')"
echo "updates_vendors=$(apt-config dump 2>/dev/null | grep -cE 'site=(dl\.cloudsmith\.io|pkg\.cloudflare\.com)')"
echo "auto_reboot=$(apt-config dump 2>/dev/null | awk -F'"' '/^Unattended-Upgrade::Automatic-Reboot "/{print $2}')"
f=/var/run/reboot-required
echo "reboot_waits_days=$([ -f $f ] && echo $(( ($(date +%s) - $(stat -c %Y $f)) / 86400 )))"
echo "container=$(systemd-detect-virt -c 2>/dev/null || true)"
echo "time_synced=$(timedatectl show -p NTPSynchronized --value 2>/dev/null)"
echo "journal_capped=$(systemd-analyze cat-config systemd/journald.conf 2>/dev/null | grep -c '^SystemMaxUse=')"
echo "sysctl=$(sysctl -n net.ipv4.tcp_syncookies net.ipv4.conf.all.rp_filter net.ipv4.conf.all.accept_redirects \
  net.ipv4.conf.all.send_redirects net.ipv4.conf.all.accept_source_route net.ipv6.conf.all.accept_redirects \
  net.ipv4.icmp_echo_ignore_broadcasts 2>/dev/null | paste -sd, -)"
echo "caddy_admin=$(ss -Hltn 'sport = :2019' 2>/dev/null | awk '{print $4}' | paste -sd, -)"
# behind only when the nightly upgrade ran after apt learned of the newer Caddy and still left the old one
caddy=$(apt-cache policy caddy 2>/dev/null | awk '/Installed:/{i=$2} /Candidate:/{c=$2} END{print i, c}')
set -- $caddy
list=$(ls -t /var/lib/apt/lists/*cloudsmith*caddy*Packages 2>/dev/null | head -1)
stamp=/var/lib/apt/periodic/unattended-upgrades-stamp
behind=""
[ -n "${1:-}" ] && [ "$1" != "(none)" ] && [ "$1" != "${2:-}" ] && [ -n "$list" ] && [ "$stamp" -nt "$list" ] \
  && behind="$1 < $2"
echo "caddy_behind=$behind"
echo "cloudflared=$(systemctl is-active cloudflared 2>/dev/null)"
keys=$(cat /root/.ssh/authorized_keys /home/*/.ssh/authorized_keys 2>/dev/null)
echo "key_unrestricted=$(echo "$keys" | grep -E 'pbnify-(deploy|admin)|pbonica-deploy' | grep -vc '^from=')"
echo "foreign_keys=$(for f in /root/.ssh/authorized_keys /home/*/.ssh/authorized_keys; do [ -f "$f" ] || continue
  grep -vE '^[[:space:]]*(#|$)|pbnify-(deploy|admin)|pbonica-deploy' "$f" | awk -v u="$(stat -c %U "$f")" '{
    for (i = 1; i <= NF; i++) if ($i ~ /^(ssh-|ecdsa-|sk-)/) {print u, $i, (i + 2 <= NF ? $(i + 2) : "-"); break}
  }'
done | paste -sd';' -)"
echo "listening=$(ss -Hltn 2>/dev/null | awk '{n=split($4,a,":"); print a[n]}' | sort -un | paste -sd, -)"
"""

SYSCTL = "1,1,0,0,0,0,1"  # the role's values, in the probe's order
REBOOT_GRACE_DAYS = 3  # the nightly reboot should have taken a waiting update by then


def _loopback(addresses: str) -> bool:
    return all(a.startswith(("127.", "[::1]")) for a in addresses.split(",") if a)


# key -> (label, test on the probed value, hint when it fails)
CHECKS = {
    "nft_drop": ("Firewall drops unsolicited traffic", lambda v: v not in ("", "0"),
                 "nftables input chain is missing or not 'policy drop'"),
    "nft_enabled": ("Firewall starts on boot", lambda v: v == "enabled", "systemctl enable nftables"),
    "ssh_meter": ("SSH rate-limited per address, the platform always let in", lambda v: v not in ("", "0"),
                  "the firewall has no per-address SSH limit: re-apply the setup"),
    "f2b_active": ("fail2ban running", lambda v: v == "active", "fail2ban service is not active"),
    "f2b_sshd": ("fail2ban guards SSH", lambda v: v == "yes", "the sshd jail is not running"),
    "ssh_password": ("SSH passwords off", lambda v: v == "no", "PasswordAuthentication must be no"),
    "ssh_kbd": ("SSH keyboard-interactive off", lambda v: v == "no", "KbdInteractiveAuthentication must be no"),
    "ssh_root": ("Root logs in with keys only", lambda v: v in ("prohibit-password", "without-password", "no"),
                 "PermitRootLogin must be prohibit-password"),
    "ssh_methods": ("SSH accepts keys only", lambda v: v == "publickey", "AuthenticationMethods must be publickey"),
    "ssh_users": ("SSH open to the platform's users only", lambda v: v != "", "AllowUsers is not set"),
    "ssh_forwarding": ("SSH forwards no ports or tunnels", lambda v: v == "no",
                       "AllowTcpForwarding, AllowStreamLocalForwarding and PermitTunnel must be no"),
    "ssh_weak": ("SSH offers no SHA-1, CBC or MD5", lambda v: v == "", "weak algorithms offered"),
    "root_password": ("Root's password locked", lambda v: v in ("*", "!"), "root has a usable password"),
    "updates_enabled": ("Security updates installed automatically", lambda v: v == "enabled",
                        "unattended-upgrades is not enabled"),
    "updates_periodic": ("Daily update schedule", lambda v: v not in ("", "0"),
                         "APT::Periodic::Unattended-Upgrade is not 1"),
    "updates_vendors": ("Caddy and cloudflared updated automatically", lambda v: v not in ("", "0"),
                        "their repositories are not in Unattended-Upgrade::Origins-Pattern"),
    "auto_reboot": ("Reboots for a waiting update at night", lambda v: v == "true",
                    "Unattended-Upgrade::Automatic-Reboot is not true"),
    "reboot_waits_days": ("No update waiting long for a reboot",
                          lambda v: v == "" or (v.isdigit() and int(v) < REBOOT_GRACE_DAYS),
                          "a kernel or library update has waited days for a reboot: reboot the server"),
    "time_synced": ("Clock synchronised", lambda v: v == "yes", "the clock is not synchronised over NTP"),
    "journal_capped": ("Journal limited in size", lambda v: v not in ("", "0"), "journald has no SystemMaxUse"),
    "caddy_admin": ("Caddy's admin API on localhost only", _loopback, "Caddy's admin API listens beyond localhost"),
    "caddy_behind": ("Caddy is the latest release", lambda v: v == "",
                     "the nightly upgrade left an older Caddy (it serves the sites: its fixes matter): "
                     "apt-get install caddy, and see why unattended-upgrades did not"),
    "key_unrestricted": ("Platform key works only from the platform", lambda v: v == "0",
                         "authorized_keys has the platform key without from=: re-apply the setup"),
}  # fmt: skip

# A virtual machine's own kernel: a container shares the host's and cannot set it
VM_CHECKS = {
    "sysctl": ("Kernel network hardening", lambda v: v == SYSCTL, f"sysctl values must be {SYSCTL}"),
}  # fmt: skip

TUNNEL_CHECKS = {
    "cloudflared": ("Cloudflare Tunnel connector running", lambda v: v == "active",
                    "cloudflared service is not active"),
}  # fmt: skip


def allowed_ports(*, tunnel: bool, ssh_port: int) -> set[str]:
    return {str(ssh_port)} | (set() if tunnel else {"80", "443"})


def parse(output: str, *, tunnel: bool = False, ssh_port: int = 22) -> dict:
    values = dict(line.split("=", 1) for line in output.splitlines() if "=" in line)
    allowed = allowed_ports(tunnel=tunnel, ssh_port=ssh_port)
    fw_ports = [p for p in values.get("fw_ports", "").split(",") if p]
    firewall = {
        "fw_ports": (f"Firewall opens only {', '.join(sorted(allowed, key=int))}",
                     lambda v: bool(fw_ports) and set(fw_ports) <= allowed,
                     f"the firewall lets in other ports (only {', '.join(sorted(allowed, key=int))} expected)"),
    }  # fmt: skip
    container = values.get("container", "").strip() not in ("", "none")
    every = CHECKS | firewall | ({} if container else VM_CHECKS) | (TUNNEL_CHECKS if tunnel else {})
    checks = []
    for key, (label, test, hint) in every.items():
        value = values.get(key, "").strip()
        ok = test(value)
        checks.append({"key": key, "label": label, "ok": ok, "value": value, **({} if ok else {"hint": hint})})
    return {
        "checked_at": timezone.now().isoformat(),
        "ok": all(c["ok"] for c in checks),
        "checks": checks,
        "firewall_ports": fw_ports,
        "listening_ports": [p for p in values.get("listening", "").split(",") if p],
        # keys the platform did not put there (the provider's, a previous owner's): shown, not judged
        "foreign_keys": [k for k in values.get("foreign_keys", "").split(";") if k.strip()],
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


def probe(server) -> dict:
    """The audit's result for the server, read over SSH (nothing stored: safe to run in a thread)."""
    if server.provider.is_fake:
        return {"checked_at": timezone.now().isoformat(), "ok": True, "checks": [], "fake": True}
    try:
        return parse(_ssh_root(server, PROBE), tunnel=server.uses_tunnel, ssh_port=server.ssh_port)
    except (RuntimeError, subprocess.TimeoutExpired, OSError) as exc:
        return {"checked_at": timezone.now().isoformat(), "ok": False, "checks": [], "error": str(exc)[:300]}


def _record(server, result: dict) -> dict:
    server.security = result
    server.save(update_fields=["security", "updated_at"])
    _notify(server, result)
    return result


def audit(server) -> dict:
    """Probe the server, store the result on it and return it."""
    return _record(server, probe(server))


def audit_many(servers) -> dict[int, dict]:
    """Audits of many servers, COLLECT_CONCURRENCY read at once (the daily re-audit: a server that drifted is
    told); each kept on its server."""
    servers = list(servers)
    with ThreadPoolExecutor(max_workers=max(1, settings.COLLECT_CONCURRENCY)) as pool:
        results = dict(zip((s.pk for s in servers), pool.map(probe, servers), strict=True))
    return {s.pk: _record(s, results[s.pk]) for s in servers}


def _notify(server, result: dict) -> None:
    """An active server that fails its audit: one incident until an audit passes. One being set up is its job's."""
    from apps.notifications.events import emit, resolve

    if result["ok"]:
        resolve("monitoring.server_insecure", obj=server)
    elif server.status == server.Status.ACTIVE:
        emit("monitoring.server_insecure", obj=server, title=f"Server {server.name}: security audit fails",
             message=failures(result)[:1000])  # fmt: skip


def failures(result: dict) -> str:
    if result.get("error"):
        return result["error"]
    return "; ".join(
        f"{c['label']}: {c['hint']} (got {c['value'] or 'nothing'})" for c in result["checks"] if not c["ok"]
    )
