"""How the file manager reaches a server's files: one interface, two implementations.

SftpFs talks SFTP as the deploy user with the deploy key, trusting host keys the way the deployer's ssh does
(StrictHostKeyChecking=accept-new, same known_hosts). LocalFs serves fake servers from the directory
LocalDeployer deploys to. Low-level errors pass through unchanged; the manager turns them into FileErrors.
"""

import shlex
import shutil
import time
from dataclasses import dataclass
from pathlib import Path
from typing import BinaryIO, Protocol

import paramiko
from django.conf import settings

from .errors import FileError, SshFailed


@dataclass(frozen=True)
class Attr:
    name: str
    mode: int
    size: int
    mtime: float


class RemoteFs(Protocol):
    def realpath(self, path: str) -> str: ...
    def stat(self, path: str) -> Attr: ...
    def lstat(self, path: str) -> Attr: ...
    def listdir(self, path: str) -> list[Attr]: ...
    def open_read(self, path: str) -> BinaryIO: ...
    def open_write(self, path: str) -> BinaryIO: ...
    def mkdir(self, path: str) -> None: ...
    def chmod(self, path: str, mode: int) -> None: ...
    def rename(self, old: str, new: str) -> None:
        """Refuses an existing target."""

    def replace(self, old: str, new: str) -> None:
        """Atomically over an existing target."""

    def remove(self, path: str) -> None: ...
    def copy(self, src: str, dst: str) -> None:
        """Recursively, keeping symlinks as links."""

    def rmtree(self, path: str) -> None:
        """A file, a symlink (not what it points to) or a whole directory."""

    def download(self, path: str, local: Path) -> None: ...
    def upload(self, local: Path, path: str) -> None: ...
    def alive(self) -> bool: ...
    def close(self) -> None: ...


class LocalFs:
    """A local directory (fake servers in development and tests)."""

    @staticmethod
    def _attr(p: Path, st) -> Attr:
        return Attr(p.name, st.st_mode, st.st_size, st.st_mtime)

    def realpath(self, path):
        return str(Path(path).resolve(strict=True))

    def stat(self, path):
        return self._attr(Path(path), Path(path).stat())

    def lstat(self, path):
        return self._attr(Path(path), Path(path).lstat())

    def listdir(self, path):
        return [self._attr(p, p.lstat()) for p in Path(path).iterdir()]

    def open_read(self, path):
        return open(path, "rb")  # noqa: SIM115 - the caller closes it

    def open_write(self, path):
        return open(path, "xb")  # noqa: SIM115 - a new temporary file only

    def mkdir(self, path):
        Path(path).mkdir()

    def chmod(self, path, mode):
        Path(path).chmod(mode)

    def rename(self, old, new):
        if Path(new).exists() or Path(new).is_symlink():
            raise FileExistsError(new)
        Path(old).rename(new)

    def replace(self, old, new):
        Path(old).replace(new)

    def remove(self, path):
        Path(path).unlink()

    def copy(self, src, dst):
        p = Path(src)
        if p.is_dir() and not p.is_symlink():
            shutil.copytree(p, dst, symlinks=True)
        else:
            shutil.copy2(p, dst, follow_symlinks=False)

    def rmtree(self, path):
        p = Path(path)
        if p.is_dir() and not p.is_symlink():
            shutil.rmtree(p)
        else:
            p.unlink()

    def download(self, path, local):
        shutil.copyfile(path, local)

    def upload(self, local, path):
        shutil.copyfile(local, path)

    def alive(self):
        return True

    def close(self):
        pass


class AcceptNewHostKey(paramiko.MissingHostKeyPolicy):
    """A host seen for the first time is trusted and remembered; a changed key still fails
    (paramiko raises BadHostKeyException), as with OpenSSH's StrictHostKeyChecking=accept-new."""

    def __init__(self, known_hosts: Path):
        self.known_hosts = known_hosts

    def missing_host_key(self, client, hostname, key):
        client.get_host_keys().add(hostname, key.get_name(), key)
        try:
            self.known_hosts.parent.mkdir(mode=0o700, parents=True, exist_ok=True)
            client.save_host_keys(str(self.known_hosts))
        except OSError:
            pass  # trusted for this connection; asked again next time


