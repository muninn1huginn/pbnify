"""Resumable restore downloader.

Design:
- Network side: an asyncio loop in its own thread with N workers pulling from one queue. A slow
  file occupies one worker, never the whole run. No database access happens in this thread.
- Database side: the calling (job) thread submits work, receives results through a thread-safe
  queue, writes them in small batches, heartbeats and logs progress. WaybackFile rows are the source
  of truth, so a killed worker resumes from the rows that are still pending.
- Only what a page is made of is fetched (see content.py); bodies above the size cap are aborted
  while streaming; every request has an overall deadline (see cdx.archive_get).

Redirect handling follows wmd-straw's download_with_retry (StrawberryMaster & contributors, MIT).
"""

import asyncio
import logging
import queue
import re
import shutil
import threading
import time
from collections import Counter
from dataclasses import dataclass, field
from pathlib import Path
from urllib.parse import urljoin, urlsplit

import httpx
from django.conf import settings

from apps.infra import egress
from apps.infra.egress import AsyncPool

from .cdx import (
    PURPOSE,
    ArchiveUnavailable,
    Capture,
    ResponseTooLarge,
    archive_get,
    closest_capture,
    new_client,
    raw_url,
)
from .content import IMAGE, PAGE, SCRIPT, STYLE, kind_of
from .ids import local_relpath
from .models import WaybackFile, WaybackSnapshotPlan
from .requisites import WAYBACK_PREFIX, extract_assets, extract_links
from .scope import Scope, scope_for

log = logging.getLogger(__name__)
MAX_ATTEMPTS = 3
MAX_REDIRECTS = 5


def _archive_url(url: str) -> bool:
    """Redirects are followed only within the archive: the platform fetches nothing else on a page's say-so."""
    parts = urlsplit(url)
    host = (parts.hostname or "").lower()
    return parts.scheme == "https" and (host == "archive.org" or host.endswith(".archive.org"))


FLUSH_EVERY = 50  # results
FLUSH_SECONDS = 5.0
UNREFERENCED = "unreferenced: no restored page, stylesheet or script uses it"
# Image paths written as strings in scripts (rollovers, sliders): not attributes, so extract_assets misses them.
SCRIPT_IMAGE = re.compile(r"""["']([^"'\s<>]+\.(?:png|jpe?g|gif|webp|svg|ico|bmp|avif))["']""", re.I)


def raw_dir(plan: WaybackSnapshotPlan) -> Path:
    return settings.WAYBACK_ROOT / str(plan.pk) / "raw"


def _safe_target(root: Path, rel: str) -> Path:
    target = (root / rel).resolve()
    if root.resolve() not in target.parents and target != root.resolve():
        raise ValueError(f"path escapes the output directory: {rel}")
    return target


# --- tasks and results (plain data: they cross the thread boundary) ----------------------------
@dataclass(frozen=True)
class FileTask:
    pk: int
    file_id: str
    original_url: str
    timestamp: str
    mimetype: str


@dataclass(frozen=True)
class LookupTask:
    file_id: str
    url: str


@dataclass
class Outcome:
    pk: int
    status: str
    size: int | None = None
    error: str = ""
    assets: tuple[str, ...] = ()
    subdomains: tuple[str, ...] = ()


@dataclass
class Found:
    task: LookupTask
    capture: object | None


