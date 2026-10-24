"""The pages a site serves, from its live build on the platform: what a source would hide and a destination
should be. Unknown (None) when the platform no longer has the build: the checks that need it are skipped."""

from django.conf import settings

from apps.builder.files import html_files
from apps.domains.models import domain_dir


def site_pages(site) -> set[str] | None:
    if not site.current_release:
        return None
    root = domain_dir(settings.BUILD_ROOT, site.domain.name) / site.current_release
    if not root.is_dir():
        return None
    out = set()
    for rel in html_files(root):
        if rel.startswith(".") or "/." in rel:
            continue
        out.add("/" + rel)
        if rel == "index.html" or rel.endswith("/index.html"):
            out.add("/" + rel.removesuffix("index.html"))  # served at its folder's address too
    return out
