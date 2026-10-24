"""The "redirects_deploy" job of a site (queue "deploy": it holds the key to the site's server).

1. wait   for the site's other jobs queued before it (a release deploy, another change);
2. write  the site's snippet with the rules to put live, through the deployer as every snippet is written:
          the old one kept, the new one validated with `caddy validate` and reloaded, the old one put back if
          either refuses (apps.deploy.deployers.write_script);
3. verify every rule on the live site (tester.check); one that does not answer as it should puts the old
          snippet back;
4. finish the rules' live copies are what was written: active (or taken out: disabled, deleted); a revision
          keeps the rules and the snippet for a rollback.

A failure leaves the site as it was: the rules are "failed" with the reason and an incident is opened; their
live copies (what the site serves) do not change.
"""

from django.db import transaction
from django.utils import timezone

from apps.core.jobs import StepContext, StepRetry, register_pipeline
from apps.core.models import Job
from apps.deploy.services import configure_site_web
from apps.notifications.events import emit, resolve
from apps.sites.models import Site

from . import services, tester
from .models import RedirectRule, RedirectSettings

S = RedirectRule.State
CANARY = 20  # unchanged rules asked again at a deploy
MAX_FAILURES = 10  # wrong answers after which the rest is not asked: the deploy is rolled back


def _site(ctx: StepContext) -> Site:
    return Site.objects.select_related("domain", "server__provider").get(pk=ctx.job.object_id)


def _failed(site, error: str) -> None:
    """The deploy did not go through: its rules failed, the site as it was."""
    services.candidates(site).filter(state__in=[S.PENDING, S.DEPLOYING]).update(state=S.FAILED, error=error[:2000])
    emit("redirects.deploy_failed", obj=site, title=f"{site}: redirects not deployed", message=error[:1000],
         dedup_key=f"redirects.deploy:site:{site.pk}", target_url="/redirects")  # fmt: skip


def step(fn):
    def wrapped(ctx: StepContext):
        site = _site(ctx)
        try:
            return fn(ctx, site) or {}
        except StepRetry:
            raise
        except Exception as exc:
            _failed(site, f"{fn.__name__}: {exc}")
            raise

    wrapped.__name__ = fn.__name__
    return wrapped


@step
def wait(ctx, site):
    """The site's other jobs queued before this one first: two changes never write its snippet at once."""
    before = (Job.objects.filter(content_type__model="site", object_id=str(site.pk), status__in=Job.ACTIVE,
                                 pk__lt=ctx.job.pk).exclude(pk=ctx.job.pk).order_by("pk").first())  # fmt: skip
    if before is not None:
        raise StepRetry(f"waiting for job #{before.pk} ({before.job_type}) on {site}", countdown=20)
    errors = [i for i in services.validate(site) if i.severity == "error"]
    if errors:
        raise ValueError("the rules do not pass the checks: " + "; ".join(i.message for i in errors[:5]))
    return {"rules": services.candidates(site).count()}


@step
def write(ctx, site):
    from apps.crawlers.models import SiteAccessState
    from apps.crawlers.services import record_applied

    rules = list(services.candidates(site))
    RedirectRule.objects.filter(pk__in=[r.pk for r in rules]).update(state=S.DEPLOYING, error="")
    lines = services.candidate_config(site)
    applied = configure_site_web(site, redirects=lines)  # kept, validated, reloaded; put back on a refusal
    # the crawler policy's record of what the node serves follows the snippet it is part of
    record_applied(SiteAccessState.objects.get_or_create(site=site)[0], applied["config"], applied["access_hash"])
    ctx.log(f"{len(rules)} rule(s) written; caddy validate {'ran' if applied['validated'] else 'unavailable'}")
    return {"validated": applied["validated"], "snapshots": {str(r.pk): services.snapshot(r) for r in rules},
            "config": applied["config"]}  # fmt: skip


@step
def verify(ctx, site):
    """The rules this deploy changed asked on the live site, and CANARY of the others (a new prefix or a changed
    order could take their requests): a site with thousands of rules is not asked all of them at every change."""
    if not RedirectSettings.current().verify_after_deploy:
        return {"skipped": "verification is off (Redirects → Settings)"}
    snapshots = ctx.output_of("write")["snapshots"]
    rules = (RedirectRule.objects.filter(pk__in=[int(k) for k in snapshots]).order_by("pk")
             .select_related("site__domain", "site__server__provider"))  # fmt: skip
    changed, same = [], []
    for rule in rules:
        (changed if snapshots[str(rule.pk)] != rule.live else same).append((rule, snapshots[str(rule.pk)]))
    checks = tester.check_many(changed + same[:CANARY], stop_after=MAX_FAILURES)
    failing = [f"{c.rule.source}: {c.result}" for c in checks if not c.ok]
    if failing:
        from apps.crawlers.services import rollback_site

        restored = rollback_site(site)  # the node's previous snippet, and the record of what it serves with it
        ctx.log(f"{len(failing)} rule(s) wrong on the live site; previous snippet: {restored}")
        emit("redirects.verify_failed", obj=site, title=f"{site}: redirects not right on the live site",
             message="\n".join(failing[:10]), dedup_key=f"redirects.verify:site:{site.pk}",
             target_url="/redirects")  # fmt: skip
        raise ValueError("; ".join(failing[:5]))
    ctx.log(f"{len(checks)} rule(s) asked: {len(changed)} changed, {len(checks) - len(changed)} unchanged")
    return {"checked": len(checks), "changed": len(changed)}


@step
def finish(ctx, site):
    snapshots = ctx.output_of("write")["snapshots"]
    now = timezone.now()
    with transaction.atomic():
        written, gone, switched_off = [], [], 0
        for rule in RedirectRule.objects.select_for_update().filter(site=site):
            if str(rule.pk) in snapshots:
                rule.live, rule.state, rule.deployed_at, rule.error = snapshots[str(rule.pk)], S.ACTIVE, now, ""
                written.append(rule)
            elif rule.remove_on_deploy:
                gone.append(rule.pk)
            elif rule.live is not None:  # disabled since its last deploy: no longer on the site
                rule.live, rule.state = None, S.DISABLED
                written.append(rule)
                switched_off += 1
        for rule in written:
            rule.updated_at = now  # bulk_update leaves auto_now alone
        RedirectRule.objects.bulk_update(written, ["live", "state", "deployed_at", "error", "updated_at"],
                                         batch_size=500)  # fmt: skip
        RedirectRule.objects.filter(pk__in=gone).delete()
    revision = services.record_revision(site, ctx.job, ctx.job.started_by, ctx.output_of("write")["config"])
    recovered = resolve("redirects.deploy_failed", obj=site, dedup_key=f"redirects.deploy:site:{site.pk}")
    if recovered is None:  # after a failure the recovery says it already
        parts = [f"{len(snapshots)} rule(s) live"] + [
            f"{n} {what}" for n, what in ((len(gone), "removed"), (switched_off, "switched off")) if n
        ]
        emit("redirects.deploy_succeeded", obj=site, title=f"{site}: redirects deployed", message=", ".join(parts),
             metadata={"live": len(snapshots), "removed": len(gone), "switched_off": switched_off,
                       "job": ctx.job.pk}, dedup_key=f"redirects.deploy_succeeded:{ctx.job.pk}")  # fmt: skip
    return {"revision": revision.pk, "live": len(snapshots), "removed": len(gone)}


@register_pipeline(services.DEPLOY_JOB)
def deploy_steps():
    return [("wait", wait), ("write", write), ("verify", verify), ("finish", finish)]
