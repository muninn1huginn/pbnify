"""The file manager's operations on one server, for one user; the public ones are listed in .ops.OPERATIONS.

Every path is checked twice: as text against the allowed roots (paths.normalize), then on the server, whose
resolved real path must still lie in the root (resolve). Writes go to a temporary file renamed over the
target, so nobody ever reads half a file. A save carries the hash of what the editor opened and runs under a
per-file lock, so two operators cannot overwrite each other unknowingly. What a save, restore or upload
replaces is kept as a FileVersion. Every change is in the audit log.
"""

import errno
import hashlib
import posixpath
import stat
import uuid
from collections import deque
from collections.abc import Iterator
from contextlib import contextmanager
from datetime import UTC, datetime, timedelta
from pathlib import Path

import paramiko
from django.conf import settings
from django.db import IntegrityError, transaction
from django.utils import timezone

from apps.core.models import AuditLog

from ..models import FileLock, FileVersion
from . import paths
from .errors import FileConflict, FileError, PathDenied, SshFailed, TooLarge
from .fs import Attr, RemoteFs, mark_unreachable, pool

LANGUAGES = {"html": "html", "htm": "html", "css": "css", "js": "javascript", "mjs": "javascript",
             "json": "json", "yaml": "yaml", "yml": "yaml", "md": "markdown", "markdown": "markdown",
             "xml": "xml", "svg": "xml"}  # fmt: skip
BOM = b"\xef\xbb\xbf"
SEARCH_SCAN_LIMIT = 20000
SEARCH_RESULTS = 200
LOCK_TTL = timedelta(minutes=2)


def sha256(data: bytes) -> str:
    return hashlib.sha256(data).hexdigest()


def decode_text(data: bytes) -> str | None:
    """UTF-8 text (with or without a BOM), or None for binary data and other encodings."""
    if b"\x00" in data[:8192]:
        return None
    try:
        return data.removeprefix(BOM).decode("utf-8")
    except UnicodeDecodeError:
        return None


def language_of(path: str) -> str:
    return LANGUAGES.get(posixpath.splitext(path)[1].lstrip(".").lower(), "text")


def transfer_dir() -> Path:
    path = Path(settings.FILE_TRANSFER_DIR)
    path.mkdir(parents=True, exist_ok=True)
    return path


def _iso(ts: float) -> str | None:
    return datetime.fromtimestamp(ts, UTC).isoformat() if ts else None


def _kind(mode: int) -> str:
    return "link" if stat.S_ISLNK(mode) else "dir" if stat.S_ISDIR(mode) else "file"


@contextmanager
def file_lock(server, path: str) -> Iterator[None]:
    """One writer per file across all workers; a lock left by a crashed worker expires after LOCK_TTL."""
    FileLock.objects.filter(server=server, path=path, acquired_at__lt=timezone.now() - LOCK_TTL).delete()
    try:
        with transaction.atomic():
            lock = FileLock.objects.create(server=server, path=path)
    except IntegrityError as exc:
        raise FileConflict(f"{path} is being saved by someone else right now: try again in a moment") from exc
    try:
        yield
    finally:
        lock.delete()


