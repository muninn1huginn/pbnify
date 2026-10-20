import asyncio
import json
import logging
from dataclasses import asdict
from pathlib import Path

from django.conf import settings
from django.db import transaction

from .cdx import Capture, new_client, site_captures_page
from .downloader import raw_dir, run_download
from .ids import file_id_for, is_html_path, local_relpath, same_site
from .models import WaybackFile, WaybackSnapshotPlan
from .postprocess import process_site
from .snapshot import cdx_stats, composite_file_list, select_snapshot

log = logging.getLogger(__name__)


class RightsNotVerified(Exception):
    pass


def plan_dir(plan: WaybackSnapshotPlan) -> Path:
    path = settings.WAYBACK_ROOT / str(plan.pk)
    path.mkdir(parents=True, exist_ok=True)
    return path


def ensure_plan(site) -> WaybackSnapshotPlan:
    plan, _ = WaybackSnapshotPlan.objects.get_or_create(site=site, defaults={"source_host": site.domain.name})
    return plan


def require_rights(plan: WaybackSnapshotPlan) -> None:
    if not plan.rights_ok:
        raise RightsNotVerified(
            "Rights to the archived material are not verified (rights_status=verified, rights_basis, approved_by, "
            "approved_at). Only metadata analysis is allowed; download and publishing are blocked."
        )


def _run(coro_factory):
    async def wrapper():
        async with new_client() as client:
            return await coro_factory(client)

    return asyncio.run(wrapper())


def load_captures(plan) -> list[Capture]:
    path = plan_dir(plan) / "cdx.json"
    return [Capture(**row) for row in json.loads(path.read_text())] if path.exists() else []


def index_captures(plan: WaybackSnapshotPlan, *, refresh: bool = False, on_page=None, max_pages: int = 100) -> dict:
    """CDX listing cached on disk (like wmd-straw's .cdx.json) so retries do not hit the API again.

    Pages are fetched one by one from sync code so the caller can heartbeat (DB writes) between them.
    """
    path = plan_dir(plan) / "cdx.json"
    if refresh or not path.exists():
        captures: list[Capture] = []
        for page in range(max_pages):
            rows = _run(lambda c, page=page: site_captures_page(c, plan.source_host, page))
            if not rows:
                break
            captures.extend(rows)
            log.info("CDX %s: page %d -> %d rows (%d total)", plan.source_host, page, len(rows), len(captures))
            if on_page:
                on_page(page, len(captures))
        captures = [c for c in captures if same_site(c.original, plan.source_host)]
        path.write_text(json.dumps([asdict(c) for c in captures]))
    captures = load_captures(plan)
    plan.cdx_stats = cdx_stats(captures)
    plan.save(update_fields=["cdx_stats", "updated_at"])
    return plan.cdx_stats


def choose_snapshot(plan: WaybackSnapshotPlan) -> dict:
    if plan.timestamp_set_manually and plan.target_timestamp:
        # Manual date: everything up to the end of that day/second is in scope.
        plan.cutoff_timestamp = str(int(plan.target_timestamp.ljust(14, "9")) + 1)
        plan.save(update_fields=["cutoff_timestamp", "updated_at"])
        return {"chosen": plan.target_timestamp, "cutoff": plan.cutoff_timestamp, "manual": True}
    captures = load_captures(plan)
    chosen, cutoff, report = _run(lambda c: select_snapshot(c, captures))
    plan.selection_report = report
    if chosen:
        plan.target_timestamp = chosen
        plan.cutoff_timestamp = cutoff
    plan.save(update_fields=["selection_report", "target_timestamp", "cutoff_timestamp", "updated_at"])
    if not chosen:
        raise ValueError("No suitable snapshot found (parking/spam/empty pages). Set the date manually.")
    return {"chosen": chosen, "cutoff": cutoff}