async def fetch_file(client: AsyncPool, task: FileTask, root: Path, scope: Scope) -> Outcome:
    url = raw_url(task.timestamp, task.original_url)
    try:
        for _ in range(MAX_REDIRECTS + 1):
            resp = await archive_get(client, url, max_bytes=scope.max_bytes)
            if resp.status_code in (301, 302, 303, 307, 308) and resp.headers.get("location"):
                url = urljoin(url, resp.headers["location"])
                if not _archive_url(url):
                    return Outcome(
                        task.pk, WaybackFile.Status.FAILED, error=f"redirect out of the archive: {url[:200]}"
                    )
                continue
            break
        else:
            return Outcome(task.pk, WaybackFile.Status.FAILED, error="too many redirects")
    except ResponseTooLarge as exc:
        return Outcome(task.pk, WaybackFile.Status.SKIPPED, error=f"too large: {exc}")
    except httpx.HTTPError as exc:
        return Outcome(task.pk, WaybackFile.Status.FAILED, error=str(exc)[:500])
    if resp.status_code == 404:
        return Outcome(task.pk, WaybackFile.Status.MISSING, error="404 in archive")
    if resp.status_code != 200:
        return Outcome(task.pk, WaybackFile.Status.FAILED, error=f"HTTP {resp.status_code}")
    mime = resp.headers.get("content-type", task.mimetype)
    if not scope.content_ok(task.original_url, mime, len(resp.content)):
        return Outcome(task.pk, WaybackFile.Status.SKIPPED, error=f"not page content: {mime[:60]}")
    try:
        target = _safe_target(root, local_relpath(task.file_id))
        target.parent.mkdir(parents=True, exist_ok=True)
        if target.is_dir():  # a file id that is also a directory: keep the directory form
            target = target / "index.html"
        target.write_bytes(resp.content)
    except (OSError, ValueError) as exc:
        return Outcome(task.pk, WaybackFile.Status.FAILED, error=f"write: {exc}"[:500])
    assets: tuple[str, ...] = ()
    subdomains: tuple[str, ...] = ()
    if kind_of(task.original_url, mime) in (PAGE, STYLE):
        text = resp.content.decode(resp.encoding or "utf-8", errors="replace")
        page_url = WAYBACK_PREFIX.sub("", task.original_url)
        assets = tuple(
            a for a in extract_assets(text, page_url)
            if scope.in_site_or_asset(a) and scope.wanted(a) and scope.content_ok(a)
        )  # fmt: skip
        # wmd-straw --recursive-subdomains style discovery: subdomains the pages link to.
        subdomains = tuple(h for h in (scope.subdomain_of_site(u) for u in extract_links(text, page_url)) if h)
    return Outcome(task.pk, WaybackFile.Status.SAVED, size=len(resp.content), assets=assets, subdomains=subdomains)


class Engine:
    """The async network side, running in its own thread; talks to the caller only through queues."""

    def __init__(self, root: Path, scope: Scope, lookup_timestamp: str, concurrency: int, routes=None):
        self.root, self.scope, self.lookup_timestamp = root, scope, lookup_timestamp
        # Read here, in the caller's (synchronous) thread: the event loop's thread may not touch the database.
        self.routes = routes if routes is not None else egress.routes_for(PURPOSE)
        # More addresses carry more requests at once: the per-address budgets, not the workers, are the limit.
        self.concurrency = min(settings.WAYBACK_MAX_CONCURRENCY, concurrency * len(self.routes))
        self.sent: Counter[str] = Counter()  # requests per route, after close()
        self.results: queue.Queue = queue.Queue()
        self._ready = threading.Event()
        self._loop: asyncio.AbstractEventLoop | None = None
        self._queue: asyncio.Queue | None = None
        self._workers: list[asyncio.Task] = []
        self._thread = threading.Thread(target=lambda: asyncio.run(self._main()), name="wayback-engine", daemon=True)

    def start(self) -> "Engine":
        self._thread.start()
        self._ready.wait()
        return self

    def submit(self, task) -> None:
        self._loop.call_soon_threadsafe(self._queue.put_nowait, task)

    def close(self, *, cancel: bool = False) -> None:
        if cancel:
            self._loop.call_soon_threadsafe(lambda: [w.cancel() for w in self._workers])
        else:
            for _ in range(self.concurrency):
                self.submit(None)
        self._thread.join(timeout=settings.WAYBACK_FILE_DEADLINE + 30)

    async def _main(self):
        self._loop = asyncio.get_running_loop()
        self._queue = asyncio.Queue()
        async with new_client(self.routes) as client:
            self._workers = [asyncio.create_task(self._worker(client)) for _ in range(self.concurrency)]
            self._ready.set()
            await asyncio.gather(*self._workers, return_exceptions=True)
            self.sent = client.sent

    async def _worker(self, client):
        while True:
            task = await self._queue.get()
            if task is None:
                return
            try:
                if isinstance(task, FileTask):
                    result = await fetch_file(client, task, self.root, self.scope)
                else:
                    result = Found(task, await closest_capture(client, task.url, self.lookup_timestamp))
            except ArchiveUnavailable as exc:
                result = exc
            except Exception as exc:  # noqa: BLE001 - never kill a worker; report the task as failed
                log.exception("wayback worker error")
                if isinstance(task, FileTask):
                    result = Outcome(task.pk, WaybackFile.Status.FAILED, error=f"{type(exc).__name__}: {exc}"[:500])
                else:
                    result = Found(task, None)
            self.results.put(result)


