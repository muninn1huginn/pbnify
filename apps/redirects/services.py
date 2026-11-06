"""What an operator does with a site's redirects, and the bridge between the rules in the database and the pure
code (urls, graph, render). Every change is audited; none reaches the site before a deploy (pipeline.py).

States: an edit makes a rule a draft; validate() makes the drafts that pass "validated" (or keeps them drafts
with their issues); request_deploy() checks the site's whole set again and queues the deploy, which makes them
"active" (or "failed" with the reason). A disabled rule is "disabled"; a deleted one that is on the site stays
until the deploy that takes it out.
"""

from django.core.exceptions import ValidationError
from django.db import IntegrityError, transaction
from django.db.models import Count, Q

from apps.core.jobs import create_job
from apps.core.models import AuditLog, Job
from apps.core.tasks import enqueue_job
from apps.notifications.events import emit

from . import graph, render
from .models import RedirectRevision, RedirectRule, RedirectSettings
from .site import site_pages
from .urls import InvalidUrl, parse_destination, parse_source

S = RedirectRule.State
DEPLOY_JOB = "redirects_deploy"
FIELDS = ("source", "destination_url", "status_code", "match_type", "query_policy", "enabled", "description")


def audit(action: str, site, user, **details) -> None:
    AuditLog.record(AuditLog.Kind.CONFIG, site, actor=user, action=f"redirect_{action}", **details)


# --- the rules as the pure code sees them ------------------------------------------------------------------


def as_graph(rule: RedirectRule, key: str | None = None) -> graph.Rule:
    return graph.Rule(key or str(rule.pk), rule.source_path, rule.destination_url, rule.status_code, rule.match_type,
                      rule.source_query, rule.query_policy, rule.source_host)  # fmt: skip


# Rules the site does not serve as they stand: to be removed, changed and ready, or switched off but still live.
# The same as rule_json's "pending" (wanted != live) for every rule that can go out, in SQL: summed per site.
UNDEPLOYED = (Q(remove_on_deploy=True) | Q(state__in=["validated", "pending", "failed"])
              | Q(enabled=False, live__isnull=False))  # fmt: skip


def undeployed(rules) -> list[dict]:
    """Per site, how many of these rules wait for a deploy: what the Redirects page puts above the list."""
    rows = (rules.filter(UNDEPLOYED).values("site_id", "site__domain__name").annotate(n=Count("id"))
            .order_by("site__domain__name"))  # fmt: skip
    return [{"site": r["site_id"], "domain": r["site__domain__name"], "changes": r["n"]} for r in rows]


def snapshot(rule: RedirectRule) -> dict:
    """What the site serves of a rule: everything the snippet is rendered from."""
    return {"path": rule.source_path, "query": rule.source_query, "match": rule.match_type,
            "destination": rule.destination_url, "policy": rule.query_policy, "status": rule.status_code}  # fmt: skip


def line(rule_id: int, data: dict) -> render.Line:
    return render.Line(rule_id, data["path"], data["query"], data["match"], data["destination"], data["policy"],
                       data["status"])  # fmt: skip


def live_config(site) -> str:
    """The redirect lines of the site's snippet as they are live: every rule's copy from its last deploy."""
    from .site import site_served

    rules = RedirectRule.objects.filter(site=site, live__isnull=False).only("pk", "live")
    return render.render([line(r.pk, r.live) for r in rules], existing=site_served(site))


def candidates(site):
    """The rules a deploy puts on the site: enabled and not deleted."""
    return RedirectRule.objects.filter(site=site, enabled=True, remove_on_deploy=False)


def candidate_config(site) -> str:
    from .site import site_served

    return render.render([line(r.pk, snapshot(r)) for r in candidates(site)], existing=site_served(site))


# --- one rule ----------------------------------------------------------------------------------------------


