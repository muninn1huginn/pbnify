"""The live check after a deploy, and the daily one: the HTML a visitor gets, not the build.

On a real server the site is fetched over HTTPS (its own domain: the platform's site, not an address from a
person); on a fake server the activated release is read from the node's directory, exactly what Caddy serves.
"""

from dataclasses import dataclass
from pathlib import Path
from urllib.parse import urljoin, urlsplit

import httpx
from django.conf import settings
from django.utils import timezone

from apps.core import http
from apps.deploy.deployers import get_deployer

from . import markup
from .checks import stylesheets, viewport
from .dom import parse
from .models import Placement, PlacementVerification

MAX_LINKS = 25  # internal links of the page checked
OTHER_PAGES = 3  # pages besides the placement's, from the sitemap


@dataclass
class Fetched:
    status: int | None
    text: str = ""
    error: str = ""


class SiteFetcher:
    """GET a path of the site as visitors get it."""

    def __init__(self, site):
        self.site = site
        self.host = site.domain.name
        self.local: Path | None = None
        if site.server.provider.is_fake:
            self.local = Path(get_deployer(site.server).site_root(self.host)) / "current"
        self.client = None if self.local else httpx.Client(
            timeout=settings.HEALTHCHECK_TIMEOUT, transport=http.TRANSPORT_OVERRIDE,
            headers={"User-Agent": http.USER_AGENT})  # fmt: skip

    def close(self):
        if self.client is not None:
            self.client.close()

    def get(self, path: str) -> Fetched:
        if self.local is not None:
            root = self.local.resolve()
            target = (root / path.lstrip("/").split("?")[0]).resolve()
            if target.is_dir():
                target = target / "index.html"
            if root not in target.parents or not target.is_file():
                return Fetched(404)
            return Fetched(200, target.read_text(encoding="utf-8", errors="replace"))
        url = f"https://{self.host}{path}"
        try:
            for _ in range(4):  # redirects on the site's own host only
                resp = self.client.get(url)
                location = resp.headers.get("location")
                if resp.is_redirect and location:
                    url = urljoin(url, location)
                    if urlsplit(url).hostname not in (self.host, f"www.{self.host}"):
                        return Fetched(resp.status_code, error=f"redirects off the site to {url}")
                    continue
                return Fetched(resp.status_code, resp.text)
        except httpx.HTTPError as exc:
            return Fetched(None, error=str(exc))
        return Fetched(None, error="too many redirects")


def _check(checks: list, code: str, ok: bool, detail: str = "") -> bool:
    checks.append({"code": code, "ok": bool(ok), "detail": detail})
    return bool(ok)


def _links(root, path: str, host: str) -> tuple[list[str], list[str]]:
    """(stylesheets, internal page links) of a page, as paths."""
    css, links = [], []
    for node in root.iter():
        if node.tag == "link" and "stylesheet" in node.attrs.get("rel", "").lower() and node.attrs.get("href"):
            css.append(node.attrs["href"])
        elif node.tag == "a" and node.attrs.get("href"):
            links.append(node.attrs["href"])

    def local(href):
        url = urlsplit(urljoin(f"https://{host}{path}", href))
        if url.scheme not in ("http", "https") or url.hostname not in (host, f"www.{host}"):
            return None
        return url.path or "/"

    return ([p for p in map(local, css) if p], list(dict.fromkeys(p for p in map(local, links) if p)))


