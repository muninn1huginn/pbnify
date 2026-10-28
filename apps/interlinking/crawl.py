"""A site's live release read from disk: its pages, their texts and their internal links, and what the release
answers for each link (a page, a redirect of the site's own rules, or nothing).

The release under BUILD_ROOT is what the site's node serves, file for file (apps.deploy.services.build_and_upload),
so nothing is fetched over the network: no request can be steered at another host, and a scan costs disk reads.
Links are resolved the way the node answers them: the site's live redirect rules first (apps.redirects, their
`live` copies), then the files (Caddy's file_server: "/x/" is x/index.html, "/x" a file, or a folder → "/x/").

Query strings: a static release serves the same file whatever the query, so "/a/?p=2" is the page "/a/"; the
query is kept on the link as written, minus the tracking parameters the settings name.
"""

import hashlib
import re
from collections import Counter
from dataclasses import dataclass, field
from datetime import timedelta
from pathlib import Path
from urllib.parse import parse_qsl, quote, unquote, urlencode, urljoin, urlsplit

from defusedxml import DefusedXmlException
from defusedxml.ElementTree import fromstring as parse_xml
from django.conf import settings
from django.utils import timezone

from apps.builder import regions
from apps.builder.dom import Node, parse
from apps.builder.files import OutsideSite, html_files, inside
from apps.cms.restored import url_path
from apps.domains.models import domain_dir
from apps.redirects import graph as rgraph
from apps.redirects.urls import destination_path
from apps.seo.text import Tokens, lang_of

from .models import InterlinkSettings, LinkPage

SCHEME = re.compile(r"^([a-z][a-z0-9+.-]*):", re.I)
PATH_SAFE = "/%:@!$&'()+,;=-._~"
NOT_PAGES = {"404.html"}
TERMS_KEPT = 300
MAX_SITEMAPS = 50
MAX_PAGE_BYTES = 5_000_000  # a page bigger than this is listed, not read


class NoRelease(Exception):
    """The site has no live release on disk to read."""


@dataclass
class Href:
    path: str  # decoded, "/" for the root
    query: str = ""
    external: bool = False

    @property
    def shown(self) -> str:
        return self.path + (f"?{self.query}" if self.query else "")


@dataclass
class Link:
    target: str  # as linked, normalised (path?query)
    anchor: str
    in_main: bool  # in the page's main text by its markup (not nav, header, footer, aside, furniture)
    in_content: bool = True  # and not the site's template: the same link on most pages (boilerplate())
    rel: str = ""
    count: int = 1
    status: int | None = None  # the first answer: 200, 30x, 404
    hops: int = 0
    final: str = ""  # the page path it ends on (or the external URL a redirect sends it to)


@dataclass
class Page:
    path: str
    file: str
    content_hash: str
    title: str = ""
    description: str = ""
    canonical: str = ""
    noindex: bool = False
    h1: str = ""
    headings: list = field(default_factory=list)
    terms: dict = field(default_factory=dict)
    words: int = 0
    lang: str = ""
    links: list[Link] = field(default_factory=list)
    external_links: int = 0
    reused: bool = False  # not parsed again: unchanged since the last scan


@dataclass
class Release:
    name: str
    root: Path
    pages: dict[str, Page]
    sitemap: set[str]
    sitemap_missing: list[str]  # listed in the sitemap, not served
    parsed: int = 0
    reused: int = 0


def release_root(site) -> tuple[str, Path]:
    if not site.current_release:
        raise NoRelease("The site has no live release yet: deploy it first")
    root = domain_dir(settings.BUILD_ROOT, site.domain.name) / site.current_release
    if not root.is_dir():
        raise NoRelease(f"The live release {site.current_release} is not on this host")
    return site.current_release, root


def _stripped(name: str, strip: list[str]) -> bool:
    return any(name == s or (s.endswith("_") and name.startswith(s)) for s in strip)


def normalize(href: str, base: str, host: str, strip: list[str] | None = None) -> Href | None:
    """An href of the page at `base` as a path of the site, Href(external=True) for another site, None for what
    is not a page address (an anchor, mailto:, javascript:, data:)."""
    href = (href or "").strip()
    if not href or href.startswith("#"):
        return None
    m = SCHEME.match(href)
    if m and m.group(1).lower() not in ("http", "https"):
        return None
    parts = urlsplit(urljoin(f"https://{host}{quote(base, safe=PATH_SAFE)}", href))
    netloc = (parts.hostname or "").lower()
    if netloc not in (host, f"www.{host}"):
        return Href(path=href, external=True)
    pairs = [(k, v) for k, v in parse_qsl(parts.query, keep_blank_values=True) if not _stripped(k, strip or [])]
    return Href(path=unquote(parts.path) or "/", query=urlencode(sorted(pairs)))


