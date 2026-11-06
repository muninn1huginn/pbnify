"""Deliver a built release to the site's server, switch `current`, configure Caddy, roll back.

Layout on a node:  <root>/<domain>/releases/<release>/   <root>/<domain>/current -> releases/<release>
Caddy snippets:    /etc/caddy/sites/<domain>.caddy (imported by the main Caddyfile from the Ansible role),
                   <domain>.caddy.prev the one before it (not imported), for a rollback
Access logs:       /var/log/caddy/<domain>.access.log, only on sites with a crawler policy (apps.crawlers)
"""

import base64
import fcntl
import shlex
import shutil
import subprocess
from contextlib import contextmanager
from pathlib import Path

from django.conf import settings

from apps.core.ssh import openssh_options
from apps.domains.models import domain_dir, validate_domain_name

from .caddy import caddy_site_config


class DeployError(Exception):
    pass


VALIDATE = "/usr/bin/caddy validate --config /etc/caddy/Caddyfile --adapter caddyfile"
SNIPPETS = "/etc/caddy/sites"  # imported by the main Caddyfile (Ansible role); <domain>.caddy.prev is not
# Every write and restore on a node holds this lock (flock, util-linux): two at once (a deploy, an apply, a
# rollout wave, the deploy worker runs several) would otherwise mix up each other's .prev/.had files, and a
# rollback could put back another batch's snippet. Exit 6: the lock was not free within LOCK_WAIT seconds.
LOCK = ".pbnify.lock"
LOCK_WAIT = 300


def _locked(directory: str) -> list[str]:
    return [f"cd {shlex.quote(directory)} || exit 5", f"exec 9>{LOCK} && flock -w {LOCK_WAIT} 9 || exit 6"]


def write_script(configs: dict[str, str], directory: str = SNIPPETS) -> str:
    """A shell script that installs several site snippets as one change: each working snippet is kept as
    <domain>.caddy.prev, the new ones are written, the whole config is validated once (as the caddy user, who
    opens the log files Caddy writes; sudoers from the Ansible role) and reloaded once. If either refuses, every
    snippet of the batch goes back. Exit 3: validate refused; 4: the reload did; 5: a write failed; 6: another
    write held the node's lock (LOCK) for too long."""
    lines = [
        "set -u",
        *_locked(directory),
        f"N='{_names(configs)}'",
        'restore() { for n in $N; do if [ -f "$n.caddy.had" ]; then cp -p "$n.caddy.prev" "$n.caddy"; '
        'else rm -f "$n.caddy"; fi; rm -f "$n.caddy.had"; done; }',
        'for n in $N; do rm -f "$n.caddy.had"; '
        'if [ -f "$n.caddy" ]; then cp -p "$n.caddy" "$n.caddy.prev" && touch "$n.caddy.had"; fi; done',
    ]
    for domain, conf in configs.items():
        f = f"{domain}.caddy"
        # base64 lines are a multiple of 4 characters long: the 3-letter terminator never occurs in them
        lines += [f"base64 -d > {f}.new <<'B64'", base64.encodebytes(conf.encode()).decode().rstrip("\n"), "B64",
                  f"mv -f {f}.new {f} || {{ restore; exit 5; }}"]  # fmt: skip
    lines += [
        f"if sudo -n -l -u caddy {VALIDATE} >/dev/null 2>&1; then",
        f'  if ! out=$(sudo -n -u caddy {VALIDATE} 2>&1); then restore; echo "$out" | tail -n 5 >&2; exit 3; fi',
        "  echo validated",
        "fi",
        "if ! sudo /usr/bin/systemctl reload caddy; then restore; sudo /usr/bin/systemctl reload caddy; exit 4; fi",
        'for n in $N; do rm -f "$n.caddy.had"; done',
    ]
    return "\n".join(lines) + "\n"


def restore_script(domains: list[str], directory: str = SNIPPETS) -> str:
    """Each snippet back to its .prev (the one before the last write), or removed without one; one reload."""
    return (f"set -u; {'; '.join(_locked(directory))}; "
            f"for n in {_names(domains)}; do "
            'if [ -f "$n.caddy.prev" ]; then cp -p "$n.caddy.prev" "$n.caddy"; echo "restored $n"; '
            'else rm -f "$n.caddy"; fi; done; sudo /usr/bin/systemctl reload caddy\n')  # fmt: skip


def _names(domains) -> str:
    """Domain names for a shell word list: validated ([a-z0-9.-] only), so they need no quoting."""
    for domain in domains:
        validate_domain_name(domain)
    return " ".join(domains)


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


class WebConfig:
    """configure_web for one site: render its snippet and write it as a batch of one."""

    def configure_web(self, domain: str, **render) -> dict:
        conf = self.render_web(domain, **render)
        return {"config": conf, "validated": self.write_web({domain: conf})}


