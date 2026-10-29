"""Applying crawler policies to sites safely, and running experiments.

Sites are applied a server at a time, the way a deploy writes one (apps.deploy.deployers.write_script): all of
that server's snippets in one SSH session, the working ones kept, one `caddy validate`, one reload, all put
back if either refuses. Then each site is checked over HTTP as a visitor and as a search engine; a site that
does not answer gets its previous snippet back. A rollout goes to one canary server first, then to waves of
servers in parallel; the first failure stops it.

Each server's part runs in three steps so that the slow middle one can run in threads: prepared from the
database (_prepare), carried out over the network without touching the database (_carry_out), and recorded
in the database (_record).
"""

from collections import defaultdict
from concurrent.futures import ThreadPoolExecutor
from dataclasses import dataclass, field

from django.conf import settings
from django.db import transaction
from django.utils import timezone

from apps.core.models import AuditLog
from apps.deploy.deployers import get_deployer
from apps.deploy.health import http_health, local_health
from apps.deploy.services import site_web_config
from apps.sites.models import Site

from . import verify
from .models import ACTION_STATUS, Experiment, ExperimentAssignment, Rollout, SiteAccessState
from .policy import InvalidRule, policies_for, validate_rule
from .signatures import HEALTH_BROWSER_UA, HEALTH_SEARCH_ENGINE_UA


def audit(action: str, target=None, *, actor=None, **details) -> None:
    AuditLog.record(AuditLog.Kind.CONFIG, target, actor=actor, action=f"crawler_{action}", **details)


def deployed_sites():
    return Site.objects.exclude(server=None).exclude(current_release="").select_related("domain", "server__provider")


def pending_site_ids(queryset=None) -> list[int]:
    """Ids of the deployed sites whose server does not have their current policy yet. A fixed number of queries,
    the sites as subqueries (no list of ids sent back to the database) and no Site objects: the overview asks
    this on every page load, for every site."""
    sites = (deployed_sites() if queryset is None else queryset).order_by().values("pk")
    states = dict(SiteAccessState.objects.filter(site__in=sites).values_list("site_id", "applied_hash"))
    policies = policies_for(sites)
    hashes: dict[int, str] = {}  # sites with the same settings share a policy object: hash each one once
    for p in policies.values():
        if id(p) not in hashes:
            hashes[id(p)] = p.access_hash()
    return [pk for pk, p in policies.items() if states.get(pk, "") != hashes[id(p)]]


def pending_sites(queryset=None) -> list[Site]:
    """The pending sites themselves (pending_site_ids), ordered by domain."""
    ids = pending_site_ids(queryset)
    return list(deployed_sites().filter(pk__in=ids).order_by("domain__name")) if ids else []


def _health(site, deployer, policy) -> tuple[list[str], list[str], list[dict]]:
    """Problems that undo the apply; warnings that do not (a test client answered otherwise than the policy
    says, a page that is not the template's); and every probe, for the Applies log."""
    domain = site.domain.name
    if site.server.provider.is_fake:
        result = local_health(deployer, domain)
        return result["problems"], [], []
    problems = [f"as {who}: {p}" for who, ua in (("a visitor", HEALTH_BROWSER_UA),
                                                   ("a search engine", HEALTH_SEARCH_ENGINE_UA))
                for p in http_health(domain, ua)["problems"]]  # fmt: skip
    checks = [verify.check(domain, policy, ua, name) for name, ua in verify.probes_for(policy)]
    return problems, [verify.describe(c) for c in checks if not c["ok"]], checks


@dataclass
class ServerPart:
    """One server's sites in an apply: their snippets and policies, prepared from the database."""

    server: object
    deployer: object
    sites: list
    configs: dict[str, str] = field(default_factory=dict)  # domain -> snippet
    policies: dict = field(default_factory=dict)  # site id -> AccessPolicy


def _prepare(server, sites) -> ServerPart:
    part = ServerPart(server, get_deployer(server), sites, policies=policies_for(sites))
    for site in sites:
        part.configs[site.domain.name] = site_web_config(site, part.deployer, part.policies[site.pk])
    return part


