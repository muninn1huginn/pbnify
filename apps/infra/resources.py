"""Resource snapshot of a server: disk, memory, load, uptime, services, size of the sites directory.

Collected the way the security audit is (apps.infra.security): the provisioning worker logs in with the admin
key and runs read-only commands; the web app never holds the key. The last snapshot is kept on the server.
"""

import shlex
import subprocess
from concurrent.futures import ThreadPoolExecutor

from django.conf import settings
from django.utils import timezone

from .security import _ssh_root

DISK_WARN_PCT = 85
RAM_WARN_PCT = 90

PROBE = r"""
sites={sites}
echo "disk_root=$(df -PB1 / 2>/dev/null | awk 'NR==2{{print $2" "$3" "$4}}')"
echo "disk_sites=$(df -PB1 "$sites" 2>/dev/null | awk 'NR==2{{print $2" "$3" "$4" "$6}}')"
echo "sites_bytes=$(du -sb "$sites" 2>/dev/null | cut -f1)"
echo "mem=$(awk '/^MemTotal:/{{t=$2}} /^MemAvailable:/{{a=$2}} END{{print t" "a}}' /proc/meminfo)"
echo "load=$(cut -d' ' -f1-3 /proc/loadavg)"
echo "cpus=$(nproc 2>/dev/null)"
echo "uptime=$(cut -d' ' -f1 /proc/uptime)"
virt=$(systemd-detect-virt -c 2>/dev/null); echo "virt=$virt"
if [ -n "$virt" ] && [ "$virt" != none ] && [ -r /sys/fs/cgroup/cpu.stat ]; then  # a second, in a container only
  t1=$(date +%s%N); u1=$(awk '/^usage_usec/{{print $2}}' /sys/fs/cgroup/cpu.stat); sleep 1
  t2=$(date +%s%N); u2=$(awk '/^usage_usec/{{print $2}}' /sys/fs/cgroup/cpu.stat)
  echo "cg_cpu=$u1 $u2 $t1 $t2"
  echo "cg_max=$(cat /sys/fs/cgroup/cpu.max 2>/dev/null)"
fi
echo "caddy=$(systemctl is-active caddy 2>/dev/null)"
echo "cloudflared=$(systemctl is-active cloudflared 2>/dev/null)"
"""


def _ints(value: str) -> list[int]:
    try:
        return [int(float(x)) for x in value.split()[:3]]
    except ValueError:
        return []


def _disk(value: str) -> dict | None:
    nums = _ints(value)
    if len(nums) < 3 or not nums[0]:
        return None
    total, used, free = nums
    out = {"total": total, "used": used, "free": free, "pct": round(used / total * 100, 1)}
    if len(value.split()) > 3:
        out["mount"] = value.split()[3]
    return out


def _container_cpu_pct(values: dict, cpus: int) -> float | None:
    """The container's CPU use over the probe's second, as a share of what it may use (cpu.max, else its CPUs)."""
    try:
        u1, u2, t1, t2 = (int(x) for x in values.get("cg_cpu", "").split())
    except ValueError:
        return None
    quota, _, period = values.get("cg_max", "").partition(" ")
    limit = int(quota) / int(period) if quota.isdigit() and period.strip().isdigit() else cpus
    if not limit or t2 <= t1:
        return None
    return round((u2 - u1) / ((t2 - t1) / 1000) / limit * 100, 1)


