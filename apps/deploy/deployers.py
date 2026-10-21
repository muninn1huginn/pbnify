"""Deliver a built release to the site's server, switch `current`, configure Caddy, roll back.

Layout on a node:  <root>/<domain>/releases/<release>/   <root>/<domain>/current -> releases/<release>
Caddy snippets:    /etc/caddy/sites/<domain>.caddy (imported by the main Caddyfile from the Ansible role),
                   <domain>.caddy.prev the one before it (not imported), for a rollback
Access logs:       /var/log/caddy/<domain>.access.log, only on sites with a crawler policy (apps.crawlers)
"""

import base64
import shlex
import shutil
import subprocess
from pathlib import Path

from django.conf import settings

from apps.domains.models import domain_dir, validate_domain_name

from .caddy import caddy_site_config


class DeployError(Exception):
    pass


VALIDATE = "/usr/bin/caddy validate --config /etc/caddy/Caddyfile --adapter caddyfile"
# The snippet arrives on stdin. Exit 3: caddy validate refused it; 4: the reload did. Either way the old one
# is back. Validation runs as the caddy user (sudoers from the Ansible role): it opens the log files Caddy writes.
SAFE_WRITE = (
    'set -u; f={f}; cp -p "$f" "$f.prev" 2>/dev/null; had=$?; '
    'cat > "$f.new" && mv -f "$f.new" "$f" || exit 5; '
    'restore() {{ if [ $had -eq 0 ]; then cp -p "$f.prev" "$f"; else rm -f "$f"; fi; }}; '
    f"if sudo -n -l -u caddy {VALIDATE} >/dev/null 2>&1; then "
    f'if ! out=$(sudo -n -u caddy {VALIDATE} 2>&1); then restore; echo "$out" | tail -n 5 >&2; exit 3; fi; '
    "echo validated; fi; "
    "if ! sudo /usr/bin/systemctl reload caddy; then restore; sudo /usr/bin/systemctl reload caddy; exit 4; fi"
)
RESTORE = (
    'set -u; f={f}; if [ -f "$f.prev" ]; then cp -p "$f.prev" "$f"; echo restored; else rm -f "$f"; fi; '
    "sudo /usr/bin/systemctl reload caddy"
)
LOAD_REPORT = (
    "nproc; cat /proc/loadavg; grep -E '^(MemTotal|MemAvailable):' /proc/meminfo; ps -C caddy -o rss=,pcpu= | head -n 1"
)


def parse_server_load(text: str) -> dict:
    """nproc, /proc/loadavg, MemTotal/MemAvailable (kB) and caddy's RSS (kB) and CPU % → one dict."""
    lines = [line.split() for line in text.splitlines() if line.strip()]
    try:
        cpus = int(lines[0][0])
        load1 = float(lines[1][0])
        mem = {parts[0].rstrip(":"): int(parts[1]) for parts in lines[2:4]}
        result = {"cpus": cpus, "load1": load1, "cpu_pct": round(min(load1 / cpus, 1) * 100, 1),
                  "ram_pct": round((1 - mem["MemAvailable"] / mem["MemTotal"]) * 100, 1)}  # fmt: skip
    except (IndexError, ValueError, KeyError, ZeroDivisionError):
        return {}
    if len(lines) > 4 and len(lines[4]) == 2:
        result["caddy_rss_mb"] = round(int(lines[4][0]) / 1024, 1)
        result["caddy_cpu_pct"] = float(lines[4][1])
    return result


def complete_lines(data: bytes, start: int) -> tuple[str, int]:
    """Whole lines only: a line still being written (or cut by the read limit) is read next time."""
    end = data.rfind(b"\n") + 1
    return data[:end].decode("utf-8", "replace"), start + end


def _local_load_report() -> str:
    proc = subprocess.run(["sh", "-c", LOAD_REPORT], capture_output=True, text=True, timeout=10)
    return proc.stdout


