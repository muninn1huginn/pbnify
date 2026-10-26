"""The Source layer: the live site read once, politely and safely, into an immutable snapshot on disk.

- Every request: http(s) only, public addresses only (checked at each connection: apps.seo.fetch), every
  redirect checked again and kept on the source's own host, a size cap per file and per job, a pace per source.
  No login, no cookies kept, nothing that gets past a block: a 401/403/429 is reported, not worked around.
- Files are stored once by their SHA-256 (objects/) and linked into the snapshot tree where the site's own URLs
  put them (apps.wayback.scope: the same layout the Wayback cleanup rewrites links from).
- The snapshot is never written to after the import: every build starts from it (apps.migration.build).
"""

import hashlib
import json
import os
import re
import time
from collections import deque
from dataclasses import dataclass
from pathlib import Path
from urllib.parse import urljoin, urlsplit, urlunsplit

import httpx
from django.conf import settings

from apps.seo.fetch import public_host, public_transport
from apps.wayback.downloader import _safe_target
from apps.wayback.ids import local_relpath
from apps.wayback.requisites import extract_assets, extract_links
from apps.wayback.scope import Scope

from . import render
from .models import MigrationAsset, MigrationJob, MigrationPage

USER_AGENT = "PBNify-Migration/1.0 (+site owner's own migration)"
REDIRECTS = 5
TIMEOUT = 20
PAGE_EXTS = {"", ".html", ".htm", ".php", ".asp", ".aspx", ".jsp"}
LOC_RE = re.compile(r"<loc>\s*([^<\s]+)\s*</loc>", re.I)
FORM_RE = re.compile(r"<form\b", re.I)
PASSWORD_RE = re.compile(r"""type\s*=\s*["']?password""", re.I)
API_RE = re.compile(r"""\bfetch\(|XMLHttpRequest|axios\.|["']/(?:api|wp-json|graphql)\b""", re.I)
SCRIPT_RE = re.compile(r"<script\b", re.I)
TAG_RE = re.compile(r"<[^>]+>")


class SourceError(Exception):
    pass


def job_dir(job: MigrationJob) -> Path:
    return Path(settings.MIGRATION_ROOT) / str(job.site_id)


def snapshot_dir(job: MigrationJob) -> Path:
    return job_dir(job) / "snapshot"


def scope_of(job: MigrationJob) -> Scope:
    return Scope(host=job.source_host, max_bytes=settings.MIGRATION_FILE_BYTES)


def normalize(url: str) -> str:
    """No fragment; the path as given: the same page is one row."""
    p = urlsplit(url)
    return urlunsplit((p.scheme.lower(), p.netloc.lower(), p.path or "/", p.query, ""))


def is_page(url: str) -> bool:
    return Path(urlsplit(url).path).suffix.lower() in PAGE_EXTS


@dataclass
class Fetched:
    url: str  # after redirects
    status: int
    content_type: str
    body: bytes


class Fetcher:
    """One source's client: safe, paced, capped. `budget` is what the job may still download."""

    def __init__(self, job: MigrationJob):
        self.job, self.host = job, job.source_host
        self.pause = 1 / max(settings.MIGRATION_REQUESTS_PER_SECOND, 0.1)
        self._last = 0.0
        self.client = httpx.Client(timeout=TIMEOUT, transport=public_transport(), trust_env=False,
                                   headers={"User-Agent": USER_AGENT}, follow_redirects=False)  # fmt: skip

    def close(self):
        self.client.close()

    def _pace(self):
        wait = self._last + self.pause - time.monotonic()
        if wait > 0:
            time.sleep(wait)
        self._last = time.monotonic()

    def get(self, url: str) -> Fetched:
        for _ in range(REDIRECTS + 1):
            parts = urlsplit(url)
            if parts.scheme not in ("http", "https") or not parts.hostname or parts.username or parts.password:
                raise SourceError("not a plain http(s) address")
            if not public_host(parts.hostname):
                raise SourceError(f"{parts.hostname} is not on the public internet")
            self._pace()
            with self.client.stream("GET", url) as resp:
                if resp.is_redirect and resp.headers.get("location"):
                    url = urljoin(url, resp.headers["location"])
                    continue
                if resp.status_code in (401, 403, 407, 429):
                    raise SourceError(f"the source refused ({resp.status_code}): not worked around")
                left = settings.MIGRATION_MAX_BYTES - self.job.bytes_downloaded
                cap = min(settings.MIGRATION_FILE_BYTES, left)
                body = b""
                for chunk in resp.iter_bytes():
                    body += chunk
                    if len(body) > cap:
                        raise SourceError("too large" if cap == settings.MIGRATION_FILE_BYTES else
                                          "the job's download limit is reached")  # fmt: skip
                self.job.bytes_downloaded += len(body)
                return Fetched(str(resp.url), resp.status_code, resp.headers.get("content-type", ""), body)
        raise SourceError("too many redirects")