def verify(placement: Placement) -> PlacementVerification:
    """Check the live site against the published revision and record what was found."""
    site = placement.donor_site
    revision = placement.published_revision
    change = revision.change
    path = revision.page
    fetcher = SiteFetcher(site)
    checks: list[dict] = []
    v = PlacementVerification(placement=placement, revision=revision, release=site.current_release, url=path)
    try:
        page = fetcher.get(path)
        v.http_status = page.status
        _check(checks, "http_200", page.status == 200, page.error or f"HTTP {page.status}")
        root = parse(page.text)
        links = [a for a in root.find_all("a") if a.attrs.get("href") == change["url"]]
        anchored = [a for a in links if a.text() == change["anchor"]]
        v.anchor_found = _check(checks, "anchor", bool(anchored), f"{len(anchored)} link(s) with the anchor")
        v.url_valid = _check(checks, "url", len(links) == 1, f"{len(links)} link(s) to {change['url']}")
        rel_ok = all(set(a.attrs.get("rel", "").split()) == set(change["rel"].split()) for a in anchored)
        label_ok = not change["label"] or change["label"] in root.text()  # an editorial link has no label
        label = ("shown" if label_ok else "missing") if change["label"] else "none (editorial)"
        v.disclosure_valid = _check(checks, "disclosure", bool(anchored) and rel_ok and label_ok,
                                    f"rel {'as set' if rel_ok else 'wrong'}, label {label}")  # fmt: skip
        if change["kind"] == "insert":
            blocks = [n for n in root.iter() if n.attrs.get(markup.MARKER) == str(placement.pk)]
            html_ok = len(blocks) == 1 and blocks[0].end > blocks[0].start and bool(root.find("body"))
            v.html_valid = _check(checks, "html", html_ok, f"{len(blocks)} block(s) of this placement")
        else:
            h1s = root.find_all("h1")
            html_ok = len(h1s) == 1 and h1s[0].text() == change["title"] and bool(root.find("title"))
            v.html_valid = _check(checks, "html", html_ok, f"{len(h1s)} H1")
        css, internal = _links(root, path, site.domain.name)
        bad_css = [c for c in css if fetcher.get(c).status != 200]
        home = parse(fetcher.get("/").text) if path != "/" else root
        same_look = stylesheets(root) == stylesheets(home) and viewport(root) == viewport(home)
        looks = (
            f"{len(css)} stylesheet(s), as on the home page" if same_look else "stylesheets differ from the home page"
        )
        v.css_valid = _check(checks, "css", not bad_css and same_look, ", ".join(bad_css) or looks)
        bad_links = [href for href in internal[:MAX_LINKS] if fetcher.get(href).status != 200]
        v.links_valid = _check(
            checks,
            "links",
            not bad_links,
            ", ".join(bad_links[:5]) or f"{min(len(internal), MAX_LINKS)} link(s) answer",
        )
        if change["kind"] == "new_page":
            if change.get("nav", "none") != "none":
                region = markup.region(home, change["nav"])
                ours = [a for a in region.find_all("a") if a.attrs.get("href") == change["path"]] if region else []
                v.navigation_valid = _check(checks, "navigation", len(ours) == 1,
                                            f"{len(ours)} link(s) in the home page's {change['nav']}")  # fmt: skip
            sitemap = _live_sitemap(fetcher, site.domain.name)
            loc = site.base_url.rstrip("/") + change["path"]
            v.sitemap_valid = _check(checks, "sitemap", sitemap is not None and f"<loc>{loc}</loc>" in sitemap,
                                     "listed" if sitemap and loc in sitemap else "not listed")  # fmt: skip
        others = ["/", *[p for p in internal if p not in ("/", path)][:OTHER_PAGES]]
        broken = [p for p in others if fetcher.get(p).status != 200]
        v.others_valid = _check(checks, "other_pages", not broken, ", ".join(broken) or f"{len(others)} page(s) answer")
    finally:
        fetcher.close()
    v.checks = checks
    v.ok = all(c["ok"] for c in checks)
    v.checked_at = timezone.now()
    v.save()
    Placement.objects.filter(pk=placement.pk).update(last_verified_at=v.checked_at)
    _notify(placement, v)
    return v


def _notify(placement: Placement, v: PlacementVerification) -> None:
    """A published link that fails its live check is an incident until a check passes again."""
    from apps.notifications.events import emit, resolve

    if v.ok:
        resolve("link_placement.verify_failed", obj=placement)
    else:
        failed = "; ".join(f"{c['code']}: {c.get('detail', '')}" for c in v.checks if not c["ok"])
        emit("link_placement.verify_failed", obj=placement, message=failed[:1000],
             title=f"Live check failed: {placement.donor_site} → «{placement.anchor_text}»")  # fmt: skip


def _live_sitemap(fetcher: SiteFetcher, host: str) -> str | None:
    robots = fetcher.get("/robots.txt")
    named = markup.sitemap_paths(robots.text, host) if robots.status == 200 else []
    for rel in [*named, "sitemap.xml"]:
        got = fetcher.get("/" + rel)
        if got.status != 200:
            continue
        if "<sitemapindex" in got.text:
            for child in markup.child_sitemaps(got.text, host):
                sub = fetcher.get("/" + child)
                if sub.status == 200:
                    return sub.text
        return got.text
    return None