def cleaned(site, data: dict, rule: RedirectRule | None = None, *, allow_external: bool | None = None) -> dict:
    """The fields of a rule from what an operator or a CSV gave: its source and destination parsed (urls.py).
    ValidationError {field: message}. allow_external: the setting, when the caller (a CSV) read it once already."""
    out = {k: v for k, v in data.items() if k in FIELDS and k != "source"}
    domain = site.domain.name
    if "source" in data or rule is None:
        try:
            src = parse_source(data.get("source", ""), domain)
        except InvalidUrl as exc:
            raise ValidationError({"source": str(exc)}) from exc
        out |= {"source_host": src.host, "source_path": src.path, "source_query": src.query}
    if "destination_url" in data or rule is None:
        try:
            if allow_external is None:
                allow_external = RedirectSettings.current().allow_external
            dest = parse_destination(data.get("destination_url", ""), domain, allow_external=allow_external)
        except InvalidUrl as exc:
            raise ValidationError({"destination_url": str(exc)}) from exc
        out["destination_url"] = dest.url
    return out


def _single_issues(site, rule: RedirectRule) -> list[dict]:
    """The rule's own issues among the site's rules (it may be the one making a loop)."""
    others = [as_graph(r) for r in candidates(site).exclude(pk=rule.pk)]
    found = graph.validate([*others, as_graph(rule)], pages=site_pages(site))
    return [i.as_dict() for i in found if str(rule.pk) in i.rules]


def save_rule(
    site, data: dict, user, rule: RedirectRule | None = None, *, check: bool = True, allow_external: bool | None = None
) -> RedirectRule:
    """A new rule or a change: a draft until it is validated, with its issues found at once (check; a batch
    checks its rules together afterwards instead)."""
    fields = cleaned(site, data, rule, allow_external=allow_external)
    created = rule is None
    rule = rule or RedirectRule(site=site, created_by=user if getattr(user, "pk", None) else None,
                                origin=data.get("origin", "manual"))  # fmt: skip
    for k, v in fields.items():
        setattr(rule, k, v)
    if not rule.enabled:
        rule.state = S.DISABLED
    elif rule.state != S.PENDING:
        rule.state = S.DRAFT
    try:
        with transaction.atomic():
            rule.save()
    except IntegrityError as exc:
        raise ValidationError({"source": f"A rule for {rule.source} already exists on this site"}) from exc
    if check:
        rule.issues = _single_issues(site, rule)
        rule.save(update_fields=["issues", "updated_at"])
    audit("created" if created else "changed", site, user, rule=rule.pk, source=rule.source,
          destination=rule.destination_url, fields=sorted(fields))  # fmt: skip
    return rule


def delete_rule(rule: RedirectRule, user) -> bool:
    """Gone at once when the site never had it; else taken out at the next deploy. True: deleted now."""
    audit("deleted", rule.site, user, rule=rule.pk, source=rule.source)
    if rule.live is None:
        rule.delete()
        return True
    RedirectRule.objects.filter(pk=rule.pk).update(remove_on_deploy=True, enabled=False, state=S.DISABLED)
    return False


def set_enabled(rules, enabled: bool, user) -> int:
    """Each rule switched; then each site's set checked once (not once a rule: a group may be thousands)."""
    sites = {}
    for rule in rules:
        save_rule(rule.site, {"enabled": enabled}, user, rule, check=False)
        sites[rule.site_id] = rule.site
    for site in sites.values():
        validate(site)
    return len(rules)


# --- the site's set ----------------------------------------------------------------------------------------