class LocalDeployer(WebConfig):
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

    def render_web(self, domain: str, *, legacy: bool = False, scripts: bool = True, look=None,
                   access=None, redirects: str = "", hreflang: str = "") -> str:  # fmt: skip
        return caddy_site_config(domain, str(self.site_root(domain)), behind_tunnel=self.server.uses_tunnel,
                                 legacy=legacy, scripts=scripts, look=look, access=access,
                                 access_log=str(self.access_log_path(domain)), redirects=redirects,
                                 hreflang=hreflang)  # fmt: skip

    @contextmanager
    def _lock(self):
        """The node's lock (see LOCK), as a local file lock."""
        caddy_dir = self.node_root / "caddy"
        caddy_dir.mkdir(parents=True, exist_ok=True)
        with open(caddy_dir / LOCK, "w") as f:
            fcntl.flock(f, fcntl.LOCK_EX)
            yield caddy_dir

    def write_web(self, configs: dict[str, str]) -> bool:
        """The node's steps on a local directory: keep the old snippets, write the new ones, validate them together
        (with a local `caddy` binary, when there is one), put every old one back if that fails."""
        with self._lock():
            return self._write_web(configs)

    def _write_web(self, configs: dict[str, str]) -> bool:
        caddy_dir = self.node_root / "caddy"
        had = []
        for domain, conf in configs.items():
            self.access_log_path(domain).parent.mkdir(parents=True, exist_ok=True)
            path = caddy_dir / f"{domain}.caddy"
            if path.exists():
                shutil.copy2(path, caddy_dir / f"{domain}.caddy.prev")
                had.append(domain)
            path.write_text(conf)
        caddy = settings.CADDY_BIN or shutil.which("caddy")
        if not caddy:
            return False
        main = caddy_dir / "Caddyfile.validate"
        main.write_text("{\n\tadmin off\n\tauto_https disable_certs\n}\n"
                        + "".join(f"import {caddy_dir / f'{d}.caddy'}\n" for d in configs))  # fmt: skip
        proc = subprocess.run([caddy, "validate", "--config", str(main), "--adapter", "caddyfile"],
                              capture_output=True, text=True, timeout=60)  # fmt: skip
        if proc.returncode != 0:
            for domain in configs:
                if domain in had:
                    shutil.copy2(caddy_dir / f"{domain}.caddy.prev", caddy_dir / f"{domain}.caddy")
                else:
                    (caddy_dir / f"{domain}.caddy").unlink(missing_ok=True)
            raise DeployError(f"caddy validate: {proc.stderr.strip()[-1500:]}")
        return True

    def restore_web(self, domains: list[str]) -> list[str]:
        """Each snippet back to the one before the last write; one without a previous snippet is removed."""
        with self._lock() as caddy_dir:
            return self._restore_web(caddy_dir, domains)

    def _restore_web(self, caddy_dir: Path, domains: list[str]) -> list[str]:
        restored = []
        for domain in domains:
            path, prev = caddy_dir / f"{domain}.caddy", caddy_dir / f"{domain}.caddy.prev"
            if prev.exists():
                shutil.copy2(prev, path)
                restored.append(domain)
            else:
                path.unlink(missing_ok=True)
        return restored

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


class SshDeployer(WebConfig):
    def __init__(self, server):
        if not server.ssh_address:
            raise DeployError(f"Server {server} has no IPv4 or SSH address")
        self.server = server
        self.host = f"{settings.DEPLOY_SSH_USER}@{server.ssh_address}"
        self.root = settings.DEPLOY_REMOTE_ROOT
        self.ssh_opts = ["-o", "BatchMode=yes", *openssh_options(), "-o", "ConnectTimeout=20",
                         "-p", str(server.ssh_port)]  # fmt: skip
        if settings.DEPLOY_SSH_KEY_PATH:
            self.ssh_opts += ["-i", settings.DEPLOY_SSH_KEY_PATH]

    def _run(self, cmd: list[str], input_text: str | None = None, timeout: float = 600) -> str:
        proc = subprocess.run(cmd, capture_output=True, text=True, input=input_text, timeout=timeout)
        if proc.returncode != 0:
            raise DeployError(f"{' '.join(cmd[:2])} … exit {proc.returncode}: {proc.stderr[-1500:]}")
        return proc.stdout

    def ssh(self, remote_cmd: str, input_text: str | None = None, timeout: float = 600) -> str:
        return self._run(["ssh", *self.ssh_opts, self.host, remote_cmd], input_text, timeout)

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

    def render_web(self, domain: str, *, legacy: bool = False, scripts: bool = True, look=None,
                   access=None, redirects: str = "", hreflang: str = "") -> str:  # fmt: skip
        return caddy_site_config(domain, self.site_root(domain), behind_tunnel=self.server.uses_tunnel,
                                 legacy=legacy, scripts=scripts, look=look, access=access,
                                 access_log=self.access_log_path(domain), redirects=redirects,
                                 hreflang=hreflang)  # fmt: skip

    def write_web(self, configs: dict[str, str]) -> bool:
        """Every snippet in one SSH session, one validate, one reload (write_script); all go back on a refusal.
        Returns whether `caddy validate` ran: nodes prepared before it was allowed rely on the reload's check."""
        return "validated" in self.ssh("sh -s", write_script(configs)).split()

    def restore_web(self, domains: list[str]) -> list[str]:
        out = self.ssh("sh -s", restore_script(domains))
        return [line.split()[1] for line in out.splitlines() if line.startswith("restored ")]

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
