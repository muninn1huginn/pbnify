"""wayback_restore pipeline (spec 5.5–5.6). Deployment then goes through the regular launch_site job."""

from apps.core.jobs import StepRetry, register_pipeline
from apps.sites.models import Site

from . import services
from .cdx import ArchiveUnavailable
from .models import WaybackSnapshotPlan


def _plan(ctx) -> WaybackSnapshotPlan:
    return services.ensure_plan(Site.objects.select_related("domain").get(pk=ctx.job.object_id))


def _archive(fn):
    def step(ctx):
        try:
            return fn(ctx)
        except ArchiveUnavailable as exc:
            raise StepRetry(str(exc), countdown=exc.retry_after) from exc

    return step


@_archive
def cdx_index(ctx):
    return services.index_captures(_plan(ctx), refresh=ctx.job.params.get("refresh_cdx", False), on_page=ctx.heartbeat)


@_archive
def select_snapshot(ctx):
    return services.choose_snapshot(_plan(ctx))


def rights_gate(ctx):
    plan = _plan(ctx)
    services.require_rights(plan)
    return {
        "rights_basis": plan.rights_basis,
        "approved_by": str(plan.approved_by),
        "approved_at": str(plan.approved_at),
    }


def plan_files(ctx):
    return services.plan_files(_plan(ctx))


@_archive
def download(ctx):
    result = services.download(_plan(ctx), on_progress=ctx.heartbeat)
    ctx.log(f"files: {result['files']}")
    return result


def postprocess(ctx):
    return services.postprocess(_plan(ctx))


def quality(ctx):
    plan = _plan(ctx)
    result = services.assess_quality(plan)
    if not plan.quality_ok:
        raise ValueError("Quality below threshold — manual review required: " + "; ".join(result["review_reasons"]))
    site = plan.site
    site.status = Site.Status.CONTENT_READY
    site.save(update_fields=["status", "updated_at"])
    return result


@register_pipeline("wayback_restore")
def wayback_steps():
    return [
        ("cdx_index", cdx_index),
        ("select_snapshot", select_snapshot),
        ("rights_gate", rights_gate),
        ("plan_files", plan_files),
        ("download", download),
        ("postprocess", postprocess),
        ("quality", quality),
    ]


@register_pipeline("wayback_analyze")
def wayback_analyze_steps():
    """Metadata only: allowed without rights verification."""
    return [("cdx_index", cdx_index), ("select_snapshot", select_snapshot)]
