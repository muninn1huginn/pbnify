"""Bulk delete as jobs: one per domain on the deploy worker (it holds the key that reaches the servers), so a
domain that cannot be cleaned up fails on its own and the others go on; the Jobs page shows which and why."""

from apps.core.jobs import register_pipeline


def delete_step(ctx):
    from apps.deploy.services import delete_domain
    from apps.domains.models import Domain

    domain = Domain.objects.select_related("site", "registrar", "dns_provider").filter(pk=ctx.job.object_id).first()
    if domain is None:  # a retry after the delete went through
        return {"skipped": "already deleted"}
    everything = bool(ctx.job.params.get("everything"))
    return {"deleted": delete_domain(domain, ctx.job.started_by, everything=everything), "everything": everything}


@register_pipeline("delete_domain")
def delete_domain_steps():
    return [("delete", delete_step)]
