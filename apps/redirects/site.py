"""The pages a site serves, from its live build on the platform: what a source would hide and a destination
should be, and every address its files answer at (what the Caddy snippet sorts the rules by, render.served).
Unknown (None) when the platform no longer has the build: the checks that need it are skipped, and the snippet
sends every request through every rule."""

from pathlib import Path

from django.conf import settings

from apps.builder.files import html_files
from apps.domains.models import domain_dir


def live_root(site) -> Path | None:
    if not site.current_release:
        return None
    root = domain_dir(settings.BUILD_ROOT, site.domain.name) / site.current_release
    return root if root.is_dir() else None


def site_served(site) -> frozenset[str] | None:
    """Every address the live release answers at, as Caddy's file matcher finds it (render.served)."""
    from .render import served

    if (root := live_root(site)) is None:
        return None
    return served(p.relative_to(root).as_posix() for p in root.rglob("*") if p.is_file())


def site_pages(site) -> set[str] | None:
    if (root := live_root(site)) is None:
        return None
    out = set()
    for rel in html_files(root):
        if rel.startswith(".") or "/." in rel:
            continue
        out.add("/" + rel)
        if rel == "index.html" or rel.endswith("/index.html"):
            out.add("/" + rel.removesuffix("index.html"))  # served at its folder's address too
    return out