@dataclass
class Progress:
    total: int
    started: float = field(default_factory=time.monotonic)
    done: int = 0
    by_status: Counter = field(default_factory=Counter)
    last_log: float = 0.0

    def line(self) -> str:
        elapsed = max(1e-6, time.monotonic() - self.started)
        rate = self.done / elapsed * 60
        left = max(0, self.total - self.done)
        eta = f"{left / rate:.0f} min" if rate else "?"
        return f"{self.done}/{self.total} files {self.statuses()}, {rate:.0f}/min, ETA {eta}"

    def statuses(self) -> dict[str, int]:
        return {str(k): v for k, v in self.by_status.items()}

    def rate_per_min(self) -> float:
        return self.done / max(1e-6, time.monotonic() - self.started) * 60


def report_progress(plan, progress: "Progress") -> None:
    """Overall numbers from the DB (they survive restarts) plus this run's rate for the ETA."""
    from django.db.models import Count

    counts = {str(k): v for k, v in plan.files.values_list("status").annotate(n=Count("id"))}
    total = sum(counts.values())
    left = counts.get(WaybackFile.Status.PENDING, 0)
    rate = progress.rate_per_min()
    plan.set_progress(
        phase="download",
        files_total=total,
        files_done=total - left,
        by_status=counts,
        rate_per_min=round(rate, 1),
        eta_min=round(left / rate, 1) if rate > 0 else None,
    )


def _is_image(row) -> bool:
    return kind_of(row.original_url, row.mimetype) == IMAGE


def _pending_tasks(plan, *, images: bool | None = None) -> list[FileTask]:
    """images=False: everything but images; True: only images; None: all."""
    rows = (plan.files.filter(status=WaybackFile.Status.PENDING) | plan.files.filter(
        status=WaybackFile.Status.FAILED, attempts__lt=MAX_ATTEMPTS)).order_by("pk")  # fmt: skip
    if images is not None:
        rows = [r for r in rows if _is_image(r) == images]
    # Styles and scripts first, then pages, then the rest: a long run renders properly early on.
    rows = sorted(rows, key=lambda r: {STYLE: 0, SCRIPT: 0, PAGE: 1}.get(kind_of(r.original_url, r.mimetype), 2))
    return [FileTask(r.pk, r.file_id, r.original_url, r.timestamp, r.mimetype) for r in rows]


def referenced_files(plan: WaybackSnapshotPlan, scope: Scope, root: Path) -> set[str]:
    """File ids that the restored pages, stylesheets and scripts point to."""
    found: set[str] = set()
    for f in plan.files.filter(status=WaybackFile.Status.SAVED):
        kind = kind_of(f.original_url, f.mimetype)
        if kind not in (PAGE, STYLE, SCRIPT):
            continue
        path = root / local_relpath(f.file_id)
        if path.is_dir():
            path = path / "index.html"
        try:
            text = path.read_text(encoding="utf-8", errors="ignore")
        except OSError:
            continue
        base = WAYBACK_PREFIX.sub("", f.original_url)
        urls = extract_assets(text, base) if kind != SCRIPT else []
        for raw in SCRIPT_IMAGE.findall(text):
            # a path in a script file is usually relative to the page that runs it, not to the script
            urls += [urljoin(base, raw), urljoin(base, "/" + raw.lstrip("./"))]
        found.update(scope.file_id(u) for u in urls)
    return found


def _skip_unreferenced_images(plan: WaybackSnapshotPlan, scope: Scope, root: Path) -> None:
    """Archives list many images no page shows; skip those. Re-evaluated on every run."""
    refs = referenced_files(plan, scope, root)
    candidates = plan.files.filter(status__in=[WaybackFile.Status.PENDING, WaybackFile.Status.FAILED]) | (
        plan.files.filter(status=WaybackFile.Status.SKIPPED, error=UNREFERENCED)
    )
    skip, revive = [], []
    for f in candidates:
        if not _is_image(f):
            continue
        if f.file_id in refs and f.status == WaybackFile.Status.SKIPPED:
            revive.append(f.pk)
        elif f.file_id not in refs and f.status != WaybackFile.Status.SKIPPED:
            skip.append(f.pk)
    WaybackFile.objects.filter(pk__in=skip).update(status=WaybackFile.Status.SKIPPED, error=UNREFERENCED)
    WaybackFile.objects.filter(pk__in=revive).update(status=WaybackFile.Status.PENDING, attempts=0, error="")
    log.info("wayback %s: %d unreferenced images skipped, %d brought back", plan.source_host, len(skip), len(revive))