def store(job: MigrationJob, rel: str, body: bytes) -> str:
    """The file into the snapshot at `rel`, kept once by its hash. -> sha256."""
    sha = hashlib.sha256(body).hexdigest()
    obj = job_dir(job) / "objects" / sha[:2] / sha
    if not obj.exists():
        obj.parent.mkdir(parents=True, exist_ok=True)
        tmp = obj.with_suffix(".part")
        tmp.write_bytes(body)
        tmp.replace(obj)
    target = _safe_target(snapshot_dir(job), rel)
    target.parent.mkdir(parents=True, exist_ok=True)
    if target.exists():
        target.unlink()
    try:
        os.link(obj, target)  # the same bytes on disk once
    except OSError:
        target.write_bytes(body)
    return sha


def _mark(model, row, **fields) -> None:
    model.objects.filter(pk=row.pk).update(**fields)


def text_of(html: str) -> str:
    html = re.sub(r"(?is)<(script|style|noscript)\b.*?</\1>", " ", html)
    return " ".join(TAG_RE.sub(" ", html).split())


def analyze(job: MigrationJob, fetcher: Fetcher) -> dict:
    """What the source is before anything is copied: reachable, its sitemap, what will not move (forms, logins,
    an API), whether its pages are written by JavaScript (the isolated renderer opens those, if it is on)."""
    home = fetcher.get(job.source_url)
    if home.status >= 400:
        raise SourceError(f"the home page answered {home.status}")
    if urlsplit(home.url).hostname != job.source_host:
        raise SourceError(f"the site redirects to another host ({urlsplit(home.url).hostname})")
    html = home.body.decode("utf-8", "replace")
    words = len(text_of(html).split())
    scripts = len(SCRIPT_RE.findall(html))
    sitemap = sitemap_urls(job, fetcher)
    js_rendered = words < 80 and scripts >= 3
    rendering = job.render_js and render.enabled()
    return {
        "home": home.url, "sitemap_urls": len(sitemap),
        "forms": len(FORM_RE.findall(html)), "logins": bool(PASSWORD_RE.search(html)),
        "uses_api": bool(API_RE.search(html)), "scripts": scripts,
        "js_rendered": js_rendered, "renderer_available": render.enabled(),
        "will_not_move": [w for w, on in (
            ("forms (they post to the old server)", FORM_RE.search(html)),
            ("sign-in", PASSWORD_RE.search(html)),
            ("calls to an API or backend", API_RE.search(html)),
            ("pages written by JavaScript (turn on rendering)", js_rendered and not rendering),
        ) if on],
    }  # fmt: skip


def sitemap_urls(job: MigrationJob, fetcher: Fetcher, limit: int = 3) -> list[str]:
    """The source's sitemap (and the sitemaps it lists, a level deep): its pages on its own host."""
    found, queue, seen = [], [urljoin(job.source_url, "/sitemap.xml")], set()
    while queue and len(seen) < limit + 1:
        url = queue.pop(0)
        seen.add(url)
        try:
            got = fetcher.get(url)
        except SourceError:
            continue
        if got.status != 200:
            continue
        for loc in LOC_RE.findall(got.body.decode("utf-8", "replace")):
            if urlsplit(loc).hostname != job.source_host:
                continue
            (queue if loc.endswith(".xml") and loc not in seen else found).append(loc)
    return found


