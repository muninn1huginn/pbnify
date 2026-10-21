"""Deploy-queue work: rollouts and reading access logs both need the deploy key."""

import logging
from collections import defaultdict
from concurrent.futures import ThreadPoolExecutor

from celery import shared_task
from django.contrib.auth import get_user_model

from apps.core.remote import remote_task

from . import metrics, verify
from .models import Experiment, ExperimentSample, SiteAccessState
from .policy import policies_for, rule_regex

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


def _probe_stats(site, policy) -> dict:
    """The site's answers to the experiment's test clients checked now (real servers only): how many came back
    with the status the policy says, and how many of the templated ones with the template's exact page."""
    out = {"checked": 0, "ok": 0, "template_checked": 0, "template_ok": 0, "failures": []}
    if site.server.provider.is_fake:
        return out
    for name, ua in verify.probes_for(policy):
        c = verify.check(site.domain.name, policy, ua, name)
        out["checked"] += 1
        out["ok"] += c["ok"]
        if c["template_ok"] is not None:
            out["template_checked"] += 1
            out["template_ok"] += c["template_ok"]
        if not c["ok"]:
            out["failures"].append(verify.describe(c))
    return out


PROBE_PARALLEL = 8


def collect_experiment(exp: Experiment) -> int:
    """One sample per site of the experiment, all read in the same pass. Returns the number of samples.

    Logs and loads are read site by site over SSH (each read moves the site's log offset); the answer probes
    (HTTPS, a timeout each) then run for all sites at once, so slow or unreachable sites add one timeout to a
    collection, not one per site."""
    from apps.deploy.deployers import get_deployer

    test_regexes = [rule_regex(r.pattern, r.match) for r in exp.rules.all()]
    assignments = list(exp.assignments.select_related("site__domain", "site__server__provider", "variant")
                       .exclude(site__server=None))  # fmt: skip
    policies = policies_for([a.site for a in assignments])
    loads: dict[int, dict] = {}
    read = []
    for a in assignments:
        site = a.site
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
        stats = metrics.summarize(metrics.parse(text, since=exp.started_at), policies[site.pk], test_regexes)
        read.append((a, stats))
    with ThreadPoolExecutor(max_workers=PROBE_PARALLEL) as pool:
        probes = list(pool.map(lambda item: _probe_stats(item[0].site, policies[item[0].site_id]), read))
    for (a, stats), probe in zip(read, probes, strict=True):
        ExperimentSample.objects.create(experiment=exp, variant=a.variant, site=a.site,
                                        stats={**stats, "probes": probe},
                                        server_load=loads[a.site.server_id])  # fmt: skip
    return len(read)


@shared_task
def collect_metrics(experiment_id: int | None = None) -> int:
    running = Experiment.objects.filter(status=Experiment.Status.RUNNING)
    if experiment_id is not None:
        running = running.filter(pk=experiment_id)
    return sum(collect_experiment(exp) for exp in running)


def _sum_probes(parts: list[dict]) -> dict:
    keys = ("checked", "ok", "template_checked", "template_ok")
    total = {k: sum(p.get(k, 0) for p in parts) for k in keys}
    total["failures"] = [f for p in parts for f in p.get("failures", [])][-10:]
    return total


def results(exp: Experiment) -> list[dict]:
    """Per variant: sites, samples, all-traffic and test-client metrics, mean server load."""
    by_variant = defaultdict(list)
    for sample in exp.samples.all():
        by_variant[sample.variant_id].append(sample)
    out = []
    for v in exp.variants.select_related("template"):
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
            "probes": _sum_probes([s.stats.get("probes") or {} for s in samples]),
            "template": {"id": v.template_id, "name": v.template.name} if v.template_id else None,
        })  # fmt: skip
    return out
