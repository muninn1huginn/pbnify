"""A placement's change applied to a built site: the preview's build and every deploy build of the donor.

The change is applied again on each build, from the revision's spec, so it follows the site as it changes: the
section is found by its heading, the new page is made from its template page as built now. Applying twice
changes nothing (the block is recognised as built, the menu link and the sitemap entry are added once).

Nothing public marks what a placement added: which pages it made is kept in REGISTRY, a dot-file of the build
that the node never serves (like the build's manifest).

Files are replaced, never written in place: a preview's build hard-links the files it did not change.
"""

import hashlib
import json
import os
import shutil
from dataclasses import dataclass, field
from datetime import date
from pathlib import Path

from django.db.models import F

from apps.builder.static_builder import MANIFEST

from . import markup
from .safety import UnsafeUrl

SITEMAP_GUESSES = ("sitemap.xml", "sitemap-pages.xml", "page-sitemap.xml", "sitemap1.xml")
REGISTRY = ".placements.json"  # {"pages": {"oolong/index.html": placement id}}: the pages placements made


def placement_pages(root: Path) -> dict[str, int]:
    """The pages of this build that placements made (file → placement id)."""
    path = root / REGISTRY
    return json.loads(path.read_text()).get("pages", {}) if path.is_file() else {}


def _claim(root: Path, rel: str, pid: int) -> None:
    pages = placement_pages(root)
    if pages.get(rel) != pid:
        write(root, REGISTRY, json.dumps({"pages": {**pages, rel: pid}}, sort_keys=True))


@dataclass
class Applied:
    changed: list[str] = field(default_factory=list)  # files, relative to the build
    notes: list[str] = field(default_factory=list)  # what happened that the operator should know
    problems: list[str] = field(default_factory=list)  # why it could not be applied


def inside(root: Path, rel: str) -> Path:
    target = (root / rel).resolve()
    if root.resolve() not in target.parents:
        raise UnsafeUrl(f"{rel} is outside the site")
    return target


def read(root: Path, rel: str) -> str:
    return inside(root, rel).read_text(encoding="utf-8", errors="replace")


def write(root: Path, rel: str, text: str) -> None:
    """Replace the file (a new inode): a hard-linked copy of the build keeps its own."""
    target = inside(root, rel)
    target.parent.mkdir(parents=True, exist_ok=True)
    tmp = target.with_name(f".{target.name}.lp-tmp")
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


def apply_change(root: Path, change: dict, pid: int, *, base_url: str, host: str) -> Applied:
    try:
        if change["kind"] == "insert":
            return _insert(root, change)
        if change["kind"] == "new_page":
            return _new_page(root, change, pid, base_url=base_url, host=host)
        return Applied(problems=[f"unknown change {change['kind']}"])
    except (OSError, UnsafeUrl, ValueError) as exc:
        return Applied(problems=[str(exc)])


def _insert(root: Path, change: dict) -> Applied:
    rel = change["file"]
    if not inside(root, rel).is_file():
        return Applied(problems=[f"{rel} is no longer in the site"])
    page = read(root, rel)
    new, how = markup.insert_block(page, change)
    out = Applied()
    if how == "end" and (change.get("section") or {}).get("id") != "end":
        out.notes.append(f"the section “{change['section'].get('heading') or change['section'].get('id')}” is gone: "
                         "placed at the end of the main text")  # fmt: skip
    if new != page:
        write(root, rel, new)
        out.changed.append(rel)
    return out


def _new_page(root: Path, change: dict, pid: int, *, base_url: str, host: str) -> Applied:
    out = Applied()
    rel = change["path"].strip("/") + "/index.html"
    target = inside(root, rel)
    if target.exists() and placement_pages(root).get(rel) != pid:
        return Applied(problems=[f"{change['path']} is already a page of the site"])
    if not inside(root, change["template_file"]).is_file():
        return Applied(problems=[f"the template page {change['template_file']} is no longer in the site"])
    write(root, rel, markup.new_page(read(root, change["template_file"]), change, base_url))
    _claim(root, rel, pid)
    out.changed.append(rel)
    if change.get("nav", "none") != "none":
        missing = 0
        for page_rel in html_files(root):
            page = read(root, page_rel)
            new = markup.menu_link(page, change["path"], change["nav_label"], change["nav"])
            if new is None:
                missing += 1
            elif new != page:
                write(root, page_rel, new)
                out.changed.append(page_rel)
        if missing:
            out.notes.append(f"{missing} page(s) have no {change['nav']} to link from")
    sitemap = _page_sitemap(root, host)
    if sitemap is None:
        out.notes.append("the site has no sitemap: the page is not listed in one")
    else:
        xml = read(root, sitemap)
        new = markup.sitemap_with(xml, base_url.rstrip("/") + change["path"], date.today().isoformat())
        if new != xml:
            write(root, sitemap, new)
            out.changed.append(sitemap)
    return out


def _page_sitemap(root: Path, host: str) -> str | None:
    """The sitemap of pages a new URL goes in: robots.txt's, else a usual name; through an index to its first."""
    robots = root / "robots.txt"
    named = markup.sitemap_paths(robots.read_text(errors="replace"), host) if robots.is_file() else []
    for rel in [*named, *SITEMAP_GUESSES]:
        try:
            path = inside(root, rel)
        except UnsafeUrl:
            continue
        if not path.is_file():
            continue
        xml = path.read_text(encoding="utf-8", errors="replace")
        if "</urlset>" in xml:
            return rel
        if "<sitemapindex" in xml:
            for child in markup.child_sitemaps(xml, host):
                try:
                    if inside(root, child).is_file():
                        return child
                except UnsafeUrl:
                    continue
    return None


def refresh_manifest(root: Path, changed: list[str]) -> None:
    """The build's manifest (file → sha256) after the overlay changed files."""
    path = root / MANIFEST
    if not path.is_file() or not changed:
        return
    manifest = json.loads(path.read_text())
    for rel in set(changed):
        manifest[rel] = hashlib.sha256((root / rel).read_bytes()).hexdigest()
    write(root, MANIFEST, json.dumps(dict(sorted(manifest.items())), indent=1))


def apply_live(site, root: Path, *, exclude: int | None = None) -> Applied:
    """Every placement in the donor's site, applied to a build of it (oldest first). Called by the deploy's build
    (apps.deploy.services.build) and for a preview's base (without the placement being previewed)."""
    from .models import Placement

    total = Applied()
    live = (
        Placement.objects.filter(donor_site=site, in_site=True, published_revision__isnull=False)
        .exclude(pk=exclude)
        .select_related("published_revision")
        .order_by(F("published_at").asc(nulls_last=True), "pk")  # the one being deployed last
    )
    for p in live:
        result = apply_change(root, p.published_revision.change, p.pk, base_url=site.base_url, host=site.domain.name)
        total.changed += result.changed
        total.notes += [f"link placement #{p.pk}: {n}" for n in result.notes]
        total.problems += [f"link placement #{p.pk}: {n}" for n in result.problems]
    refresh_manifest(root, total.changed)
    return total