def crawl(job: MigrationJob, fetcher: Fetcher, sitemap: list[str], stats: dict | None = None) -> int:
    """The pages: the sitemap's and those linked from the pages, on the source's host, up to max_pages. Each
    page fetched here is stored as it is (no second request later); which ones the site gets is the operator's
    selection, applied to the assets and the build.

    With rendering on (job.render_js and a renderer configured), a page that answered is also opened by the isolated
    renderer: its DOM without scripts is what is stored, and its links are followed. A render that fails keeps the
    page as fetched, the reason in its error ("render: ..."). `stats` gets what rendering did."""
    scope = scope_of(job)
    rendering = job.render_js and render.enabled()
    stats = stats if stats is not None else {}
    if rendering:
        stats.update(rendered=0, render_failed=0, scripts_removed=0, blocked=[])
    limit = min(job.max_pages, settings.MIGRATION_MAX_PAGES)
    queue = deque(dict.fromkeys([normalize(job.source_url), *map(normalize, sitemap)]))
    seen: set[str] = set()
    while queue and len(seen) < limit:
        url = queue.popleft()
        if url in seen or not scope.in_site(url) or not is_page(url):
            continue
        seen.add(url)
        page, _ = MigrationPage.objects.get_or_create(job=job, url=url)
        try:
            got = fetcher.get(url)
        except SourceError as exc:
            _mark(MigrationPage, page, status=MigrationPage.Status.FAILED, error=str(exc)[:500])
            continue
        if got.status >= 400 or "html" not in got.content_type:
            _mark(
                MigrationPage,
                page,
                status=MigrationPage.Status.FAILED,
                http_status=got.status,
                error=f"{got.status} {got.content_type}"[:500],
            )
            continue
        body, note = got.body, ""
        if rendering:
            fetcher._pace()  # the renderer's requests to the source count against the same pace
            try:
                out = render.render(job, url)
            except render.RenderError as exc:
                note = f"render: {exc}"[:500]
                stats["render_failed"] += 1
            else:
                html, removed = render.static(out.html)
                body = html.encode()
                stats["rendered"] += 1
                stats["scripts_removed"] += removed
                stats["blocked"] = [*stats["blocked"], *out.blocked][:50]
        rel = local_relpath(scope.file_id(url))  # /about/ -> about/index.html, as the Wayback layout has it
        sha = store(job, rel, body)
        _mark(
            MigrationPage,
            page,
            status=MigrationPage.Status.SAVED,
            path=rel,
            sha256=sha,
            size=len(body),
            http_status=got.status,
            error=note,
        )
        html = body.decode("utf-8", "replace")
        for link in extract_links(html, url):
            link = normalize(link)
            if link not in seen and scope.in_site(link) and is_page(link):
                queue.append(link)
    return len(seen)


def download_assets(job: MigrationJob, fetcher: Fetcher) -> dict:
    """What the saved pages are made of (CSS, JS, images, srcset, fonts, media; what CSS files pull in too), from
    the source's host and the library CDNs the cleanup serves locally. A missing file is reported, not fatal."""
    scope = scope_of(job)
    root = snapshot_dir(job)
    pending = deque()
    for page in job.pages.filter(status=MigrationPage.Status.SAVED, selected=True):
        html = (root / page.path).read_text(encoding="utf-8", errors="replace")
        pending.extend(extract_assets(html, page.url))
    done, ok, failed = set(), 0, 0
    while pending:
        url = normalize(pending.popleft())
        if url in done or not scope.in_site_or_asset(url) or (is_page(url) and scope.in_site(url)):
            continue
        done.add(url)
        asset, _ = MigrationAsset.objects.get_or_create(job=job, url=url)
        if asset.ok:
            ok += 1
            continue
        try:
            got = fetcher.get(url)
            if got.status >= 400:
                raise SourceError(f"answered {got.status}")
        except SourceError as exc:
            _mark(MigrationAsset, asset, ok=False, error=str(exc)[:500])
            failed += 1
            continue
        rel = local_relpath(scope.file_id(url))
        sha = store(job, rel, got.body)
        _mark(
            MigrationAsset,
            asset,
            ok=True,
            path=rel,
            sha256=sha,
            size=len(got.body),
            content_type=got.content_type[:100],
            error="",
        )
        ok += 1
        if "css" in got.content_type or rel.endswith(".css"):
            pending.extend(extract_assets(got.body.decode("utf-8", "replace"), url))  # url(), @import
    return {"assets": ok, "assets_failed": failed}


def seal(job: MigrationJob) -> str:
    """The snapshot's manifest (path -> sha256) and its hash: what every build is made from."""
    rows = {p.path: p.sha256 for p in job.pages.filter(status=MigrationPage.Status.SAVED)}
    rows |= {a.path: a.sha256 for a in job.assets.filter(ok=True)}
    manifest = json.dumps(dict(sorted(rows.items())), separators=(",", ":"))
    (job_dir(job) / "snapshot.json").write_text(manifest)
    return hashlib.sha256(manifest.encode()).hexdigest()