def plan_files(plan: WaybackSnapshotPlan) -> dict:
    """Sync WaybackFile rows with the composite list for the target date; keep finished downloads."""
    require_rights(plan)
    wanted = {file_id_for(c.original): c for c in composite_file_list(
        load_captures(plan), plan.cutoff_timestamp, settings.WAYBACK_MAX_FILES)}  # fmt: skip
    existing = {f.file_id: f for f in plan.files.filter(origin=WaybackFile.Origin.CDX)}
    with transaction.atomic():
        stale = [f.pk for fid, f in existing.items() if fid not in wanted]
        WaybackFile.objects.filter(pk__in=stale).delete()
        to_create, to_update = [], []
        for fid, cap in wanted.items():
            f = existing.get(fid)
            if f is None:
                to_create.append(WaybackFile(plan=plan, file_id=fid, original_url=cap.original,
                                             timestamp=cap.timestamp, mimetype=cap.mimetype))  # fmt: skip
            elif f.timestamp != cap.timestamp:
                f.timestamp, f.original_url, f.mimetype = cap.timestamp, cap.original, cap.mimetype
                f.status, f.attempts, f.error = WaybackFile.Status.PENDING, 0, ""
                to_update.append(f)
        WaybackFile.objects.bulk_create(to_create, batch_size=500)
        WaybackFile.objects.bulk_update(to_update, ["timestamp", "original_url", "mimetype", "status", "attempts",
                                                    "error"], batch_size=500)  # fmt: skip
        plan.url_count = len(wanted)
        plan.save(update_fields=["url_count", "updated_at"])
    return {"files": len(wanted), "new": len(to_create), "changed": len(to_update), "dropped": len(stale)}


def download(plan: WaybackSnapshotPlan, on_progress=None) -> dict:
    require_rights(plan)
    return run_download(plan, on_progress=on_progress)


def postprocess(plan: WaybackSnapshotPlan) -> dict:
    require_rights(plan)
    saved = plan.files.filter(status=WaybackFile.Status.SAVED)
    page_urls = {local_relpath(f.file_id): f.original_url for f in saved}
    out = plan_dir(plan) / "site"
    report = process_site(raw_dir(plan), out, plan.source_host, page_urls, plan.site.domain.name)
    plan.output_dir = str(out)
    plan.quality_report = {"postprocess": asdict(report)}
    plan.save(update_fields=["output_dir", "quality_report", "updated_at"])
    return asdict(report) | {"generated_indexes": len(report.generated_indexes)}


def assess_quality(plan: WaybackSnapshotPlan) -> dict:
    files = list(plan.files.all())
    html = [f for f in files if is_html_path(f.file_id, f.mimetype) and f.origin == WaybackFile.Origin.CDX]
    assets = [f for f in files if f not in html]
    saved = WaybackFile.Status.SAVED
    pages_ratio = sum(f.status == saved for f in html) / len(html) if html else 0.0
    assets_ratio = sum(f.status == saved for f in assets) / len(assets) if assets else 1.0
    post = plan.quality_report.get("postprocess", {})
    links = post.get("internal_links", 0)
    broken = post.get("broken_links_fixed", 0) + post.get("broken_links_removed", 0)
    broken_pct = broken / links if links else 0.0
    homepage = (Path(plan.output_dir) / "index.html").is_file() if plan.output_dir else False
    score = round(0.5 * pages_ratio + 0.3 * assets_ratio + 0.2 * (1 - broken_pct), 3)
    reasons = []
    if not homepage:
        reasons.append("no homepage")
    if post.get("leftovers"):
        reasons.append(f"archive.org leftovers in {len(post['leftovers'])} files")
    if len(html) < settings.WAYBACK_MIN_PAGES:
        reasons.append(f"too few pages: {len(html)} < {settings.WAYBACK_MIN_PAGES}")
    if broken_pct > settings.WAYBACK_MAX_BROKEN_LINKS:
        limit = settings.WAYBACK_MAX_BROKEN_LINKS
        reasons.append(f"broken internal links {100 * broken_pct:.0f}% > {100 * limit:.0f}%")
    if score < settings.WAYBACK_QUALITY_THRESHOLD:
        reasons.append(f"score {score} < threshold {settings.WAYBACK_QUALITY_THRESHOLD}")
    result = {
        "pages_total": len(html),
        "pages_restored": sum(f.status == saved for f in html),
        "assets_total": len(assets),
        "assets_missing": sum(f.status != saved for f in assets),
        "broken_links_pct": round(100 * broken_pct, 1),
        "score": score,
        "threshold": settings.WAYBACK_QUALITY_THRESHOLD,
        "review_reasons": reasons,
    }
    plan.quality_report = {**plan.quality_report, "summary": result}
    if plan.review_status != WaybackSnapshotPlan.Review.APPROVED:
        plan.review_status = WaybackSnapshotPlan.Review.NEEDS_REVIEW if reasons else WaybackSnapshotPlan.Review.PASSED
    plan.save(update_fields=["quality_report", "review_status", "updated_at"])
    return result