def _carry_out(part: ServerPart) -> dict[int, dict]:
    """Write, validate, reload, check each site, put back the ones that fail. Network only: runs in a thread."""
    at = timezone.now().isoformat()
    results = {s.pk: {"domain": s.domain.name, "server": part.server.name, "at": at, "ok": False,
                      "rolled_back": False} for s in part.sites}  # fmt: skip
    try:
        validated = part.deployer.write_web(part.configs)
    except Exception as exc:  # noqa: BLE001 - validate/reload/SSH refusals: the node already put the old ones back
        for r in results.values():
            r["error"] = str(exc)[-1500:]
        return results
    with ThreadPoolExecutor(max_workers=8) as pool:
        checks = dict(zip(part.sites, pool.map(lambda s: _health(s, part.deployer, part.policies[s.pk]),
                                               part.sites), strict=True))  # fmt: skip
    failing = [s for s, (problems, _, _) in checks.items() if problems]
    if failing:
        try:
            part.deployer.restore_web([s.domain.name for s in failing])
        except Exception as exc:  # noqa: BLE001 - reported on each failing site below
            for s in failing:
                results[s.pk]["restore_error"] = str(exc)[-500:]
    for site, (problems, warnings, probes) in checks.items():
        r = results[site.pk]
        r.update(validated=validated, warnings=warnings)
        if probes:
            r["probes"] = probes
        if problems:
            r.update(rolled_back=True, error="; ".join(problems)[:1500])
        else:
            r["ok"] = True
    return results


def _record(part: ServerPart, results: dict[int, dict]) -> None:
    states = {st.site_id: st for st in SiteAccessState.objects.filter(site__in=part.sites)}
    for site in part.sites:
        state = states.get(site.pk) or SiteAccessState.objects.create(site=site)
        result = results[site.pk]
        if result["ok"]:
            record_applied(state, part.configs[site.domain.name], part.policies[site.pk].access_hash(), result)
        else:
            state.last_result = result
            state.save(update_fields=["last_result", "updated_at"])


def apply_sites(sites) -> dict[int, dict]:
    """Apply the current policy to these sites, their servers in parallel (CRAWLER_ROLLOUT_PARALLEL at once)."""
    by_server = defaultdict(list)
    for site in sites:
        by_server[site.server_id].append(site)
    parts = [_prepare(group[0].server, group) for group in by_server.values()]
    with ThreadPoolExecutor(max_workers=max(1, settings.CRAWLER_ROLLOUT_PARALLEL)) as pool:
        outcomes = list(pool.map(_carry_out, parts))
    results = {}
    for part, outcome in zip(parts, outcomes, strict=True):
        _record(part, outcome)
        results.update(outcome)
    return results


def apply_site(site) -> dict:
    """Generate, validate, apply, check; put the previous config back if the site stopped answering."""
    return apply_sites([site])[site.pk]


def record_applied(state: SiteAccessState, config: str, access_hash: str, result: dict | None = None) -> None:
    if config != state.applied_config:
        state.previous_config = state.applied_config
    state.applied_config, state.applied_hash, state.applied_at = config, access_hash, timezone.now()
    state.last_result = result or {"ok": True, "at": timezone.now().isoformat(), "via": "deploy"}
    state.save()


def rollback_site(site, actor=None) -> dict:
    """The node's previous snippet back (the one before the last apply or deploy)."""
    state, _ = SiteAccessState.objects.get_or_create(site=site)
    restored = bool(get_deployer(site.server).restore_web([site.domain.name]))
    if restored and state.previous_config:
        state.applied_config, state.previous_config = state.previous_config, state.applied_config
        state.applied_hash = ""  # unknown which policy that was: the site shows as pending until the next apply
        state.applied_at = timezone.now()
        state.last_result = {"ok": True, "at": timezone.now().isoformat(), "via": "rollback"}
        state.save()
    audit("rollback", site, actor=actor, restored=restored)
    return {"restored": restored}