def file_of(root: Path, path: str) -> tuple[int, str]:
    """(status, page path) the files answer for a path: 200 and itself, 308 to "path/" for a folder, 404."""
    rel = path.lstrip("/")
    try:
        if path.endswith("/"):
            return (200, path) if inside(root, rel + "index.html").is_file() else (404, path)
        target = inside(root, rel)
    except OutsideSite:
        return 404, path
    if target.is_file():
        # Caddy serves "/x/index.html" as it is (200, no redirect): the page of "/x/", so a link to it counts there
        return 200, path[: -len("index.html")] if target.name == "index.html" else path
    if (target / "index.html").is_file():
        return 308, path + "/"
    return 404, path


class Resolver:
    """What the release answers for a path: the site's live redirect rules first, then its files."""

    def __init__(self, site, root: Path):
        from apps.redirects.models import RedirectRule

        self.root = root
        rules = [rgraph.Rule(str(r.pk), r.live["path"], r.live["destination"], r.live["status"], r.live["match"],
                             r.live.get("query", ""), r.live.get("policy", "preserve"))
                 for r in RedirectRule.objects.filter(site=site, live__isnull=False).only("pk", "live")]  # fmt: skip
        self.rules = rgraph.Index(rules)
        self.cache: dict[tuple[str, str], tuple[int, int, str]] = {}

    def __call__(self, path: str, query: str = "") -> tuple[int, int, str]:
        """(first status, redirects followed, final page path or external URL; "" for a loop)."""
        key = (path, query)
        if key not in self.cache:
            self.cache[key] = self._resolve(path, query)
        return self.cache[key]

    def _resolve(self, path: str, query: str) -> tuple[int, int, str]:
        found = rgraph.resolve(self.rules, path, query)
        if found is None:
            status, final = file_of(self.root, path)
            if status == 308:
                return status, 1, final if file_of(self.root, final)[0] == 200 else ""
            return status, 0, final
        rule, _ = found
        hops, loop = rgraph.follow(self.rules, rule)
        if loop:
            return rule.status, len(hops), ""
        dest = hops[-1][1]
        final = destination_path(dest)
        if final is None:
            return rule.status, len(hops), dest
        status, page = file_of(self.root, final)
        return rule.status, len(hops) + (status == 308), page if status in (200, 308) else ""


def sitemap_paths(root: Path, host: str) -> set[str]:
    """The paths the release's sitemaps list (robots.txt's Sitemap: lines, else /sitemap.xml; an index followed
    into the sitemaps it names, on this site only)."""
    names = []
    robots = root / "robots.txt"
    if robots.is_file():
        for line in robots.read_text(encoding="utf-8", errors="replace").splitlines():
            if line.lower().startswith("sitemap:"):
                href = normalize(line.split(":", 1)[1], "/", host)
                if href is not None and not href.external:
                    names.append(href.path)
    names = names or ["/sitemap.xml"]
    out, seen = set(), set()
    while names and len(seen) < MAX_SITEMAPS:
        name = names.pop(0)
        if name in seen:
            continue
        seen.add(name)
        try:
            target = inside(root, name.lstrip("/"))
            if not target.is_file():
                continue
            tree = parse_xml(target.read_bytes())
        except (OutsideSite, DefusedXmlException, SyntaxError, ValueError):
            continue
        index = tree.tag.endswith("sitemapindex")
        for loc in tree.iter():
            if not loc.tag.endswith("loc") or not (loc.text or "").strip():
                continue
            href = normalize(loc.text, "/", host)
            if href is None or href.external:
                continue
            if index:
                names.append(href.path)
            else:
                out.add(href.path)
    return out


def _anchor_of(a: Node) -> str:
    text = a.text()
    if not text:
        img = a.find("img")
        text = a.attrs.get("alt", "") if a.tag == "area" else img.attrs.get("alt", "") if img is not None else ""
    return " ".join(text.split())[:300]


def _meta(root: Node, name: str) -> str:
    for meta in root.find_all("meta"):
        if meta.attrs.get("name", "").lower() == name:
            return meta.attrs.get("content", "")
    return ""