class LocalDeployer:
    """Fake-mode deployer: a directory per fake server under LOCAL_DEPLOY_ROOT."""

    def __init__(self, server):
        self.server = server
        self.node_root = settings.LOCAL_DEPLOY_ROOT / server.name

    def site_root(self, domain: str) -> Path:
        return domain_dir(self.node_root / "sites", domain)

    def upload(self, domain: str, release: str, build_path: Path) -> None:
        dest = self.site_root(domain) / "releases" / release
        if dest.exists():
            shutil.rmtree(dest)
        shutil.copytree(build_path, dest)

    def activate(self, domain: str, release: str) -> None:
        current = self.site_root(domain) / "current"
        tmp = current.with_name("current.tmp")
        tmp.unlink(missing_ok=True)
        tmp.symlink_to(Path("releases") / release)
        tmp.replace(current)  # atomic switch
        self._prune(domain)

    def access_log_path(self, domain: str) -> Path:
        return self.node_root / "logs" / f"{domain}.access.log"

    def configure_web(self, domain: str, *, legacy: bool = False, scripts: bool = True, look=None,
                      access=None) -> dict:  # fmt: skip
        """Same steps as on a node: keep the old snippet, write the new one, validate (with a local `caddy`
        binary, when there is one), put the old one back if that fails."""
        caddy_dir = self.node_root / "caddy"
        caddy_dir.mkdir(parents=True, exist_ok=True)
        self.access_log_path(domain).parent.mkdir(parents=True, exist_ok=True)
        conf = caddy_site_config(domain, str(self.site_root(domain)), behind_tunnel=self.server.uses_tunnel,
                                 legacy=legacy, scripts=scripts, look=look, access=access,
                                 access_log=str(self.access_log_path(domain)))  # fmt: skip
        path, prev = caddy_dir / f"{domain}.caddy", caddy_dir / f"{domain}.caddy.prev"
        if path.exists():
            shutil.copy2(path, prev)
        path.write_text(conf)
        validated = False
        if caddy := (settings.CADDY_BIN or shutil.which("caddy")):
            main = caddy_dir / "Caddyfile.validate"
            main.write_text(f"{{\n\tadmin off\n\tauto_https disable_certs\n}}\nimport {path}\n")
            proc = subprocess.run([caddy, "validate", "--config", str(main), "--adapter", "caddyfile"],
                                  capture_output=True, text=True, timeout=60)  # fmt: skip
            if proc.returncode != 0:
                self.restore_web(domain)
                raise DeployError(f"caddy validate: {proc.stderr.strip()[-1500:]}")
            validated = True
        return {"config": conf, "validated": validated}

    def restore_web(self, domain: str) -> bool:
        """Back to the snippet before the last configure_web; without one, the site's snippet is removed."""
        caddy_dir = self.node_root / "caddy"
        path, prev = caddy_dir / f"{domain}.caddy", caddy_dir / f"{domain}.caddy.prev"
        if prev.exists():
            shutil.copy2(prev, path)
            return True
        path.unlink(missing_ok=True)
        return False

    def read_access_log(self, domain: str, offset: int) -> tuple[str, int]:
        """New lines since `offset` and the offset to continue from; a rotated (shorter) log starts over."""
        path = self.access_log_path(domain)
        if not path.exists():
            return "", 0
        start = offset if offset <= path.stat().st_size else 0
        with path.open("rb") as f:
            f.seek(start)
            return complete_lines(f.read(settings.CRAWLER_LOG_READ_LIMIT), start)

    def server_load(self) -> dict:
        return parse_server_load(_local_load_report())

    def remove(self, domain: str) -> None:
        shutil.rmtree(self.site_root(domain), ignore_errors=True)
        (self.node_root / "caddy" / f"{domain}.caddy").unlink(missing_ok=True)
        (self.node_root / "caddy" / f"{domain}.caddy.prev").unlink(missing_ok=True)

    def list_releases(self, domain: str) -> list[str]:
        rel = self.site_root(domain) / "releases"
        return sorted(p.name for p in rel.iterdir()) if rel.exists() else []

    def _prune(self, domain: str) -> None:
        for old in self.list_releases(domain)[: -settings.DEPLOY_KEEP_RELEASES]:
            shutil.rmtree(self.site_root(domain) / "releases" / old, ignore_errors=True)


