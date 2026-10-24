"""The migration as a Job of steps (apps.core.jobs): each idempotent, retried on its own, logged.

Scan: analyze, crawl (the pages saved as they are found). Import: the same two (done ones skip), then the
pages' files, the snapshot sealed, the artifact built. A page or file that fails is reported, not fatal.
"""

from apps.core.jobs import register_pipeline
from apps.sites.models import Site

from . import build as builder
from .models import MigrationJob, MigrationPage
from .source import Fetcher, SourceError, analyze, crawl, download_assets, seal, sitemap_urls


def _job(ctx) -> MigrationJob:
    site = Site.objects.select_related("domain").get(pk=ctx.job.object_id)
    return MigrationJob.objects.select_related("site__domain").get(site=site)


def _fetching(fn):
    def step(ctx):
        job = _job(ctx)
        fetcher = Fetcher(job)
        try:
            return fn(ctx, job, fetcher)
        except SourceError as exc:
            MigrationJob.objects.filter(pk=job.pk).update(status=MigrationJob.Status.FAILED, error=str(exc)[:500])
            raise ValueError(str(exc)) from exc
        finally:
            fetcher.close()
            MigrationJob.objects.filter(pk=job.pk).update(bytes_downloaded=job.bytes_downloaded)

    return step


@_fetching
def analyze_step(ctx, job, fetcher):
    if job.analysis:
        return {"skipped": "analyzed"}
    data = analyze(job, fetcher)
    MigrationJob.objects.filter(pk=job.pk).update(analysis=data)
    ctx.log(f"{data['sitemap_urls']} URLs in the sitemap; will not move: {', '.join(data['will_not_move']) or '—'}")
    return data


@_fetching
def crawl_step(ctx, job, fetcher):
    if job.pages.filter(status=MigrationPage.Status.SAVED).exists():
        return {"skipped": "scanned"}
    found = crawl(job, fetcher, sitemap_urls(job, fetcher))
    saved = job.pages.filter(status=MigrationPage.Status.SAVED).count()
    ctx.log(f"{found} pages found, {saved} saved")
    if not saved:
        raise ValueError("No page could be saved")
    MigrationJob.objects.filter(pk=job.pk).update(status=MigrationJob.Status.DRAFT)  # scanned: pick the pages
    return {"found": found, "saved": saved}


@_fetching
def assets_step(ctx, job, fetcher):
    MigrationJob.objects.filter(pk=job.pk).update(status=MigrationJob.Status.IMPORTING)
    out = download_assets(job, fetcher)
    ctx.log(f"{out['assets']} files saved, {out['assets_failed']} failed")
    return out


def seal_step(ctx):
    job = _job(ctx)
    digest = seal(job)
    MigrationJob.objects.filter(pk=job.pk).update(snapshot_hash=digest)
    return {"snapshot": digest}


def build_step(ctx):
    job = _job(ctx)
    out = builder.build(job)
    MigrationJob.objects.filter(pk=job.pk).update(artifact_hash=out["hash"], report=out["report"],
                                                  status=MigrationJob.Status.BUILT)  # fmt: skip
    ctx.log(f"artifact {out['hash'][:12]}: {out['report']['files']} files")
    return {"artifact": out["hash"]}


@register_pipeline("migration_scan")
def scan_steps():
    return [("analyze", analyze_step), ("crawl", crawl_step)]


@register_pipeline("migration_import")
def import_steps():
    return [("analyze", analyze_step), ("crawl", crawl_step), ("assets", assets_step), ("seal", seal_step),
            ("build", build_step)]  # fmt: skip