def read_page(text: str, path: str, rel: str, host: str, locale: str, strip: list[str], digest: str) -> Page:
    """Everything the engine knows of a page from its HTML."""
    root = parse(text)
    page = Page(path=path, file=rel, content_hash=digest)
    title = root.find("title")
    page.title = " ".join(title.text().split())[:500] if title is not None else ""
    page.description = regions.head_value(root, text, "description")[:2000]
    page.noindex = "noindex" in _meta(root, "robots").lower()
    for link in root.find_all("link"):
        if "canonical" in link.attrs.get("rel", "").lower().split():
            href = normalize(link.attrs.get("href", ""), path, host)
            if href is not None and not href.external and href.path != path:
                page.canonical = href.path
            elif href is not None and href.external:
                page.canonical = link.attrs.get("href", "")[:1000]
            break
    html = root.find("html")
    page.lang = lang_of((html.attrs.get("lang") if html is not None else "") or locale)
    main = regions.main_content(root)
    for h in main.find_all("h1", "h2", "h3", "h4"):
        if (t := " ".join(h.text().split())) and not regions.skipped(h, main):
            page.headings.append([int(h.tag[1]), t[:300]])
    h1 = root.find("h1")
    page.h1 = " ".join(h1.text().split())[:500] if h1 is not None else ""
    body_text = main.text()
    tokens = Tokens(body_text, page.lang)
    page.words = len(tokens)
    counted = Counter(s for s, stop in zip(tokens.stems, tokens.stop, strict=True) if not stop)
    page.terms = dict(counted.most_common(TERMS_KEPT))
    links: dict[tuple, Link] = {}
    # <area href> too: old sites' menus are image maps, and search engines follow them (a menu, never the text)
    for a in (root.find("body") or root).find_all("a", "area"):
        href = normalize(a.attrs.get("href", ""), path, host, strip)
        if href is None:
            continue
        if href.external:
            page.external_links += 1
            continue
        in_content = a.tag == "a" and main.contains(a) and not regions.skipped(a, main)
        rel_attr = " ".join(a.attrs.get("rel", "").lower().split())[:100]
        key = (href.shown, _anchor_of(a), in_content, rel_attr)
        if key in links:
            links[key].count += 1
        else:
            links[key] = Link(target=href.shown, anchor=key[1], in_main=in_content, in_content=in_content,
                              rel=rel_attr)  # fmt: skip
    page.links = list(links.values())
    return page


def _from_row(row: LinkPage) -> Page:
    page = Page(path=row.path, file=row.file, content_hash=row.content_hash, title=row.title,
                description=row.description, canonical=row.canonical, noindex=row.noindex, h1=row.h1,
                headings=row.headings, terms=row.terms, words=row.words, lang=row.lang,
                external_links=row.external_links, reused=True)  # fmt: skip
    page.links = [Link(target=e.target_path, anchor=e.anchor, in_main=e.in_main, rel=e.rel, count=e.count)
                  for e in row.out_edges.all()]  # fmt: skip
    return page


TEMPLATE_SHARE = 0.5
TEMPLATE_MIN_PAGES = 4


def boilerplate(pages: dict[str, Page]) -> None:
    """A link with the same anchor on most pages is the site's template (a menu in a table layout, a "back to
    top"), wherever its markup puts it: it does not count as a link from the text."""
    if len(pages) < TEMPLATE_MIN_PAGES:
        for page in pages.values():
            for link in page.links:
                link.in_content = link.in_main
        return
    seen = Counter(
        (link.target, link.anchor.casefold())
        for page in pages.values()
        for link in {(x.target, x.anchor.casefold()): x for x in page.links if x.in_main}.values()
    )
    limit = max(3, TEMPLATE_SHARE * len(pages))
    for page in pages.values():
        for link in page.links:
            link.in_content = link.in_main and seen[(link.target, link.anchor.casefold())] < limit


def scan(site, *, full: bool = False, cfg: InterlinkSettings | None = None, heartbeat=None) -> Release:
    """The live release's pages, each parsed again only when its file changed, the settings' interval passed or
    `full` is asked; every link resolved again (a target may have gone since)."""
    cfg = cfg or InterlinkSettings.of(site)
    name, root = release_root(site)
    host = site.domain.name
    known = {} if full else {
        r.path: r for r in LinkPage.objects.filter(site=site).prefetch_related("out_edges")
    }  # fmt: skip
    fresh_after = timezone.now() - timedelta(hours=cfg.rescan_hours)
    pages: dict[str, Page] = {}
    parsed = reused = 0
    for n, rel in enumerate(html_files(root)):
        if rel in NOT_PAGES:
            continue
        target = root / rel
        if target.stat().st_size > MAX_PAGE_BYTES:
            continue
        data = target.read_bytes()
        path = url_path(rel)
        digest = hashlib.sha256(data).hexdigest()
        row = known.get(path)
        if row is not None and row.content_hash == digest and row.scanned_at >= fresh_after:
            page = _from_row(row)
            reused += 1
        else:
            text = data.decode("utf-8", errors="replace")
            page = read_page(text, path, rel, host, site.locale, cfg.strip_query or [], digest)
            parsed += 1
        pages[path] = page
        if heartbeat and n % 200 == 0:
            heartbeat()
    boilerplate(pages)
    resolve = Resolver(site, root)
    for page in pages.values():
        for link in page.links:
            path, _, query = link.target.partition("?")
            link.status, link.hops, link.final = resolve(path, query)
    listed = sitemap_paths(root, host)
    missing = sorted(p for p in listed if resolve(p)[0] == 404)
    return Release(name, root, pages, listed, missing, parsed, reused)
