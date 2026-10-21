"""Deliver a built release to the site's server, switch `current`, configure Caddy, roll back.

Layout on a node:  <root>/<domain>/releases/<release>/   <root>/<domain>/current -> releases/<release>
Caddy snippets:    /etc/caddy/sites/<domain>.caddy (imported by the main Caddyfile from the Ansible role)
"""

import shlex
import shutil
import subprocess
from pathlib import Path

from django.conf import settings

from apps.domains.models import domain_dir, validate_domain_name

from .caddy import caddy_site_config


class DeployError(Exception):
    pass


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

    def configure_web(self, domain: str, *, legacy: bool = False, scripts: bool = True, look=None) -> None:
        caddy_dir = self.node_root / "caddy"
        caddy_dir.mkdir(parents=True, exist_ok=True)
        conf = caddy_site_config(domain, str(self.site_root(domain)), behind_tunnel=self.server.uses_tunnel,
                                 legacy=legacy, scripts=scripts, look=look)  # fmt: skip
        (caddy_dir / f"{domain}.caddy").write_text(conf)

    def remove(self, domain: str) -> None:
        shutil.rmtree(self.site_root(domain), ignore_errors=True)
        (self.node_root / "caddy" / f"{domain}.caddy").unlink(missing_ok=True)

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

    def configure_web(self, domain: str, *, legacy: bool = False, scripts: bool = True, look=None) -> None:
        conf = caddy_site_config(domain, self.site_root(domain), behind_tunnel=self.server.uses_tunnel,
                                 legacy=legacy, scripts=scripts, look=look)  # fmt: skip
        # deploy user may write only /etc/caddy/sites and reload caddy (sudoers from the Ansible role)
        self.ssh(f"cat > /etc/caddy/sites/{shlex.quote(domain)}.caddy && sudo /usr/bin/systemctl reload caddy", conf)

    def remove(self, domain: str) -> None:
        self.ssh(
            f"rm -rf {shlex.quote(self.site_root(domain))} /etc/caddy/sites/{shlex.quote(domain)}.caddy"
            " && sudo /usr/bin/systemctl reload caddy"
        )

    def list_releases(self, domain: str) -> list[str]:
        out = self.ssh(f"ls -1 {shlex.quote(self.site_root(domain))}/releases 2>/dev/null || true")
        return sorted(line for line in out.splitlines() if line)


def get_deployer(server):
    return LocalDeployer(server) if server.provider.is_fake else SshDeployer(server)
