"""Files of a build on disk: paths kept inside it, files replaced (never written in place), the manifest kept true.

A preview's build hard-links the files it did not change (link_tree), so every write replaces the file with a new
inode: the build it was linked from keeps its own. Everything that changes a built site after the builder (link
placements, content edits) goes through here.
"""

import hashlib
import json
import os
import shutil
from pathlib import Path

from .static_builder import MANIFEST


class OutsideSite(ValueError):
    """A path that would leave the build's directory."""


def inside(root: Path, rel: str) -> Path:
    target = (root / rel).resolve()
    if root.resolve() not in target.parents:
        raise OutsideSite(f"{rel} is outside the site")
    return target


def read(root: Path, rel: str) -> str:
    return inside(root, rel).read_text(encoding="utf-8", errors="replace")


def write(root: Path, rel: str, text: str) -> None:
    """Replace the file (a new inode): a hard-linked copy of the build keeps its own."""
    target = inside(root, rel)
    target.parent.mkdir(parents=True, exist_ok=True)
    tmp = target.with_name(f".{target.name}.tmp")
    tmp.write_text(text, encoding="utf-8")
    os.replace(tmp, target)


def link_tree(src: Path, dst: Path) -> None:
    """A copy of a build that shares the unchanged files' data (hard links, or copies across file systems)."""

    def link(s, d):
        try:
            os.link(s, d)
        except OSError:
            shutil.copy2(s, d)

    shutil.copytree(src, dst, copy_function=link)


def html_files(root: Path) -> list[str]:
    return sorted(p.relative_to(root).as_posix() for p in root.rglob("*.html") if p.is_file())


def refresh_manifest(root: Path, changed: list[str]) -> None:
    """The build's manifest (file → sha256) after the overlay changed files."""
    path = root / MANIFEST
    if not path.is_file() or not changed:
        return
    manifest = json.loads(path.read_text())
    for rel in set(changed):
        manifest[rel] = hashlib.sha256((root / rel).read_bytes()).hexdigest()
    write(root, MANIFEST, json.dumps(dict(sorted(manifest.items())), indent=1))