# --- rollouts -------------------------------------------------------------------------------------------
def start_rollout(site_ids: list[int], reason: str, actor=None, batch_size: int | None = None) -> Rollout:
    from .tasks import run_rollout

    rollout = Rollout.objects.create(reason=reason[:200], site_ids=sorted(set(site_ids)), created_by=actor,
                                     batch_size=batch_size or settings.CRAWLER_ROLLOUT_BATCH)  # fmt: skip
    audit("rollout", rollout, actor=actor, sites=len(rollout.site_ids), reason=reason)
    if settings.CELERY_TASK_ALWAYS_EAGER:
        run_rollout(rollout.pk)
        rollout.refresh_from_db()
    else:
        transaction.on_commit(lambda: run_rollout.delay(rollout.pk))
    return rollout


def reapply_gated(changed_lists: set[str]) -> int:
    """After a refresh of the published IP lists: apply the sites behind a gate that lets in a list that changed, or
    all of them when the platform's own address did (its checks would be turned away). Those sites have nothing
    else to wait for an admin's apply: only sites whose config is due get it (whatever else is pending on them
    goes too, as with any apply)."""
    from apps.traffic.ranges import PLATFORM

    if not changed_lists:
        return 0
    sites = deployed_sites().filter(access_gate__gate__enabled=True)
    if PLATFORM not in changed_lists:
        sites = sites.filter(access_gate__gate__lists__name__in=changed_lists).distinct()
    ids = pending_site_ids(sites)
    if ids:
        start_rollout(ids, f"Published IP lists changed: {', '.join(sorted(changed_lists))}")
    return len(ids)


def waves(server_ids: list[int], size: int) -> list[list[int]]:
    """A canary server alone, then waves of `size` servers."""
    return [server_ids[:1]] + [server_ids[i : i + size] for i in range(1, len(server_ids), size)] if server_ids else []


def run_rollout(rollout_id: int) -> str:
    rollout = Rollout.objects.get(pk=rollout_id)
    if rollout.status not in (Rollout.Status.PENDING, Rollout.Status.RUNNING):
        return rollout.status
    rollout.status = Rollout.Status.RUNNING
    rollout.save(update_fields=["status", "updated_at"])
    todo = [s for s in deployed_sites().filter(pk__in=rollout.site_ids)
            if str(s.pk) not in rollout.results]  # a resumed rollout skips what is done  # fmt: skip
    for site_id in set(rollout.site_ids) - {s.pk for s in todo} - {int(k) for k in rollout.results}:
        rollout.results[str(site_id)] = {"ok": True, "skipped": "not deployed"}
    by_server = defaultdict(list)
    for site in sorted(todo, key=lambda s: rollout.site_ids.index(s.pk)):
        by_server[site.server_id].append(site)
    rollout.status = Rollout.Status.SUCCEEDED
    for wave in waves(list(by_server), rollout.batch_size):
        results = apply_sites([site for server_id in wave for site in by_server[server_id]])
        rollout.results.update({str(k): v for k, v in results.items()})
        rollout.save(update_fields=["results", "updated_at"])
        if not all(r["ok"] for r in results.values()):
            rollout.status = Rollout.Status.HALTED
            break
    rollout.finished_at = timezone.now()
    rollout.save(update_fields=["status", "finished_at", "updated_at"])
    audit("rollout_finished", rollout, status=rollout.status,
          failed=[k for k, v in rollout.results.items() if not v.get("ok")])  # fmt: skip
    return rollout.status


# --- experiments ----------------------------------------------------------------------------------------
class ExperimentError(Exception):
    pass


