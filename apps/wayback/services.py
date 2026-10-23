import asyncio
import json
import logging
from dataclasses import asdict
from pathlib import Path

from django.conf import settings
from django.db import transaction

from apps.builder.look import Look
from apps.domains.models import validate_domain_name
from apps.infra import egress

from .cdx import PURPOSE, Capture, new_client, site_captures_page
from .content import SITE_KINDS, kind_of
from .downloader import raw_dir, run_download
from .ids import file_id_for, host_key, is_html_path, local_relpath, same_site
from .models import WaybackFile, WaybackSnapshotPlan
from .postprocess import process_site
from .scope import assign_prefixes, scope_for
from .snapshot import cdx_stats, composite_file_list, select_snapshot

log = logging.getLogger(__name__)


def plan_dir(plan: WaybackSnapshotPlan) -> Path:
    path = settings.WAYBACK_ROOT / str(plan.pk)
    path.mkdir(parents=True, exist_ok=True)
    return path


def ensure_plan(site) -> WaybackSnapshotPlan:
    plan, _ = WaybackSnapshotPlan.objects.get_or_create(site=site, defaults={"source_host": site.domain.name})
    return plan


def _run(coro_factory):
    routes = egress.routes_for(PURPOSE)  # the database, before the event loop

    async def wrapper():
        async with new_client(routes) as client:
            return await coro_factory(client)

    return asyncio.run(wrapper())


def _cdx_cache(plan, host: str) -> Path:
    validate_domain_name(host)  # a file name: never a path
    path = plan_dir(plan) / "cdx" / f"{host}.json"
    legacy = plan_dir(plan) / "cdx.json"  # single-host cache from before subdomain support
    if host == host_key(plan.source_host) and legacy.exists() and not path.exists():
        path.parent.mkdir(parents=True, exist_ok=True)
        legacy.rename(path)
    return path


def _hosts(plan) -> list[str]:
    main = host_key(plan.source_host)
    return [main, *sorted({host_key(h) for h in plan.subdomains or []} - {main})]


def load_captures(plan, *, main_only: bool = False) -> list[Capture]:
    captures: list[Capture] = []
    for host in _hosts(plan)[:1] if main_only else _hosts(plan):
        path = _cdx_cache(plan, host)
        if path.exists():
            captures.extend(Capture(**row) for row in json.loads(path.read_text()))
    return captures


def index_captures(plan: WaybackSnapshotPlan, *, refresh: bool = False, on_page=None, max_pages: int = 100) -> dict:
    """CDX listing per host, cached on disk (like wmd-straw's .cdx.json) so retries do not hit the API again.

    Pages are fetched one by one from sync code so the caller can heartbeat (DB writes) between them.
    Adding a subdomain later only fetches that subdomain.
    """
    for host in _hosts(plan):
        path = _cdx_cache(plan, host)
        if path.exists() and not refresh:
            continue
        captures: list[Capture] = []
        key = None
        for chunk in range(max_pages):
            rows, key = _run(lambda c, key=key, host=host: site_captures_page(c, host, key))
            captures.extend(rows)
            log.info("CDX %s: +%d rows (%d total)%s", host, len(rows), len(captures), "" if key else ", done")
            if on_page:
                on_page(chunk, len(captures))
            if not key:
                break
        captures = [c for c in captures if same_site(c.original, host)]
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(json.dumps([asdict(c) for c in captures]))
    plan.cdx_stats = cdx_stats(load_captures(plan), scope_for(plan))
    plan.save(update_fields=["cdx_stats", "updated_at"])
    return plan.cdx_stats