def validate(site, user=None) -> list[graph.Issue]:
    """The site's rules checked together; each keeps its issues. A draft without errors becomes validated, a
    validated one with errors a draft again. A loop is told."""
    rules = list(candidates(site))
    issues = graph.validate([as_graph(r) for r in rules], pages=site_pages(site))
    by_rule: dict[str, list[dict]] = {}
    for issue in issues:
        as_dict = issue.as_dict()
        for key in dict.fromkeys(issue.rules):
            by_rule.setdefault(key, []).append(as_dict)
    changed = []
    for rule in rules:
        mine = by_rule.get(str(rule.pk), [])
        errors = any(i["severity"] == "error" for i in mine)
        state = rule.state
        if state in (S.DRAFT, S.VALIDATED, S.FAILED):
            state = S.DRAFT if errors else S.VALIDATED
        if (mine, state) != (rule.issues, rule.state):
            rule.issues, rule.state = mine, state
            changed.append(rule)
    RedirectRule.objects.bulk_update(changed, ["issues", "state"], batch_size=500)
    loops = [i for i in issues if i.code == "loop"]
    if loops:
        emit("redirects.loop", obj=site, title=f"{site}: a redirect loop", message=loops[0].message,
             dedup_key=f"redirects.loop:site:{site.pk}", target_url="/redirects")  # fmt: skip
    if user is not None:
        audit("validated", site, user, errors=sum(1 for i in issues if i.severity == "error"), issues=len(issues))
    return issues


def deploy_job(site):
    return Job.objects.filter(job_type=DEPLOY_JOB, object_id=str(site.pk), content_type__model="site",
                              status__in=Job.ACTIVE).first()  # fmt: skip


def request_deploy(site, user) -> Job:
    """The site's rules checked as a whole and, with no error, queued to go live (the deploy job)."""
    if not site.server_id or not site.current_release:
        raise ValidationError("The site is not deployed on a server yet")
    if (job := deploy_job(site)) is not None:
        return job
    issues = validate(site)
    errors = [i for i in issues if i.severity == "error"]
    if errors:
        raise ValidationError([f"{i.message} ({', '.join(i.rules)})" for i in errors[:20]])
    changed = _pending_changes(site)
    if not changed:
        raise ValidationError("Nothing to deploy: the site serves its rules as they are")
    with transaction.atomic():
        candidates(site).exclude(state=S.ACTIVE).update(state=S.PENDING)
        job = create_job(DEPLOY_JOB, site, user=user)
    enqueue_job(job, queue="deploy")
    audit("deploy", site, user, job=job.pk, changes=changed)
    return job


def _pending_changes(site) -> int:
    """Rules whose deploy would change the site: new, edited, disabled or deleted since their last deploy."""
    n = 0
    for rule in RedirectRule.objects.filter(site=site):
        wanted = snapshot(rule) if rule.enabled and not rule.remove_on_deploy else None
        n += wanted != rule.live
    return n


def rollback(revision: RedirectRevision, user) -> Job:
    """The site's rules put back as an earlier deploy left them (rules it had come back; others are disabled),
    then deployed like any change."""
    site = revision.site
    wanted = {(r["path"], r["query"], r["match"]): r for r in revision.snapshot}
    with transaction.atomic():
        for rule in RedirectRule.objects.select_for_update().filter(site=site):
            data = wanted.pop((rule.source_path, rule.source_query, rule.match_type), None)
            if data is None:
                rule.enabled, rule.state = False, S.DISABLED
            else:
                rule.destination_url, rule.status_code = data["destination"], data["status"]
                rule.query_policy, rule.enabled, rule.remove_on_deploy, rule.state = (
                    data["policy"],
                    True,
                    False,
                    S.DRAFT,
                )
            rule.save()
        for data in wanted.values():  # deleted since: made again
            RedirectRule.objects.create(site=site, source_path=data["path"], source_query=data["query"],
                                        match_type=data["match"], destination_url=data["destination"],
                                        status_code=data["status"], query_policy=data["policy"], origin="rollback",
                                        created_by=user if getattr(user, "pk", None) else None)  # fmt: skip
    audit("rollback", site, user, revision=revision.pk)
    return request_deploy(site, user)


def record_revision(site, job, user, config: str) -> RedirectRevision:
    rules = RedirectRule.objects.filter(site=site, live__isnull=False).order_by("source_path", "source_query")
    return RedirectRevision.objects.create(site=site, snapshot=[r.live for r in rules], config=config,
                                           created_by=user, deployment=job)  # fmt: skip
