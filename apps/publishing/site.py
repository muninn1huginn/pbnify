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
# The section's address: one of many, by the domain, so the network's sites do not share it
HUB_NAMES = ("blog", "articles", "posts", "journal", "notes", "news", "stories", "guides", "tips", "howto", "help",
             "library", "resources", "learn", "insights", "knowledge", "read", "updates", "digest", "column",
             "corner", "magazine", "advice", "faqs", "reviews", "explained", "basics", "handbook")  # fmt: skip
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


def url_style(root: Path) -> str:
    """How the site addresses its pages: "files" (help.html, most of a 1999 site) or "dirs" (/help/)."""
    files = [rel for rel in html_files(root) if rel != "404.html" and not rel.startswith(".")]
    as_files = sum(1 for rel in files if not rel.endswith("index.html"))
    return "files" if as_files * 2 > len(files) else "dirs"


def free_hub(root: Path, domain: str, style: str) -> str:
    """An address for the articles section the site does not use, chosen by the domain (sites differ), written
    as the site writes its addresses."""
    start = int(hashlib.sha256(domain.encode()).hexdigest(), 16) % len(HUB_NAMES)
    names = list(HUB_NAMES[start:] + HUB_NAMES[:start]) + [f"articles-{n}" for n in range(2, 100)]
    for name in names:
        if not (root / name).exists() and not (root / f"{name}.html").exists():
            return f"/{name}.html" if style == "files" else f"/{name}/"
    raise ValueError("No free address for the articles section")


def taken_slugs(root: Path, plan) -> set[str]:
    """Names a new post may not take: in the section's folder, or (posts as files) every page at the root."""
    if plan.urls == "files":
        return {p.stem for p in root.glob("*.html")} | {p.name for p in root.iterdir() if p.is_dir()}
    folder = root / plan.hub_path.strip("/")
    return {p.name for p in folder.iterdir() if p.is_dir()} if folder.is_dir() else set()


def limit(found: dict[str, str]) -> dict[str, str]:
    return dict(list(found.items())[:MAX_PAGES])