def parse(output: str, *, tunnel: bool = False) -> dict:
    values = {k: v.strip() for k, v in (line.split("=", 1) for line in output.splitlines() if "=" in line)}
    result: dict = {"collected_at": timezone.now().isoformat()}
    result["disk"] = _disk(values.get("disk_root", ""))
    result["sites_disk"] = _disk(values.get("disk_sites", ""))
    result["sites_bytes"] = int(values["sites_bytes"]) if values.get("sites_bytes", "").isdigit() else None
    mem = _ints(values.get("mem", ""))
    if len(mem) == 2 and mem[0]:
        total, available = mem[0] * 1024, mem[1] * 1024
        result["memory"] = {"total": total, "available": available, "pct": round((1 - available / total) * 100, 1)}
    else:
        result["memory"] = None
    try:
        load = [float(x) for x in values.get("load", "").split()]
        cpus = int(values.get("cpus") or 0)
        result["load"] = {"1m": load[0], "5m": load[1], "15m": load[2], "cpus": cpus,
                          "pct": round(load[0] / cpus * 100, 1) if cpus else None}  # fmt: skip
    except (ValueError, IndexError):
        result["load"] = None
    if result["load"] and values.get("virt", "none") not in ("", "none"):
        # A container (LXC) without lxcfs sees the host's /proc/loadavg: its own CPU comes from its cgroup instead
        result["load"]["host"] = True
        result["load"]["pct"] = _container_cpu_pct(values, result["load"]["cpus"])
    try:
        result["uptime_s"] = int(float(values.get("uptime", "")))
    except ValueError:
        result["uptime_s"] = None
    services = {"caddy": values.get("caddy") or "unknown"}
    if tunnel:
        services["cloudflared"] = values.get("cloudflared") or "unknown"
    result["services"] = services
    warnings = []
    if result["disk"] and result["disk"]["pct"] >= DISK_WARN_PCT:
        warnings.append(f"Disk {result['disk']['pct']:.0f}% full")
    sites_disk = result["sites_disk"]
    if sites_disk and sites_disk.get("mount") != "/" and sites_disk["pct"] >= DISK_WARN_PCT:  # a disk of its own
        warnings.append(f"Sites disk ({sites_disk['mount']}) {sites_disk['pct']:.0f}% full")
    if result["memory"] and result["memory"]["pct"] >= RAM_WARN_PCT:
        warnings.append(f"Memory {result['memory']['pct']:.0f}% used")
    warnings += [f"{name} is {state}" for name, state in services.items() if state != "active"]
    if result["disk"] is None:
        warnings.append("Disk usage could not be read")
    result["warnings"] = warnings
    result["ok"] = not warnings
    return result


def _run_local(script: str) -> str:
    """Fake servers: the same probe on this machine, over the server's local deploy directory."""
    return subprocess.run(["sh", "-s"], input=script, capture_output=True, text=True, timeout=60).stdout


def snapshot(server) -> dict:
    """The server's resources, read over SSH (or on this machine for a fake server). No database access, so many
    can run in threads at once (collect_many)."""
    if server.provider.is_fake:
        sites = settings.LOCAL_DEPLOY_ROOT / server.name / "sites"
        result = parse(_run_local(PROBE.format(sites=shlex.quote(str(sites)))))
        result["services"] = {}
        result["warnings"] = [w for w in result["warnings"] if "caddy" not in w]
        result["ok"] = not result["warnings"]
        result["fake"] = True
        return result
    script = PROBE.format(sites=shlex.quote(settings.DEPLOY_REMOTE_ROOT))
    try:
        return parse(_ssh_root(server, script), tunnel=server.uses_tunnel)
    except (RuntimeError, subprocess.TimeoutExpired, OSError) as exc:
        return {"collected_at": timezone.now().isoformat(), "ok": False, "error": str(exc)[:300],
                "warnings": [f"Could not collect: {exc}"[:300]]}  # fmt: skip


def collect(server) -> dict:
    """Probe the server, keep the snapshot on it and return it."""
    return collect_many([server])[server.pk]


def collect_many(servers) -> dict[int, dict]:
    """Snapshots of many servers, COLLECT_CONCURRENCY read at once; each kept on its server."""
    servers = list(servers)
    with ThreadPoolExecutor(max_workers=max(1, settings.COLLECT_CONCURRENCY)) as pool:
        results = dict(zip((s.pk for s in servers), pool.map(snapshot, servers), strict=True))
    for server in servers:
        server.resources = results[server.pk]
        server.save(update_fields=["resources", "updated_at"])
        _notify(server, results[server.pk])
    return results


def _notify(server, result: dict) -> None:
    """Short of disk or memory, a service down or unreadable: one incident per server until a snapshot is clean."""
    from apps.notifications.events import emit, resolve

    if result.get("ok"):
        resolve("monitoring.server_resources", obj=server)
    else:
        emit("monitoring.server_resources", obj=server, title=f"Server {server.name}: resources need attention",
             message="; ".join(result.get("warnings") or [])[:1000])  # fmt: skip