@dataclass
class LocalIndex:
    """What the cached CDX listing already answers, so it costs no request to archive.org."""

    by_file: dict[str, list[Capture]]  # file id -> its captures (any date): replaces per-file CDX lookups
    digest: dict[tuple[str, str], str]  # (timestamp, original) -> payload SHA-1: equal bytes are fetched once

    @classmethod
    def of(cls, plan: WaybackSnapshotPlan, scope: Scope) -> "LocalIndex":
        from .services import load_captures

        by_file: dict[str, list[Capture]] = {}
        digest: dict[tuple[str, str], str] = {}
        for c in load_captures(plan):
            if c.statuscode != "200":
                continue
            by_file.setdefault(scope.file_id(c.original), []).append(c)
            if c.digest:
                digest[(c.timestamp, c.original)] = c.digest
        return cls(by_file, digest)

    def closest(self, file_id: str, timestamp: str) -> Capture | None:
        """Like the CDX API's sort=closest: the capture nearest in time, before or after."""
        caps = self.by_file.get(file_id)
        if not caps:
            return None
        target = int((timestamp or "0").ljust(14, "0")[:14])
        return min(caps, key=lambda c: abs(int(c.timestamp.ljust(14, "0")[:14]) - target))


def _copy_saved(root: Path, src_rel: str, task: FileTask) -> Outcome:
    """A file whose bytes were already downloaded under another URL: copy instead of asking archive.org."""
    try:
        src = root / src_rel
        if src.is_dir():
            src = src / "index.html"
        target = _safe_target(root, local_relpath(task.file_id))
        target.parent.mkdir(parents=True, exist_ok=True)
        if target.is_dir():
            target = target / "index.html"
        shutil.copyfile(src, target)
        return Outcome(task.pk, WaybackFile.Status.SAVED, size=target.stat().st_size)
    except (OSError, ValueError) as exc:
        return Outcome(task.pk, WaybackFile.Status.FAILED, error=f"copy: {exc}"[:500])


def run_download(plan: WaybackSnapshotPlan, *, on_progress=None) -> dict:
    """Download pending files; transient failures get up to MAX_ATTEMPTS passes in the same run.

    With WAYBACK_ONLY_REFERENCED_IMAGES, pages, styles and scripts go first; images follow only if
    something restored uses them.
    """
    root = raw_dir(plan)
    root.mkdir(parents=True, exist_ok=True)
    scope = scope_for(plan)
    discovered: Counter[str] = Counter(plan.discovered_subdomains or {})
    index = LocalIndex.of(plan, scope)
    routes = egress.routes_for(PURPOSE)  # once per run: every pass shares the pool
    sent: Counter[str] = Counter()
    phases = [False, True] if settings.WAYBACK_ONLY_REFERENCED_IMAGES else [None]
    for images in phases:
        if images:
            _skip_unreferenced_images(plan, scope, root)
        for _ in range(MAX_ATTEMPTS):
            tasks = _pending_tasks(plan, images=images)
            if not tasks:
                break
            sent += _download_pass(plan, scope, root, tasks, discovered, on_progress, index, routes)
    plan.discovered_subdomains = dict(discovered.most_common(50))
    plan.save(update_fields=["discovered_subdomains", "updated_at"])
    counts = {s: plan.files.filter(status=s).count() for s in WaybackFile.Status.values}
    return {"files": counts, "dir": str(root), "discovered_subdomains": plan.discovered_subdomains,
            "requests_by_route": dict(sent)}  # fmt: skip


