"""Resumable downloader: WaybackFile rows are the queue, processed in batches.

Network part is async (bounded concurrency, shared archive.org limiter); DB writes happen between
batches in sync code, so the worker can be killed at any point and resumes from pending rows.
Redirect handling follows wmd-straw's download_with_retry (StrawberryMaster & contributors, MIT).
"""

import asyncio
import logging
from collections import Counter
from dataclasses import dataclass
from pathlib import Path
from urllib.parse import urljoin

import httpx
from django.conf import settings

from .cdx import ArchiveUnavailable, archive_get, closest_capture, new_client, raw_url
from .ids import is_html_path, local_relpath
from .models import WaybackFile, WaybackSnapshotPlan
from .requisites import WAYBACK_PREFIX, extract_assets, extract_links
from .scope import Scope, scope_for

log = logging.getLogger(__name__)
BATCH = 100
MAX_ATTEMPTS = 3
MAX_REDIRECTS = 5


@dataclass
class Outcome:
    pk: int
    status: str
    size: int | None = None
    error: str = ""
    assets: tuple[str, ...] = ()
    subdomains: tuple[str, ...] = ()


def raw_dir(plan: WaybackSnapshotPlan) -> Path:
    return settings.WAYBACK_ROOT / str(plan.pk) / "raw"


def _safe_target(root: Path, rel: str) -> Path:
    target = (root / rel).resolve()
    if root.resolve() not in target.parents and target != root.resolve():
        raise ValueError(f"path escapes the output directory: {rel}")
    return target


async def fetch_one(client: httpx.AsyncClient, f: WaybackFile, root: Path, scope: Scope) -> Outcome:
    url = raw_url(f.timestamp, f.original_url)
    try:
        for _ in range(MAX_REDIRECTS + 1):
            resp = await archive_get(client, url)
            if resp.status_code in (301, 302, 303, 307, 308) and resp.headers.get("location"):
                url = urljoin(url, resp.headers["location"])
                continue
            break
        else:
            return Outcome(f.pk, WaybackFile.Status.FAILED, error="too many redirects")
    except ArchiveUnavailable:
        raise
    except httpx.HTTPError as exc:
        return Outcome(f.pk, WaybackFile.Status.FAILED, error=str(exc)[:500])
    if resp.status_code == 404:
        return Outcome(f.pk, WaybackFile.Status.MISSING, error="404 in archive")
    if resp.status_code != 200:
        return Outcome(f.pk, WaybackFile.Status.FAILED, error=f"HTTP {resp.status_code}")
    try:
        target = _safe_target(root, local_relpath(f.file_id))
        target.parent.mkdir(parents=True, exist_ok=True)
        if target.is_dir():  # a file id that is also a directory: keep the directory form
            target = target / "index.html"
        target.write_bytes(resp.content)
    except (OSError, ValueError) as exc:
        return Outcome(f.pk, WaybackFile.Status.FAILED, error=f"write: {exc}"[:500])
    assets: tuple[str, ...] = ()
    subdomains: tuple[str, ...] = ()
    mime = resp.headers.get("content-type", f.mimetype)
    if is_html_path(f.file_id, mime) or "css" in mime:
        text = resp.content.decode(resp.encoding or "utf-8", errors="replace")
        page_url = WAYBACK_PREFIX.sub("", f.original_url)
        assets = tuple(a for a in extract_assets(text, page_url) if scope.in_site(a) and scope.wanted(a))
        # wmd-straw --recursive-subdomains style discovery: subdomains the pages link to.
        subdomains = tuple(
            h for h in (scope.subdomain_of_site(u) for u in extract_links(text, page_url)) if h is not None
        )
    return Outcome(f.pk, WaybackFile.Status.SAVED, size=len(resp.content), assets=assets, subdomains=subdomains)


async def _run_batch(files: list[WaybackFile], root: Path, scope: Scope) -> list[Outcome]:
    sem = asyncio.Semaphore(settings.WAYBACK_CONCURRENCY)
    async with new_client() as client:

        async def guarded(f):
            async with sem:
                return await fetch_one(client, f, root, scope)

        return await asyncio.gather(*(guarded(f) for f in files))


async def _lookup_requisites(urls: list[str], timestamp: str):
    async with new_client() as client:
        results = []
        for url in urls:  # sequential: CDX lookups are the scarcest archive.org resource
            results.append((url, await closest_capture(client, url, timestamp)))
        return results


def _pending(plan):
    return plan.files.filter(status=WaybackFile.Status.PENDING) | plan.files.filter(
        status=WaybackFile.Status.FAILED, attempts__lt=MAX_ATTEMPTS
    )


def run_download(plan: WaybackSnapshotPlan, *, runner=asyncio.run, on_progress=None) -> dict:
    root = raw_dir(plan)
    root.mkdir(parents=True, exist_ok=True)
    scope = scope_for(plan)
    discovered: Counter[str] = Counter(plan.discovered_subdomains or {})
    known = set(plan.files.values_list("file_id", flat=True))
    requisite_budget = settings.WAYBACK_MAX_REQUISITE_LOOKUPS - plan.files.filter(origin="requisite").count()
    looked_up: set[str] = set()
    while True:
        batch = list(_pending(plan).order_by("pk")[:BATCH])
        if not batch:
            break
        outcomes = runner(_run_batch(batch, root, scope))
        by_pk = {f.pk: f for f in batch}
        wanted_assets: dict[str, str] = {}
        for o in outcomes:
            f = by_pk[o.pk]
            f.status, f.size, f.error = o.status, o.size, o.error
            f.attempts += 1
            discovered.update(o.subdomains)
            for asset in o.assets:
                fid = scope.file_id(asset)
                if fid not in known and fid not in looked_up:
                    wanted_assets.setdefault(fid, asset)
        WaybackFile.objects.bulk_update(batch, ["status", "size", "error", "attempts"])
        if on_progress:
            on_progress(len(batch))
        # Assets referenced by pages but absent from the composite list: closest capture in time.
        todo = list(wanted_assets.items())[: max(0, requisite_budget)]
        if todo:
            looked_up.update(fid for fid, _ in todo)
            requisite_budget -= len(todo)
            for url, cap in runner(_lookup_requisites([u for _, u in todo], plan.target_timestamp)):
                fid = scope.file_id(url)
                if cap is None:
                    continue
                WaybackFile.objects.get_or_create(
                    plan=plan, file_id=fid,
                    defaults={"original_url": cap.original, "timestamp": cap.timestamp,
                              "mimetype": cap.mimetype, "origin": WaybackFile.Origin.REQUISITE},
                )  # fmt: skip
                known.add(fid)
    plan.discovered_subdomains = dict(discovered.most_common(50))
    plan.save(update_fields=["discovered_subdomains", "updated_at"])
    counts = {s: plan.files.filter(status=s).count() for s in WaybackFile.Status.values}
    return {"files": counts, "dir": str(root), "discovered_subdomains": plan.discovered_subdomains}