def check_experiment(exp: Experiment) -> None:
    variants = list(exp.variants.select_related("template"))
    rules = list(exp.rules.all())
    sites = list(exp.sites.select_related("domain", "server__provider"))
    if len(variants) < 2:
        raise ExperimentError("An experiment needs at least two variants")
    if not rules:
        raise ExperimentError("Pick the test clients (rules) the variants apply to")
    if len(sites) < len(variants):
        raise ExperimentError("Each variant needs at least one site")
    for rule in rules:
        for v in variants:
            try:
                validate_rule(pattern=rule.pattern, match=rule.match, category=rule.category, action=v.action)
            except InvalidRule as exc:
                raise ExperimentError(f"{rule.name} / variant {v.key}: {exc}") from exc
    for v in variants:
        if v.template_id is None:
            continue
        if v.template.status != ACTION_STATUS.get(v.action):
            answers = ACTION_STATUS.get(v.action) or "with the site itself"
            raise ExperimentError(f"Variant {v.key}: {v.template.name} is a {v.template.status} page, "
                                  f"the variant answers {answers}")  # fmt: skip
        if v.template.current_id is None:
            raise ExperimentError(f"Variant {v.key}: the page {v.template.name} has no content yet")
    sources = list(exp.sources.all())
    if exp.environment == Experiment.Environment.CONTROLLED and not any(s.enabled for s in sources):
        raise ExperimentError("A controlled experiment answers only its test sources: pick at least one enabled")
    if exp.environment == Experiment.Environment.ALL_TRAFFIC and sources:
        raise ExperimentError("All traffic means every client: clear the test sources, or choose Controlled")
    if exp.environment == Experiment.Environment.SANDBOX:
        if sources:
            raise ExperimentError("The sandbox has no real clients to scope: clear the test sources")
        real = [s.domain.name for s in sites if s.server_id and not s.server.provider.is_fake]
        if real:
            raise ExperimentError(f"The sandbox runs on test servers only; on real ones: {', '.join(real[:10])}")
    not_deployed = [s.domain.name for s in sites if s.server_id is None or not s.current_release]
    if not_deployed:
        raise ExperimentError(f"Not deployed: {', '.join(not_deployed[:10])}")
    busy = (ExperimentAssignment.objects.filter(site__in=sites, experiment__status=Experiment.Status.RUNNING)
            .exclude(experiment=exp).select_related("site__domain", "experiment"))  # fmt: skip
    if busy:
        raise ExperimentError("Already in a running experiment: " +
                              ", ".join(f"{a.site} ({a.experiment})" for a in busy[:10]))  # fmt: skip


def assign(exp: Experiment) -> list[ExperimentAssignment]:
    """Sites ordered by their hash bucket, then cut into consecutive groups sized by the variants' weights.

    The same seed and sites give the same split; each assignment keeps its bucket, so it can be checked."""
    variants = sorted(exp.variants.all(), key=lambda v: v.key)
    total = sum(v.weight for v in variants)
    sites = sorted(exp.sites.all(), key=lambda s: (exp.bucket(s.pk), s.pk))
    ExperimentAssignment.objects.filter(experiment=exp).delete()
    out = []
    for i, site in enumerate(sites):
        point, acc = (i + 0.5) / len(sites) * total, 0
        variant = variants[-1]
        for v in variants:
            acc += v.weight
            if point < acc:
                variant = v
                break
        out.append(ExperimentAssignment.objects.create(experiment=exp, site=site, variant=variant,
                                                       bucket=exp.bucket(site.pk)))  # fmt: skip
    return out


def start_experiment(exp: Experiment, actor=None) -> Rollout:
    if exp.status != Experiment.Status.DRAFT:
        raise ExperimentError("Only a draft can be started")
    check_experiment(exp)
    with transaction.atomic():
        assignments = assign(exp)
        exp.status, exp.started_at = Experiment.Status.RUNNING, timezone.now()
        exp.save(update_fields=["status", "started_at", "updated_at"])
        audit("experiment_started", exp, actor=actor, seed=exp.seed, environment=exp.environment,
              sources=list(exp.sources.filter(enabled=True).values_list("cidr", flat=True)),
              assignments={a.site.domain.name: {"variant": a.variant.key, "bucket": a.bucket} for a in assignments},
              variants={v.key: {"action": v.action, "template": v.template.name if v.template else None}
                        for v in exp.variants.select_related("template")},
              rules=list(exp.rules.values_list("name", flat=True)))  # fmt: skip
    return start_rollout([a.site_id for a in assignments], f"experiment started: {exp.name}", actor)


def stop_experiment(exp: Experiment, actor=None) -> Rollout:
    if exp.status != Experiment.Status.RUNNING:
        raise ExperimentError("The experiment is not running")
    exp.status, exp.stopped_at = Experiment.Status.STOPPED, timezone.now()
    exp.save(update_fields=["status", "stopped_at", "updated_at"])
    audit("experiment_stopped", exp, actor=actor)
    site_ids = list(exp.assignments.values_list("site_id", flat=True))
    return start_rollout(site_ids, f"experiment stopped: {exp.name}", actor)