def _download_pass(
    plan,
    scope: Scope,
    root: Path,
    tasks: list[FileTask],
    discovered: Counter,
    on_progress,
    index: LocalIndex,
    routes: list,
) -> Counter:
    """One pass over the pending files; returns the requests sent per route."""
    known = set(plan.files.values_list("file_id", flat=True))
    # Same bytes under different URLs (WordPress ?ver= copies, mirrored images): fetch one, copy the rest.
    # Pages and stylesheets are always fetched: their links are read relative to their own URL.
    saved_by_digest = {
        d: local_relpath(fid)
        for fid, ts, url in plan.files.filter(status=WaybackFile.Status.SAVED).values_list(
            "file_id", "timestamp", "original_url"
        )
        if (d := index.digest.get((ts, url)))
    }
    leaders: dict[int, tuple[str, FileTask]] = {}  # pk of the one being fetched -> (digest, task)
    waiting: dict[str, list[FileTask]] = {}  # digest -> same-bytes tasks waiting for it
    lookup_budget = settings.WAYBACK_MAX_REQUISITE_LOOKUPS - plan.files.filter(origin="requisite").count()
    progress = Progress(total=len(tasks))
    engine = Engine(root, scope, plan.target_timestamp, settings.WAYBACK_CONCURRENCY, routes).start()
    outstanding = 0
    buffer: list[Outcome] = []
    last_flush = time.monotonic()

    def submit(task):
        nonlocal outstanding
        if isinstance(task, FileTask):
            d = index.digest.get((task.timestamp, task.original_url))
            if d and kind_of(task.original_url, task.mimetype) not in (PAGE, STYLE):
                if d in saved_by_digest:
                    settle(_copy_saved(root, saved_by_digest[d], task))
                    return
                if d in waiting:
                    waiting[d].append(task)
                    return
                waiting[d] = []
                leaders[task.pk] = (d, task)
        engine.submit(task)
        outstanding += 1

    def settle(outcome: Outcome):
        buffer.append(outcome)
        progress.done += 1
        progress.by_status[outcome.status] += 1

    def after_leader(outcome: Outcome):
        d, task = leaders.pop(outcome.pk)
        followers = waiting.pop(d, [])
        if outcome.status == WaybackFile.Status.SAVED:
            saved_by_digest[d] = local_relpath(task.file_id)
            for t in followers:
                settle(_copy_saved(root, saved_by_digest[d], t))
        elif followers:  # the first copy failed: the next one tries the network itself
            for t in followers:
                submit(t)

    def flush():
        nonlocal buffer, last_flush
        if buffer:
            rows = {f.pk: f for f in WaybackFile.objects.filter(pk__in=[o.pk for o in buffer])}
            for o in buffer:
                f = rows[o.pk]
                f.status, f.size, f.error = o.status, o.size, o.error
                f.attempts += 1
            WaybackFile.objects.bulk_update(rows.values(), ["status", "size", "error", "attempts"])
            buffer = []
        last_flush = time.monotonic()
        report_progress(plan, progress)
        if on_progress:
            on_progress(progress.done)
        if time.monotonic() - progress.last_log > 30:
            progress.last_log = time.monotonic()
            log.info("wayback %s: %s", plan.source_host, progress.line())

    def add_requisite(fid: str, cap: Capture):
        f, created = WaybackFile.objects.get_or_create(
            plan=plan, file_id=fid,
            defaults={"original_url": cap.original, "timestamp": cap.timestamp,
                      "mimetype": cap.mimetype, "origin": WaybackFile.Origin.REQUISITE},
        )  # fmt: skip
        if created:
            progress.total += 1
            submit(FileTask(f.pk, f.file_id, f.original_url, f.timestamp, f.mimetype))

    for task in tasks:
        submit(task)
    try:
        while outstanding:
            try:
                result = engine.results.get(timeout=1.0)
            except queue.Empty:
                if time.monotonic() - last_flush > FLUSH_SECONDS:
                    flush()
                continue
            outstanding -= 1
            if isinstance(result, ArchiveUnavailable):
                raise result
            if isinstance(result, Outcome):
                settle(result)
                if result.pk in leaders:
                    after_leader(result)
                discovered.update(result.subdomains)
                for asset in result.assets:
                    fid = scope.file_id(asset)
                    if fid in known:
                        continue
                    local = index.closest(fid, plan.target_timestamp)
                    if local is not None:  # already in the cached listing: no CDX request
                        known.add(fid)
                        if scope.content_ok(local.original, local.mimetype, local.size):
                            add_requisite(fid, local)
                        continue
                    if lookup_budget <= 0:
                        continue
                    known.add(fid)
                    lookup_budget -= 1
                    submit(LookupTask(fid, asset))
            elif isinstance(result, Found) and result.capture is not None:
                cap = result.capture
                if scope.content_ok(cap.original, cap.mimetype, cap.size):
                    add_requisite(result.task.file_id, cap)
            if len(buffer) >= FLUSH_EVERY or time.monotonic() - last_flush > FLUSH_SECONDS:
                flush()
    except BaseException:
        flush()  # keep what finished; in-flight files stay pending and resume next time
        engine.close(cancel=True)
        raise
    flush()
    engine.close()
    log.info("wayback %s: pass finished %s via %s", plan.source_host, progress.line(), dict(engine.sent))
    return engine.sent