def choose_snapshot(plan: WaybackSnapshotPlan) -> dict:
    if plan.timestamp_set_manually and plan.target_timestamp:
        # Manual date: everything up to the end of that day/second is in scope.
        plan.cutoff_timestamp = str(int(plan.target_timestamp.ljust(14, "9")) + 1)
        plan.save(update_fields=["cutoff_timestamp", "updated_at"])
        return {"chosen": plan.target_timestamp, "cutoff": plan.cutoff_timestamp, "manual": True}
    # The drop/topic change is judged on the main host's homepage only.
    captures = load_captures(plan, main_only=True)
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
    main_segments = {file_id_for(c.original).split("/", 1)[0] for c in load_captures(plan, main_only=True)}
    plan.subdomain_prefixes = assign_prefixes(plan.source_host, plan.subdomains or [], main_segments - {""})
    plan.save(update_fields=["subdomain_prefixes", "updated_at"])
    scope = scope_for(plan)
    # A manual date is the operator's call; the detected earlier era only bounds an automatic choice.
    floor = "" if plan.timestamp_set_manually else plan.selection_report.get("floor", "")
    wanted = {scope.file_id(c.original): c for c in composite_file_list(
        load_captures(plan), plan.cutoff_timestamp, settings.WAYBACK_MAX_FILES, scope, floor=floor)}  # fmt: skip
    # Requisites found while downloading count as existing too: a later, larger plan may list them from the CDX.
    existing = {f.file_id: f for f in plan.files.all()}
    with transaction.atomic():
        stale = [f for fid, f in existing.items() if fid not in wanted and f.origin == WaybackFile.Origin.CDX]
        WaybackFile.objects.filter(pk__in=[f.pk for f in stale]).delete()
        # Their files go too: after a date change they are another era of the domain (spam, parking).
        root = raw_dir(plan)
        for f in stale:
            (root / local_relpath(f.file_id)).unlink(missing_ok=True)
        to_create, to_update = [], []
        for fid, cap in wanted.items():
            f = existing.get(fid)
            if f is None:
                to_create.append(WaybackFile(plan=plan, file_id=fid, original_url=cap.original,
                                             timestamp=cap.timestamp, mimetype=cap.mimetype))  # fmt: skip
            elif f.timestamp != cap.timestamp and f.origin == WaybackFile.Origin.CDX:
                # a requisite is the capture closest to the target date: already the right copy, keep it
                f.timestamp, f.original_url, f.mimetype = cap.timestamp, cap.original, cap.mimetype
                f.status, f.attempts, f.error = WaybackFile.Status.PENDING, 0, ""
                to_update.append(f)
        WaybackFile.objects.bulk_create(to_create, batch_size=500)
        WaybackFile.objects.bulk_update(to_update, ["timestamp", "original_url", "mimetype", "status", "attempts",
                                                    "error"], batch_size=500)  # fmt: skip
        plan.url_count = len(wanted)
        plan.save(update_fields=["url_count", "updated_at"])
    return {"files": len(wanted), "new": len(to_create), "changed": len(to_update), "dropped": len(stale),
            "subdomains": plan.subdomain_prefixes}  # fmt: skip


def reset(plan: WaybackSnapshotPlan, *, settings_too: bool = False) -> None:
    """Start over (wmd-straw --reset): drop cached listings, downloads, output and reports.

    Keeps the operator's settings unless settings_too: then the snapshot date and the scope go back to the
    automatic defaults as well. A site whose content was ready is a draft again; a live site keeps serving
    its last release until the next launch.
    """
    import shutil

    from apps.sites.models import Site

    plan.files.all().delete()
    shutil.rmtree(settings.WAYBACK_ROOT / str(plan.pk), ignore_errors=True)
    plan.cdx_stats, plan.selection_report, plan.quality_report = {}, {}, {}
    plan.discovered_subdomains, plan.subdomain_prefixes = {}, {}
    plan.url_count = 0
    plan.output_dir = ""
    plan.cutoff_timestamp = ""
    plan.progress = {}
    if settings_too:
        defaults = WaybackSnapshotPlan(site=plan.site)
        for name in ("timestamp_set_manually", "from_timestamp", "include_patterns", "exclude_patterns", "subdomains",
                     "include_documents", "strip_scripts", "outbound_links"):  # fmt: skip
            setattr(plan, name, getattr(defaults, name))
        plan.source_host = plan.site.domain.name
    if not plan.timestamp_set_manually:
        plan.target_timestamp = ""
    plan.review_status = WaybackSnapshotPlan.Review.PENDING
    plan.save()
    if plan.site.status == Site.Status.CONTENT_READY:
        plan.site.status = Site.Status.DRAFT
        plan.site.save(update_fields=["status", "updated_at"])


def download(plan: WaybackSnapshotPlan, on_progress=None) -> dict:
    return run_download(plan, on_progress=on_progress)


def postprocess(plan: WaybackSnapshotPlan) -> dict:
    saved = plan.files.filter(status=WaybackFile.Status.SAVED)
    page_urls = {local_relpath(f.file_id): f.original_url for f in saved}
    out = plan_dir(plan) / "site"
    report = process_site(
        raw_dir(plan), out, scope_for(plan), page_urls, plan.site.domain.name, outbound=plan.outbound_links,
        only=set(page_urls), strip_scripts=plan.strip_scripts, look=Look.for_site(plan.site),
    )  # fmt: skip
    plan.output_dir = str(out)
    plan.quality_report = {"postprocess": asdict(report)}
    plan.save(update_fields=["output_dir", "quality_report", "updated_at"])
    return asdict(report) | {"generated_indexes": len(report.generated_indexes)}