class FileManager:
    def __init__(self, server, user=None, fs: RemoteFs | None = None):
        self.server = server
        self.user = user
        self.roots = paths.roots_of(server)
        self.fs = fs or pool.get(server)

    # ---------------------------------------------------------------- server calls and errors
    def _call(self, fn, *args, path: str | None = None):
        """A file-system call with low-level errors turned into FileErrors naming the path (by default the first
        argument)."""
        try:
            return fn(*args)
        except FileError:
            raise
        except (paramiko.SSHException, EOFError, OSError) as exc:
            if path is None:
                path = args[0] if args and isinstance(args[0], str) else ""
            raise self._convert(exc, path) from exc

    def _convert(self, exc: Exception, path: str) -> FileError:
        if isinstance(exc, paramiko.SSHException | EOFError | TimeoutError):
            pool.discard(self.server)  # the connection is not to be trusted any more
            if isinstance(exc, TimeoutError):  # the server stopped answering: the next requests are told at once
                mark_unreachable(self.server, f"{self.server.ssh_address} stopped answering: {exc or 'timed out'}")
            return SshFailed(f"SFTP: {exc}")
        code = getattr(exc, "errno", None)
        if code in (errno.EACCES, errno.EPERM):
            return PathDenied(f"{path}: permission denied on the server")
        if code == errno.ENOENT:
            return FileError(f"{path}: no such file or directory")
        if code == errno.EEXIST or isinstance(exc, FileExistsError):
            return FileError(f"{path}: already exists")
        if code == errno.ENOTEMPTY:
            return FileError(f"{path}: the directory is not empty")
        return FileError(f"{path}: {getattr(exc, 'strerror', None) or exc}")

    def _exists(self, path: str) -> bool:
        try:
            self.fs.lstat(path)
        except FileNotFoundError:  # paramiko raises OSError(ENOENT), which Python makes a FileNotFoundError
            return False
        except (paramiko.SSHException, EOFError, OSError) as exc:
            raise self._convert(exc, path) from exc
        return True

    def _audit(self, action: str, **details) -> None:
        AuditLog.record(AuditLog.Kind.CONFIG, self.server, actor=self.user, action=f"file_{action}", **details)

    # ---------------------------------------------------------------- path checks
    def resolve(self, path: str) -> str:
        """An existing path whose real location (symlinks followed) is still inside its root."""
        path, root = paths.normalize(path, self.roots)
        real, real_root = self._call(self.fs.realpath, path), self._call(self.fs.realpath, root)
        if not paths.inside(real, real_root):
            raise PathDenied(f"{path} leads outside the allowed directories")
        return path

    def resolve_entry(self, path: str) -> str:
        """A directory entry as such (a symlink is not followed): it exists, its directory is allowed, and it is
        not a root itself."""
        path, root = paths.normalize(path, self.roots)
        if path == root:
            raise PathDenied("An allowed directory itself cannot be renamed, moved or deleted")
        self.resolve(posixpath.dirname(path))
        self._call(self.fs.lstat, path)
        return path

    def resolve_new(self, directory: str, name: str) -> str:
        """Where a new entry goes: an allowed existing directory, a valid name, nothing there yet."""
        path = posixpath.join(self.resolve(directory), paths.valid_name(name))
        if self._exists(path):
            raise FileError(f"{path} already exists")
        return path

    def _regular(self, path: str) -> Attr:
        a = self._call(self.fs.stat, path)
        if not stat.S_ISREG(a.mode):
            raise FileError(f"{path} is not a regular file")
        return a

    # ---------------------------------------------------------------- reading
    def _entry(self, path: str, a: Attr) -> dict:
        kind = _kind(a.mode)
        entry = {"name": a.name, "path": path, "type": kind, "size": a.size if kind == "file" else None,
                 "mode": stat.filemode(a.mode), "mtime": _iso(a.mtime)}  # fmt: skip
        if kind == "link":  # what it leads to, if that may be opened
            try:
                self.resolve(path)
                entry["target_type"] = _kind(self._call(self.fs.stat, path).mode)
            except FileError:
                entry["target_type"] = None
        return entry

    def listdir(self, path: str | None = None) -> dict:
        path = self.resolve(path or self.roots[0])
        entries = [self._entry(posixpath.join(path, a.name), a) for a in self._call(self.fs.listdir, path)]
        entries.sort(key=lambda e: ("dir" not in (e["type"], e.get("target_type")), e["name"].lower()))
        root = paths.normalize(path, self.roots)[1]
        return {"path": path, "root": root, "roots": self.roots,
                "parent": None if path == root else posixpath.dirname(path), "entries": entries}  # fmt: skip

    def _read_bytes(self, path: str, limit: int) -> bytes:
        size = self._regular(path).size
        if size > limit:
            raise TooLarge(f"{path} is {size:,} bytes; the editor opens files up to {limit:,} bytes: download it")
        with self._call(self.fs.open_read, path) as f:
            return self._call(f.read, limit + 1, path=path)

    def read(self, path: str) -> dict:
        path = self.resolve(path)
        data = self._read_bytes(path, settings.FILE_MANAGER_MAX_EDIT_BYTES)
        text = decode_text(data)
        if text is None:
            raise FileError(f"{path} is not UTF-8 text: download it instead")
        return {"path": path, "content": text, "sha256": sha256(data), "size": len(data), "bom": data.startswith(BOM),
                "mtime": _iso(self._call(self.fs.stat, path).mtime), "language": language_of(path)}  # fmt: skip

    def search(self, path: str | None, query: str) -> dict:
        """Names containing the query (case-insensitive), breadth first; symlinked directories are not entered."""
        path = self.resolve(path or self.roots[0])
        q = query.strip().lower()
        if len(q) < 2:
            raise FileError("Search for at least 2 characters")
        found, scanned, queue = [], 0, deque([path])
        while queue and len(found) < SEARCH_RESULTS and scanned < SEARCH_SCAN_LIMIT:
            directory = queue.popleft()
            try:
                items = self._call(self.fs.listdir, directory)
            except PathDenied:
                continue  # a directory the deploy user cannot read
            for a in items:
                scanned += 1
                child = posixpath.join(directory, a.name)
                if stat.S_ISDIR(a.mode):
                    queue.append(child)
                if q in a.name.lower():
                    found.append(self._entry(child, a))
        return {"path": path, "query": query, "results": found[:SEARCH_RESULTS], "truncated": bool(queue)}

    # ---------------------------------------------------------------- writing
    def _write_new(self, path: str, data: bytes, mode: int | None) -> None:
        """Into a temporary file in the same directory, then renamed over the target in one step."""
        tmp = posixpath.join(posixpath.dirname(path), f".{posixpath.basename(path)}.{uuid.uuid4().hex[:8]}.tmp")
        try:
            with self._call(self.fs.open_write, tmp) as f:
                self._call(f.write, data, path=path)
            if mode is not None:
                self._call(self.fs.chmod, tmp, stat.S_IMODE(mode))
            self._call(self.fs.replace, tmp, path)
        except FileError:
            try:
                self.fs.remove(tmp)
            except OSError:
                pass
            raise

    def save(self, path: str, content: str, expected_sha256: str, *, bom: bool = False,
             reason: str = FileVersion.Reason.SAVE) -> dict:  # fmt: skip
        path = self.resolve(path)
        data = (BOM if bom else b"") + content.encode("utf-8")
        if len(data) > settings.FILE_MANAGER_MAX_EDIT_BYTES:
            raise TooLarge(f"{len(data):,} bytes; files saved from the editor are limited to "
                           f"{settings.FILE_MANAGER_MAX_EDIT_BYTES:,}")  # fmt: skip
        with file_lock(self.server, path):
            mode = self._regular(path).mode
            old = self._read_bytes(path, settings.FILE_MANAGER_MAX_EDIT_BYTES)
            if sha256(old) != expected_sha256:
                raise FileConflict(f"{path} changed on the server since it was opened")
            if old != data:
                FileVersion.keep(self.server, path, old, self.user, reason)
                self._write_new(path, data, mode)
                self._audit(reason, path=path, size=len(data), before_sha256=sha256(old), sha256=sha256(data))
        return {"path": path, "sha256": sha256(data), "size": len(data), "unchanged": old == data}

    def restore(self, version_id: int, expected_sha256: str) -> dict:
        version = FileVersion.objects.filter(server=self.server, pk=version_id).first()
        if version is None:
            raise FileError("No such version")
        text = decode_text(bytes(version.content))
        if text is None:
            raise FileError("That version is not UTF-8 text")
        return self.save(version.path, text, expected_sha256, bom=bytes(version.content).startswith(BOM),
                         reason=FileVersion.Reason.RESTORE)  # fmt: skip

    def make(self, directory: str, name: str, kind: str) -> dict:
        path = self.resolve_new(directory, name)
        if kind == "dir":
            self._call(self.fs.mkdir, path)
        else:
            self._write_new(path, b"", None)
        self._audit("make", path=path, type=kind)
        return {"path": path}

    def rename(self, path: str, name: str) -> dict:
        path = self.resolve_entry(path)
        target = self.resolve_new(posixpath.dirname(path), name)
        self._call(self.fs.rename, path, target)
        self._audit("rename", path=path, to=target)
        return {"path": target}

    def _sources(self, items: list[str]) -> list[str]:
        sources = [self.resolve_entry(p) for p in items]
        if len(set(sources)) != len(sources):
            raise FileError("The same path is listed twice")
        return sources

    def move(self, items: list[str], destination: str) -> dict:
        sources, destination = self._sources(items), self.resolve(destination)
        moved = []
        for src in sources:
            if paths.inside(destination, src):
                raise FileError(f"{src} cannot be moved into itself")
            target = self.resolve_new(destination, posixpath.basename(src))
            self._call(self.fs.rename, src, target)
            moved.append(target)
        self._audit("move", paths=sources, to=destination)
        return {"paths": moved}

    def _free_name(self, directory: str, name: str) -> str:
        """name, or "name copy", "name copy 2"… before the extension, whichever is free."""
        stem, dot, ext = (name, "", "") if name.startswith(".") else name.partition(".")
        candidate, n = name, 1
        while self._exists(posixpath.join(directory, candidate)):
            candidate = f"{stem} copy{'' if n == 1 else f' {n}'}{dot}{ext}"
            n += 1
        return posixpath.join(directory, candidate)

    def copy(self, items: list[str], destination: str) -> dict:
        sources, destination = self._sources(items), self.resolve(destination)
        copied = []
        for src in sources:
            if paths.inside(destination, src):
                raise FileError(f"{src} cannot be copied into itself")
            target = self._free_name(destination, posixpath.basename(src))
            self._call(self.fs.copy, src, target)
            copied.append(target)
        self._audit("copy", paths=sources, to=destination)
        return {"paths": copied}

    def remove(self, items: list[str]) -> dict:
        targets = self._sources(items)
        for path in targets:
            self._call(self.fs.rmtree, path)
        self._audit("remove", paths=targets)
        return {"deleted": targets}

    # ---------------------------------------------------------------- transfers through FILE_TRANSFER_DIR
    def download(self, path: str) -> dict:
        path = self.resolve(path)
        size = self._regular(path).size
        if size > settings.FILE_MANAGER_MAX_TRANSFER_BYTES:
            raise TooLarge(f"{path} is {size:,} bytes; downloads are limited to "
                           f"{settings.FILE_MANAGER_MAX_TRANSFER_BYTES:,}")  # fmt: skip
        local = transfer_dir() / uuid.uuid4().hex
        self._call(self.fs.download, path, local)
        self._audit("download", path=path, size=size)
        return {"token": local.name, "name": posixpath.basename(path), "size": size}

    def upload(self, token: str, directory: str, name: str, overwrite: bool = False) -> dict:
        """Put a file the web app stored in FILE_TRANSFER_DIR under `token`; the local copy is removed."""
        local = transfer_dir() / paths.valid_name(token)
        try:
            if not local.is_file():
                raise FileError("The upload is gone: send it again")
            path = posixpath.join(self.resolve(directory), paths.valid_name(name))
            existed = self._exists(path)
            if existed and not overwrite:
                raise FileError(f"{path} already exists")
            with file_lock(self.server, path):
                if existed:
                    self.resolve(path)
                    old = self._regular(path)
                    if old.size <= settings.FILE_MANAGER_MAX_EDIT_BYTES:
                        data = self._read_bytes(path, old.size)
                        FileVersion.keep(self.server, path, data, self.user, FileVersion.Reason.UPLOAD)
                tmp = posixpath.join(posixpath.dirname(path), f".{name}.{uuid.uuid4().hex[:8]}.tmp")
                self._call(self.fs.upload, local, tmp)
                self._call(self.fs.replace, tmp, path)
            self._audit("upload", path=path, size=local.stat().st_size, overwrote=existed)
            return {"path": path}
        finally:
            local.unlink(missing_ok=True)
