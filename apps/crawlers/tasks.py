"""Deploy-queue work: rollouts and reading access logs both need the deploy key."""

import logging
from collections import defaultdict

from celery import shared_task
from django.contrib.auth import get_user_model

from apps.core.remote import remote_task

from . import metrics
from .models import Experiment, ExperimentSample, SiteAccessState
from .policy import effective_policy, rule_regex

log = logging.getLogger(__name__)


@shared_task(acks_late=True)
def run_rollout(rollout_id: int) -> str:
    from .services import run_rollout as run

    return run(rollout_id)


@remote_task()
def rollback_site(site_id: int, user_id: int) -> dict:
    from apps.sites.models import Site

    from .services import rollback_site as rollback

    site = Site.objects.select_related("domain", "server__provider").get(pk=site_id)
    return rollback(site, get_user_model().objects.filter(pk=user_id).first())


@remote_task()
def collect_now(experiment_id: int) -> int:
    return collect_metrics(experiment_id)


def collect_experiment(exp: Experiment) -> int:
    """One sample per site of the experiment, all read in the same pass. Returns the number of samples."""
    from apps.deploy.deployers import get_deployer

    test_regexes = [rule_regex(r.pattern, r.match) for r in exp.rules.all()]
    loads: dict[int, dict] = {}
    samples = 0
    for a in exp.assignments.select_related("site__domain", "site__server__provider", "variant"):
        site = a.site
        if site.server_id is None:
            continue
        deployer = get_deployer(site.server)
        state, _ = SiteAccessState.objects.get_or_create(site=site)
        try:
            text, state.log_offset = deployer.read_access_log(site.domain.name, state.log_offset)
            if site.server_id not in loads:
                loads[site.server_id] = deployer.server_load()
        except Exception as exc:  # noqa: BLE001 - one unreachable node must not stop the others' samples
            log.warning("crawler metrics: %s: %s", site, exc)
            continue
        state.save(update_fields=["log_offset", "updated_at"])
        records = metrics.parse(text, since=exp.started_at)
        stats = metrics.summarize(records, effective_policy(site), test_regexes)
        ExperimentSample.objects.create(experiment=exp, variant=a.variant, site=site, stats=stats,
                                        server_load=loads[site.server_id])  # fmt: skip
        samples += 1
    return samples


@shared_task
def collect_metrics(experiment_id: int | None = None) -> int:
    running = Experiment.objects.filter(status=Experiment.Status.RUNNING)
    if experiment_id is not None:
        running = running.filter(pk=experiment_id)
    return sum(collect_experiment(exp) for exp in running)


def results(exp: Experiment) -> list[dict]:
    """Per variant: sites, samples, all-traffic and test-client metrics, mean server load."""
    by_variant = defaultdict(list)
    for sample in exp.samples.all():
        by_variant[sample.variant_id].append(sample)
    out = []
    for v in exp.variants.all():
        samples = by_variant.get(v.pk, [])
        loads = [s.server_load for s in samples if s.server_load]

        def mean(key, loads=loads):
            values = [ld[key] for ld in loads if key in ld]
            return round(sum(values) / len(values), 1) if values else None

        out.append({
            "key": v.key, "name": v.name, "action": v.action, "weight": v.weight,
            "sites": sorted(exp.assignments.filter(variant=v).values_list("site__domain__name", flat=True)),
            "samples": len(samples),
            "all": metrics.report(metrics.merge([s.stats.get("all", {}) for s in samples])),
            "test": metrics.report(metrics.merge([s.stats.get("test", {}) for s in samples])),
            "server": {"cpu_pct": mean("cpu_pct"), "ram_pct": mean("ram_pct"), "caddy_rss_mb": mean("caddy_rss_mb"),
                       "caddy_cpu_pct": mean("caddy_cpu_pct")},
        })  # fmt: skip
    return out