def assess_quality(plan: WaybackSnapshotPlan) -> dict:
    # Files skipped by the content policy (media, documents, oversize) were never meant to be restored.
    files = list(plan.files.exclude(status=WaybackFile.Status.SKIPPED))
    html = [f for f in files if is_html_path(f.file_id, f.mimetype) and f.origin == WaybackFile.Origin.CDX]
    assets = [f for f in files if f not in html]
    saved = WaybackFile.Status.SAVED
    post = plan.quality_report.get("postprocess", {})
    # Files the pages reference that never made it into the plan (not in the archive, or found too late):
    # without them the file statuses alone report 0 missing for a site that renders without its styles.
    # Media and oversize files are skipped on purpose and do not count.
    planned = {local_relpath(f.file_id) for f in plan.files.all()}
    not_archived = sum(rel not in planned and kind_of(rel) in SITE_KINDS for rel in post.get("missing_assets", []))
    assets_restored = sum(f.status == saved for f in assets)
    assets_needed = len(assets) + not_archived
    pages_ratio = sum(f.status == saved for f in html) / len(html) if html else 0.0
    assets_ratio = assets_restored / assets_needed if assets_needed else 1.0
    links = post.get("internal_links", 0)
    broken = post.get("broken_links_fixed", 0) + post.get("broken_links_removed", 0)
    broken_pct = broken / links if links else 0.0
    homepage = (plan.output_path / "index.html").is_file() if plan.output_path else False
    score = round(0.5 * pages_ratio + 0.3 * assets_ratio + 0.2 * (1 - broken_pct), 3)
    reasons = []
    if not homepage:
        reasons.append("no homepage")
    if post.get("dead_homepage"):
        reasons.append(f"the home page is not a page ({post['dead_homepage']}): choose another snapshot")
    if post.get("external_leftovers"):
        reasons.append(f"{len(post['external_leftovers'])} references to third-party resources remain (see report)")
    if post.get("leftovers"):
        reasons.append(f"archive.org leftovers in {len(post['leftovers'])} files")
    if len(html) < settings.WAYBACK_MIN_PAGES:
        reasons.append(f"too few pages: {len(html)} < {settings.WAYBACK_MIN_PAGES}")
    if broken_pct > settings.WAYBACK_MAX_BROKEN_LINKS:
        limit = settings.WAYBACK_MAX_BROKEN_LINKS
        reasons.append(f"broken internal links {100 * broken_pct:.0f}% > {100 * limit:.0f}%")
    if score < settings.WAYBACK_QUALITY_THRESHOLD:
        reasons.append(f"score {score} < threshold {settings.WAYBACK_QUALITY_THRESHOLD}")
    # A site that was hacked once may carry more than the signatures know: a person looks before launch.
    if post.get("malware_removed"):
        reasons.append(f"malicious code or redirects to other sites removed in {len(post['malware_removed'])} places")
    if post.get("hidden_link_blocks_removed"):
        reasons.append(f"hidden SEO spam links removed on {len(post['hidden_link_blocks_removed'])} pages")
    if post.get("spam_pages"):
        reasons.append(f"spam topics on {len(post['spam_pages'])} pages")
    if (post.get("clamav") or {}).get("infected"):
        reasons.append(f"ClamAV removed {len(post['clamav']['infected'])} infected files")
    result = {
        "pages_total": len(html),
        "pages_restored": sum(f.status == saved for f in html),
        "assets_total": assets_needed,
        "assets_restored": assets_restored,
        "assets_missing": assets_needed - assets_restored,  # failed downloads + not in the archive
        "assets_not_archived": not_archived,
        "third_party_removed": post.get("external_resources_removed", 0),
        "security": {
            "malware_removed": post.get("malware_removed", []),
            "hidden_link_blocks_removed": post.get("hidden_link_blocks_removed", []),
            "spam_pages": post.get("spam_pages", []),
            "sensitive_files_removed": post.get("sensitive_files_removed", []),
            "outdated_libraries": post.get("outdated_libraries", []),
            "scripts_removed": post.get("scripts_removed", 0) + post.get("script_files_removed", 0),
            "clamav": (post.get("clamav") or {}).get("status", "not run"),
        },
        "dead_pages_removed": post.get("dead_pages_removed", []),
        "broken_links_pct": round(100 * broken_pct, 1),
        "score": score,
        "threshold": settings.WAYBACK_QUALITY_THRESHOLD,
        "review_reasons": reasons,
    }
    plan.quality_report = {**plan.quality_report, "summary": result}
    if plan.review_status != WaybackSnapshotPlan.Review.APPROVED:
        plan.review_status = WaybackSnapshotPlan.Review.NEEDS_REVIEW if reasons else WaybackSnapshotPlan.Review.PASSED
    plan.save(update_fields=["quality_report", "review_status", "updated_at"])
    if plan.review_status == WaybackSnapshotPlan.Review.NEEDS_REVIEW:
        from apps.notifications.events import emit

        emit("wayback.needs_review", obj=plan, title=f"{plan.site}: restored site needs a manual review",
             message="; ".join(reasons)[:1000], metadata={"score": score})  # fmt: skip
    return result
