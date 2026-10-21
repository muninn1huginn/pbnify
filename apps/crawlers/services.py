"""Applying crawler policies to sites safely, and running experiments.

An apply goes through the same path as a deploy (apps.deploy.services.configure_site_web): the node keeps
the working snippet, validates the new one with `caddy validate`, reloads. Then the platform checks the site
over HTTP as a visitor and as a search engine; if either does not get the site, the old snippet goes back.
Changes to many sites go out as a rollout: one canary site, then batches; the first failure stops it.
"""

from django.conf import settings
from django.db import transaction
from django.utils import timezone

from apps.core.models import AuditLog
from apps.deploy.deployers import get_deployer
from apps.deploy.health import http_health, local_health
from apps.deploy.services import configure_site_web
from apps.sites.models import Site

from .models import Action, Experiment, ExperimentAssignment, Rollout, SiteAccessState
from .policy import InvalidRule, effective_policy, policies_for, validate_rule
from .signatures import HEALTH_BROWSER_UA, HEALTH_SEARCH_ENGINE_UA

EXPECTED_STATUS = {Action.FORBID: 403, Action.THROTTLE: 429}


def audit(action: str, target=None, *, actor=None, **details) -> None:
    AuditLog.record(AuditLog.Kind.CONFIG, target, actor=actor, action=f"crawler_{action}", **details)


def deployed_sites():
    return Site.objects.exclude(server=None).exclude(current_release="").select_related("domain", "server__provider")


def pending_sites(queryset=None) -> list[Site]:
    """Deployed sites whose server does not have their current policy yet (a fixed number of queries)."""
    sites = list(deployed_sites() if queryset is None else queryset)
    states = dict(SiteAccessState.objects.filter(site__in=sites).values_list("site_id", "applied_hash"))
    policies = policies_for(sites)
    return [s for s in sites if states.get(s.pk, "") != policies[s.pk].access_hash()]


def _health(site, deployer, policy) -> tuple[list[str], list[str]]:
    """Problems that undo the apply, and warnings that do not (a test client still let through)."""
    domain = site.domain.name
    if site.server.provider.is_fake:
        result = local_health(deployer, domain)
        return result["problems"], []
    problems = [f"as {who}: {p}" for who, ua in (("a visitor", HEALTH_BROWSER_UA),
                                                   ("a search engine", HEALTH_SEARCH_ENGINE_UA))
                for p in http_health(domain, ua)["problems"]]  # fmt: skip
    warnings = []
    for entry in policy.entries:
        expected = EXPECTED_STATUS.get(entry.action)
        if not expected or not entry.sample_user_agent:
            continue
        if entry.action == Action.THROTTLE and settings.CRAWLER_RATE_LIMIT_PLUGIN:
            continue  # a real limiter lets the first requests through
        got = http_health(domain, entry.sample_user_agent)["status_code"]
        if got != expected:
            warnings.append(f"{entry.name}: expected {expected}, got {got}")
    return problems, warnings


def apply_site(site) -> dict:
    """Generate, validate, apply, check; put the previous config back if the site stopped answering."""
    deployer = get_deployer(site.server)
    state, _ = SiteAccessState.objects.get_or_create(site=site)
    policy = effective_policy(site)
    result = {"domain": site.domain.name, "at": timezone.now().isoformat(), "ok": False, "rolled_back": False}
    try:
        applied = configure_site_web(site, deployer)
    except Exception as exc:  # noqa: BLE001 - validate/reload/SSH refusals: the node already kept the old config
        result["error"] = str(exc)[-1500:]
        state.last_result = result
        state.save(update_fields=["last_result", "updated_at"])
        return result
    result["validated"] = applied["validated"]
    problems, warnings = _health(site, deployer, policy)
    result["warnings"] = warnings
    if problems:
        deployer.restore_web(site.domain.name)
        result.update(rolled_back=True, error="; ".join(problems)[:1500])
        state.last_result = result
        state.save(update_fields=["last_result", "updated_at"])
        return result
    result["ok"] = True
    record_applied(state, applied["config"], applied["access_hash"], result)
    return result


def record_applied(state: SiteAccessState, config: str, access_hash: str, result: dict | None = None) -> None:
    if config != state.applied_config:
        state.previous_config = state.applied_config
    state.applied_config, state.applied_hash, state.applied_at = config, access_hash, timezone.now()
    state.last_result = result or {"ok": True, "at": timezone.now().isoformat(), "via": "deploy"}
    state.save()


def rollback_site(site, actor=None) -> dict:
    """The node's previous snippet back (the one before the last apply or deploy)."""
    state, _ = SiteAccessState.objects.get_or_create(site=site)
    restored = get_deployer(site.server).restore_web(site.domain.name)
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


def batches(ids: list[int], size: int) -> list[list[int]]:
    """A canary site alone, then batches of `size`."""
    return [ids[:1]] + [ids[i : i + size] for i in range(1, len(ids), size)] if ids else []


def run_rollout(rollout_id: int) -> str:
    rollout = Rollout.objects.get(pk=rollout_id)
    if rollout.status not in (Rollout.Status.PENDING, Rollout.Status.RUNNING):
        return rollout.status
    rollout.status = Rollout.Status.RUNNING
    rollout.save(update_fields=["status", "updated_at"])
    sites = {s.pk: s for s in deployed_sites().filter(pk__in=rollout.site_ids)}
    for batch in batches(rollout.site_ids, rollout.batch_size):
        failed = False
        for site_id in batch:
            if str(site_id) in rollout.results:
                continue  # resumed after a worker restart
            site = sites.get(site_id)
            result = apply_site(site) if site else {"ok": True, "skipped": "not deployed"}
            rollout.results[str(site_id)] = result
            rollout.save(update_fields=["results", "updated_at"])
            failed = failed or not result["ok"]
        if failed:
            rollout.status = Rollout.Status.HALTED
            break
    else:
        rollout.status = Rollout.Status.SUCCEEDED
    rollout.finished_at = timezone.now()
    rollout.save(update_fields=["status", "finished_at", "updated_at"])
    audit("rollout_finished", rollout, status=rollout.status,
          failed=[k for k, v in rollout.results.items() if not v.get("ok")])  # fmt: skip
    return rollout.status


# --- experiments ----------------------------------------------------------------------------------------
class ExperimentError(Exception):
    pass


def check_experiment(exp: Experiment) -> None:
    variants = list(exp.variants.all())
    rules = list(exp.rules.all())
    sites = list(exp.sites.all())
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
        audit("experiment_started", exp, actor=actor, seed=exp.seed,
              assignments={a.site.domain.name: {"variant": a.variant.key, "bucket": a.bucket} for a in assignments},
              variants={v.key: v.action for v in exp.variants.all()},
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
