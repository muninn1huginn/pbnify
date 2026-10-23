"""What a site has now, read from its build as it is deployed: its pages (for the article's links and to keep it
off topics the site covers), the addresses that are taken, where the articles section can go."""

import hashlib
import re
import shutil
from contextlib import contextmanager
from pathlib import Path

from django.conf import settings

from apps.builder.files import html_files
from apps.domains.models import domain_dir

TITLE = re.compile(r"<title[^>]*>(.*?)</title>", re.I | re.S)
HUB_NAMES = ("blog", "articles", "posts", "journal", "notes", "news", "stories", "guides")
MAX_PAGES = 60  # the site's pages offered to Claude for links


@contextmanager
def live_build(site):
    """The site's live build on the platform; when it is gone (pruned), the site built again, the same way a
    deploy builds it, and removed afterwards."""
    if site.current_release:
        live = domain_dir(settings.BUILD_ROOT, site.domain.name) / site.current_release
        if live.is_dir():
            yield live
            return
    from apps.deploy import services as deploy

    result = deploy.build(site, f"publishing-{site.pk}")
    try:
        if result.problems:
            raise ValueError("The site does not build: " + "; ".join(result.problems[:5]))
        yield Path(result.path)
    finally:
        shutil.rmtree(result.path, ignore_errors=True)


def url_path(rel: str) -> str:
    return "/" + rel.removesuffix("index.html")


def pages(root: Path) -> list[dict]:
    """[{"path", "title"}] of the site's pages (not its 404 or hidden files), home first."""
    out = []
    for rel in html_files(root):
        if rel == "404.html" or rel.startswith(".") or "/." in rel:
            continue
        head = (root / rel).read_text(encoding="utf-8", errors="replace")[:20000]
        m = TITLE.search(head)
        title = re.sub(r"\s+", " ", m.group(1)).strip() if m else ""
        out.append({"path": url_path(rel), "title": title})
    return sorted(out, key=lambda p: (p["path"] != "/", p["path"].count("/"), p["path"]))


def link_targets(found: list[dict], *, exclude: set[str] = frozenset()) -> dict[str, str]:
    """{path: title} Claude may link to: content pages with a title, the shallowest first."""
    return {p["path"]: p["title"] for p in found if p["title"] and p["path"] not in exclude}


def free_hub(root: Path, domain: str) -> str:
    """An address for the articles section the site does not use, chosen by the domain (sites differ)."""
    start = int(hashlib.sha256(domain.encode()).hexdigest(), 16) % len(HUB_NAMES)
    for name in HUB_NAMES[start:] + HUB_NAMES[:start]:
        if not (root / name).exists():
            return f"/{name}/"
    n = 2
    while (root / f"articles-{n}").exists():
        n += 1
    return f"/articles-{n}/"


def taken_slugs(root: Path, hub: str) -> set[str]:
    folder = root / hub.strip("/")
    return {p.name for p in folder.iterdir() if p.is_dir()} if folder.is_dir() else set()


def limit(found: dict[str, str]) -> dict[str, str]:
    return dict(list(found.items())[:MAX_PAGES])