class SftpFs:
    """SFTP as the deploy user. Recursive copy and delete run as cp/rm over the same SSH connection."""

    def __init__(self, address: str, port: int):
        known_hosts = Path.home() / ".ssh" / "known_hosts"
        self.client = paramiko.SSHClient()
        if known_hosts.exists():
            self.client.load_host_keys(str(known_hosts))
        self.client.set_missing_host_key_policy(AcceptNewHostKey(known_hosts))
        self.client.connect(address, port=port, username=settings.DEPLOY_SSH_USER,
                            key_filename=settings.DEPLOY_SSH_KEY_PATH or None, look_for_keys=False,
                            allow_agent=False, timeout=20, banner_timeout=20, auth_timeout=20)  # fmt: skip
        self.sftp = self.client.open_sftp()
        self.sftp.get_channel().settimeout(120)

    @staticmethod
    def _attr(a: paramiko.SFTPAttributes, name: str) -> Attr:
        return Attr(name, a.st_mode or 0, a.st_size or 0, a.st_mtime or 0)

    def realpath(self, path):
        return self.sftp.normalize(path)  # the server's realpath(3): symlinks resolved

    def stat(self, path):
        return self._attr(self.sftp.stat(path), path.rsplit("/", 1)[-1])

    def lstat(self, path):
        return self._attr(self.sftp.lstat(path), path.rsplit("/", 1)[-1])

    def listdir(self, path):
        return [self._attr(a, a.filename) for a in self.sftp.listdir_attr(path)]

    def open_read(self, path):
        f = self.sftp.open(path, "rb")
        f.prefetch()
        return f

    def open_write(self, path):
        # paramiko: "w" opens for writing (and create/truncate), "x" adds O_EXCL; "x" alone is not writable
        return self.sftp.open(path, "wxb")

    def mkdir(self, path):
        self.sftp.mkdir(path)

    def chmod(self, path, mode):
        self.sftp.chmod(path, mode)

    def rename(self, old, new):
        self.sftp.rename(old, new)  # SFTP rename refuses an existing target

    def replace(self, old, new):
        self.sftp.posix_rename(old, new)  # posix-rename@openssh.com

    def remove(self, path):
        self.sftp.remove(path)

    def _exec(self, cmd: str) -> None:
        _, stdout, stderr = self.client.exec_command(cmd, timeout=600)
        if stdout.channel.recv_exit_status() != 0:
            raise FileError(stderr.read().decode(errors="replace").strip()[-300:] or f"{cmd.split()[0]} failed")

    def copy(self, src, dst):
        self._exec(f"cp -a -- {shlex.quote(src)} {shlex.quote(dst)}")

    def rmtree(self, path):
        self._exec(f"rm -rf -- {shlex.quote(path)}")

    def download(self, path, local):
        self.sftp.get(path, str(local))

    def upload(self, local, path):
        self.sftp.put(str(local), path, confirm=True)

    def alive(self):
        transport = self.client.get_transport()
        return bool(transport and transport.is_active())

    def close(self):
        self.client.close()


class ConnectionPool:
    """One SFTP connection per server address in a worker process, reused while fresh: browsing is many small
    calls. Celery's prefork workers run one task at a time per process, so no locking is needed."""

    IDLE = 120

    def __init__(self):
        self._open: dict[tuple, tuple[SftpFs, float]] = {}

    @staticmethod
    def _key(server) -> tuple:
        return server.pk, server.ssh_address, server.ssh_port

    def get(self, server) -> RemoteFs:
        if server.provider.is_fake:
            return LocalFs()
        if not server.ssh_address:
            raise FileError(f"{server} has no SSH address")
        key = self._key(server)
        cached = self._open.pop(key, None)
        if cached and time.monotonic() - cached[1] < self.IDLE and cached[0].alive():
            fs = cached[0]
        else:
            if cached:
                cached[0].close()
            try:
                fs = SftpFs(server.ssh_address, server.ssh_port)
            except paramiko.AuthenticationException as exc:
                raise SshFailed(f"{server.ssh_address} does not accept the deploy key: run Prepare") from exc
            except paramiko.BadHostKeyException as exc:
                raise SshFailed(f"{server.ssh_address} presents a different host key than before") from exc
            except (paramiko.SSHException, OSError) as exc:
                raise SshFailed(f"SSH to {server.ssh_address}:{server.ssh_port} failed: {exc}") from exc
        self._open[key] = (fs, time.monotonic())
        return fs

    def discard(self, server) -> None:
        cached = self._open.pop(self._key(server), None)
        if cached:
            cached[0].close()


pool = ConnectionPool()
