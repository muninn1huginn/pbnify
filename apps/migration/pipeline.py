"""The migration as a Job of steps (apps.core.jobs): each idempotent, retried on its own, logged.

Scan: analyze, crawl (the pages saved as they are found). Import: the same two (done ones skip), then the
pages' files, the snapshot sealed, the artifact built. A page or file that fails is reported, not fatal.
Translate (on Claude's worker): the segments the memory does not have, then the build; an import with the
translation on hands over to it instead of building with the text untranslated.
"""

from django.conf import settings

from apps.aigen.providers import ProviderError, backoff
from apps.core.jobs import StepRetry, register_pipeline
from apps.core.ratelimit import RateLimited
from apps.sites.models import Site

from . import build as builder
from . import translate as translation
from .models import MigrationJob, MigrationPage
from .source import Fetcher, SourceError, analyze, crawl, download_assets, seal, sitemap_urls


def _job(ctx) -> MigrationJob:
    site = Site.objects.select_related("domain").get(pk=ctx.job.object_id)
    return MigrationJob.objects.select_related("site__domain", "profile").get(site=site)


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
    stats: dict = {}
    found = crawl(job, fetcher, sitemap_urls(job, fetcher), stats)
    saved = job.pages.filter(status=MigrationPage.Status.SAVED).count()
    ctx.log(f"{found} pages found, {saved} saved")
    if stats:
        MigrationJob.objects.filter(pk=job.pk).update(analysis={**job.analysis, "render": stats})
        ctx.log(
            f"{stats['rendered']} rendered by the isolated browser, {stats['render_failed']} could not be, "
            f"{stats['scripts_removed']} scripts removed, {len(stats['blocked'])} requests blocked"
        )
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
    if ctx.job.job_type == "migration_import" and translation.missing_any(job):
        from .services import enqueue_translate  # Claude's worker translates, then builds

        task = enqueue_translate(job, ctx.job.started_by)
        ctx.log(f"translation first: job {task.pk}")
        return {"translation": task.pk}
    out = builder.build(job)
    MigrationJob.objects.filter(pk=job.pk).update(
        artifact_hash=out["hash"], report=out["report"], rules_hash=out["rules_hash"], status=MigrationJob.Status.BUILT
    )
    ctx.log(f"artifact {out['hash'][:12]}: {out['report']['files']} files")
    return {"artifact": out["hash"]}


def translate_step(ctx):
    job = _job(ctx)
    try:
        out = translation.run(job, log=ctx.log)
    except (StepRetry, RateLimited):
        raise
    except ProviderError as exc:
        if exc.transient and ctx.step.attempts <= settings.AIGEN_MAX_RETRIES:
            raise StepRetry(str(exc), countdown=max(exc.retry_after, backoff(ctx.step.attempts))) from exc
        MigrationJob.objects.filter(pk=job.pk).update(status=MigrationJob.Status.FAILED, error=str(exc)[:500])
        raise
    except Exception as exc:
        MigrationJob.objects.filter(pk=job.pk).update(status=MigrationJob.Status.FAILED, error=str(exc)[:500])
        raise
    return out


def rewrite_step(ctx):
    from .models import BlockRewrite
    from .rewrite import write

    rewrite = BlockRewrite.objects.select_related("job__site__domain", "page").get(pk=ctx.job.params["rewrite"])
    if rewrite.status != BlockRewrite.Status.WRITING:
        return {"skipped": rewrite.status}
    try:
        write(rewrite)
    except (StepRetry, RateLimited):
        raise
    except ProviderError as exc:
        if exc.transient and ctx.step.attempts <= settings.AIGEN_MAX_RETRIES:
            raise StepRetry(str(exc), countdown=max(exc.retry_after, backoff(ctx.step.attempts))) from exc
        BlockRewrite.objects.filter(pk=rewrite.pk).update(status=BlockRewrite.Status.FAILED, error=str(exc)[:500])
        raise
    except Exception as exc:
        BlockRewrite.objects.filter(pk=rewrite.pk).update(status=BlockRewrite.Status.FAILED, error=str(exc)[:500])
        raise
    return {"status": rewrite.status}


@register_pipeline("migration_scan")
def scan_steps():
    return [("analyze", analyze_step), ("crawl", crawl_step)]


@register_pipeline("migration_import")
def import_steps():
    return [("analyze", analyze_step), ("crawl", crawl_step), ("assets", assets_step), ("seal", seal_step),
            ("build", build_step)]  # fmt: skip


@register_pipeline("migration_translate")
def translate_steps():
    return [("translate", translate_step), ("build", build_step)]


@register_pipeline("migration_rewrite")
def rewrite_steps():
    return [("rewrite", rewrite_step)]