class SshDeployer:
    def __init__(self, server):
        if not server.ssh_address:
            raise DeployError(f"Server {server} has no IPv4 or SSH address")
        self.server = server
        self.host = f"{settings.DEPLOY_SSH_USER}@{server.ssh_address}"
        self.root = settings.DEPLOY_REMOTE_ROOT
        self.ssh_opts = ["-o", "BatchMode=yes", "-o", "StrictHostKeyChecking=accept-new", "-o", "ConnectTimeout=20",
                         "-p", str(server.ssh_port)]  # fmt: skip
        if settings.DEPLOY_SSH_KEY_PATH:
            self.ssh_opts += ["-i", settings.DEPLOY_SSH_KEY_PATH]

    def _run(self, cmd: list[str], input_text: str | None = None) -> str:
        proc = subprocess.run(cmd, capture_output=True, text=True, input=input_text, timeout=600)
        if proc.returncode != 0:
            raise DeployError(f"{' '.join(cmd[:2])} … exit {proc.returncode}: {proc.stderr[-1500:]}")
        return proc.stdout

    def ssh(self, remote_cmd: str, input_text: str | None = None) -> str:
        return self._run(["ssh", *self.ssh_opts, self.host, remote_cmd], input_text)

    def site_root(self, domain: str) -> str:
        validate_domain_name(domain)
        return f"{self.root}/{domain}"

    def upload(self, domain: str, release: str, build_path: Path) -> None:
        base = self.site_root(domain)
        self.ssh(f"mkdir -p {shlex.quote(base)}/releases")
        rsync = [
            "rsync",
            "-az",
            # Whole files, no delta against the previous release: rsync 3.5 sending to 3.2 (Debian 12 nodes)
            # rebuilt every changed file wrongly and dropped it ("failed verification -- update discarded").
            # Unchanged files are still hard-linked from the previous release by --link-dest.
            "--whole-file",
            "--delete",
            "--link-dest=../../current/",
            "-e",
            shlex.join(["ssh", *self.ssh_opts]),
            f"{build_path}/",
            f"{self.host}:{base}/releases/{release}/",
        ]
        self._run(rsync)

    def activate(self, domain: str, release: str) -> None:
        base = shlex.quote(self.site_root(domain))
        keep = settings.DEPLOY_KEEP_RELEASES
        self.ssh(
            f"cd {base} && ln -sfn releases/{shlex.quote(release)} current.tmp && mv -Tf current.tmp current"
            f" && ls -1 releases | sort | head -n -{keep} | xargs -r -I{{}} rm -rf releases/{{}}"
        )

    def access_log_path(self, domain: str) -> str:
        validate_domain_name(domain)
        return f"{settings.CRAWLER_ACCESS_LOG_DIR}/{domain}.access.log"

    def configure_web(self, domain: str, *, legacy: bool = False, scripts: bool = True, look=None,
                      access=None) -> dict:  # fmt: skip
        """Keep the working snippet as <domain>.caddy.prev, write the new one, `caddy validate` the whole
        config as the caddy user, reload. If either fails, the old snippet goes back and Caddy keeps (or gets
        back) the config it had. The platform's health check decides afterwards whether to restore_web."""
        conf = caddy_site_config(domain, self.site_root(domain), behind_tunnel=self.server.uses_tunnel,
                                 legacy=legacy, scripts=scripts, look=look, access=access,
                                 access_log=self.access_log_path(domain))  # fmt: skip
        out = self.ssh(SAFE_WRITE.format(f=shlex.quote(f"/etc/caddy/sites/{domain}.caddy")), conf)
        # Nodes prepared before the validate permission existed: reload alone still refuses a broken config.
        return {"config": conf, "validated": "validated" in out.split()}

    def restore_web(self, domain: str) -> bool:
        out = self.ssh(RESTORE.format(f=shlex.quote(f"/etc/caddy/sites/{domain}.caddy")))
        return "restored" in out.split()

    def read_access_log(self, domain: str, offset: int) -> tuple[str, int]:
        f = shlex.quote(self.access_log_path(domain))
        out = self.ssh(f"s=$(stat -c %s {f} 2>/dev/null || echo 0); o={int(offset)}; [ $s -lt $o ] && o=0; "
                       f"echo $o; [ $s -gt 0 ] && tail -c +$((o+1)) {f} | head -c {settings.CRAWLER_LOG_READ_LIMIT}"
                       " | base64 -w0 || true")  # fmt: skip
        head, _, data = out.partition("\n")
        return complete_lines(base64.b64decode(data.strip()), int(head or 0))

    def server_load(self) -> dict:
        return parse_server_load(self.ssh(LOAD_REPORT))

    def remove(self, domain: str) -> None:
        self.ssh(
            f"rm -rf {shlex.quote(self.site_root(domain))} /etc/caddy/sites/{shlex.quote(domain)}.caddy"
            f" /etc/caddy/sites/{shlex.quote(domain)}.caddy.prev"
            " && sudo /usr/bin/systemctl reload caddy"
        )

    def list_releases(self, domain: str) -> list[str]:
        out = self.ssh(f"ls -1 {shlex.quote(self.site_root(domain))}/releases 2>/dev/null || true")
        return sorted(line for line in out.splitlines() if line)


def get_deployer(server):
    return LocalDeployer(server) if server.provider.is_fake else SshDeployer(server)
