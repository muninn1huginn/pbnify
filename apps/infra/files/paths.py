"""Which directories the file manager may open on a server, and the text-level checks on a path.

A path is first checked as text (absolute, normalized, inside a root); the manager then checks the server's
resolved real path too (FileManager.resolve), so neither ../ nor a symlink leads out of a root.
"""

import posixpath

from django.conf import settings

from .errors import FileError, PathDenied

SYSTEM_DIRS = ("/bin", "/boot", "/dev", "/etc", "/lib", "/lib32", "/lib64", "/libx32", "/proc", "/root", "/run",
               "/sbin", "/snap", "/sys", "/usr", "/var/lib", "/var/run", "/var/spool")  # fmt: skip
MAX_NAME = 255


def inside(path: str, root: str) -> bool:
    return path == root or path.startswith(root.rstrip("/") + "/")


def default_roots(server) -> list[str]:
    """The sites root: everything the deploy user owns there, nothing of the system."""
    if server.provider.is_fake:
        from apps.deploy.deployers import LocalDeployer

        return [str((LocalDeployer(server).node_root / "sites").resolve())]
    return [settings.DEPLOY_REMOTE_ROOT]


def roots_of(server) -> list[str]:
    return list(server.file_roots) or default_roots(server)


def clean_roots(values) -> list[str]:
    """Absolute, normalized and outside the system's directories; [] means the default (the sites root)."""
    if not isinstance(values, list | tuple):
        raise FileError("A list of directories is needed")
    out: list[str] = []
    for value in values:
        path = str(value).strip()
        if not path:
            continue
        if not path.startswith("/") or "\x00" in path:
            raise FileError(f"{path!r}: an absolute path is needed")
        path = posixpath.normpath(path)
        if path == "/" or any(inside(path, d) for d in SYSTEM_DIRS):
            raise PathDenied(f"{path}: system directories cannot be opened in the file manager")
        if path not in out:
            out.append(path)
    return out


def normalize(path, roots: list[str]) -> tuple[str, str]:
    """(path normalized as text, the root that holds it), or PathDenied."""
    if not isinstance(path, str) or not path.startswith("/") or "\x00" in path:
        raise PathDenied("An absolute path inside the allowed directories is needed")
    path = posixpath.normpath(path)
    for root in roots:
        if inside(path, root):
            return path, root
    raise PathDenied(f"{path} is outside the allowed directories ({', '.join(roots)})")


def valid_name(name) -> str:
    """One path component: no separators, not . or .., at most 255 characters."""
    if not isinstance(name, str) or not name or name in (".", "..") or "/" in name or "\x00" in name:
        raise FileError(f"{name!r} is not a valid file name")
    if len(name.encode()) > MAX_NAME:
        raise FileError("The name is too long")
    return name
