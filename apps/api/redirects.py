"""The Redirects page and a site's Redirects tab (apps.redirects): rules, CSV imports, issues, history, settings.

Every rule is reached through the sites the user may see (an operator: their projects' sites), and so is every
action on it; the settings are the admins'. Nothing here reaches a site but a deploy, which runs as a job.
"""

from django.core.exceptions import ValidationError
from django.db.models import OuterRef, Q, Subquery
from django.shortcuts import get_object_or_404
from rest_framework import serializers
from rest_framework.decorators import api_view, permission_classes, throttle_classes
from rest_framework.response import Response

from apps.core.models import Job
from apps.projects.access import is_admin, sites_for
from apps.redirects import auto, importer, services, tester
from apps.redirects.models import RedirectCheck, RedirectImportBatch, RedirectRevision, RedirectRule, RedirectSettings

from .common import visible_site
from .export import csv_response
from .permissions import Heavy, IsAdmin

PAGE_SIZE = 100
MAX_TESTED = 50  # rules a group Test asks at once: in the request, which must end in time
R = RedirectRule
# Read as plain values, a chunk at a time: a model with its site, domain, server and provider for each of 100 000
# rules was 10 of the export's 11 s.
EXPORT = [("source_url", lambda r: r["source_path"] + (f"?{r['source_query']}" if r["source_query"] else "")),
          ("destination_url", lambda r: r["destination_url"]), ("status_code", lambda r: r["status_code"]),
          ("match_type", lambda r: r["match_type"]), ("query_policy", lambda r: r["query_policy"]),
          ("enabled", lambda r: r["enabled"]), ("state", lambda r: r["state"]),
          ("description", lambda r: r["description"])]  # fmt: skip
EXPORT_FIELDS = ("source_path", "source_query", "destination_url", "status_code", "match_type", "query_policy",
                 "enabled", "state", "description")  # fmt: skip


def check_json(c: RedirectCheck | None) -> dict | None:
    if c is None:
        return None
    return {"url": c.url, "observed_status": c.observed_status, "observed_location": c.observed_location,
            "final_url": c.final_url, "final_status": c.final_status, "chain": c.chain, "hops": c.hops, "ok": c.ok,
            "result": c.result, "checked_at": c.checked_at}  # fmt: skip


def rule_json(r: RedirectRule) -> dict:
    wanted = services.snapshot(r) if r.enabled and not r.remove_on_deploy else None
    return {
        "id": r.pk, "site": r.site_id, "domain": r.site.domain.name, "source": r.source,
        "destination_url": r.destination_url, "status_code": r.status_code, "match_type": r.match_type,
        "query_policy": r.query_policy, "enabled": r.enabled, "state": r.state, "description": r.description,
        "origin": r.origin, "issues": r.issues, "error": r.error, "deployed_at": r.deployed_at,
        "pending": wanted != r.live, "remove_on_deploy": r.remove_on_deploy, "live_on_site": r.live is not None,
        "created_by": r.created_by.username if r.created_by else "", "updated_at": r.updated_at,
        "last_check": check_json(r._last_check if hasattr(r, "_last_check") else r.checks.first()),
    }  # fmt: skip


def rules_json(rules) -> list[dict]:
    """rule_json() for a page of rules, their last checks read in one query (not one a rule)."""
    last = RedirectCheck.objects.filter(rule=OuterRef("pk")).order_by("-checked_at", "-pk").values("pk")[:1]
    rows = list(rules.annotate(last_check_id=Subquery(last)))
    checks = RedirectCheck.objects.in_bulk([r.last_check_id for r in rows if r.last_check_id])
    for r in rows:
        r._last_check = checks.get(r.last_check_id)
    return [rule_json(r) for r in rows]


def _invalid(exc: ValidationError) -> Response:
    errors = exc.message_dict if hasattr(exc, "error_dict") else {"detail": exc.messages}
    return Response({"detail": "; ".join(m for ms in errors.values() for m in ms), "errors": errors}, status=400)


def _rules(request):
    return R.objects.filter(site__in=sites_for(request.user)).select_related(
        "site__domain", "site__server__provider", "created_by"
    )


def _rule(request, pk) -> RedirectRule:
    return get_object_or_404(_rules(request), pk=pk)


class RuleSerializer(serializers.Serializer):
    site = serializers.IntegerField(required=False)
    source = serializers.CharField(max_length=2000, required=False)
    destination_url = serializers.CharField(max_length=2000, required=False)
    status_code = serializers.ChoiceField(choices=R.Status.values, required=False)
    match_type = serializers.ChoiceField(choices=R.Match.values, required=False)
    query_policy = serializers.ChoiceField(choices=R.Query.values, required=False)
    enabled = serializers.BooleanField(required=False)
    description = serializers.CharField(max_length=500, required=False, allow_blank=True)


@api_view(["GET", "POST"])
def redirects(request):
    """GET: the rules of the sites the user may see, filtered (?site, ?state, ?q, ?issues=1, ?page) and paged.
    POST: a new rule (a draft)."""
    if request.method == "POST":
        form = RuleSerializer(data=request.data)
        if not form.is_valid():
            return Response({"detail": "Invalid rule", "errors": form.errors}, status=400)
        data = form.validated_data
        if "site" not in data or "source" not in data or "destination_url" not in data:
            return Response({"detail": "site, source and destination_url are required"}, status=400)
        try:
            rule = services.save_rule(visible_site(request, data.pop("site"), "server__provider"), data, request.user)
        except ValidationError as exc:
            return _invalid(exc)
        return Response(rule_json(rule), status=201)
    rules = _rules(request)
    params = request.query_params
    if (site := params.get("site", "")).isdigit():
        rules = rules.filter(site_id=int(site))
    if (project := params.get("project", "")).isdigit():
        rules = rules.filter(site__domain__project_id=int(project))
    waiting = services.undeployed(rules)  # per site, whatever the other filters: what a deploy would change
    if state := params.get("state"):
        rules = rules.filter(state=state)
    if q := params.get("q", "").strip():
        rules = rules.filter(Q(source_path__icontains=q) | Q(destination_url__icontains=q) | Q(
            site__domain__name__icontains=q))  # fmt: skip
    if params.get("issues"):
        rules = rules.exclude(issues=[])
    total = rules.count()
    page = max(1, int(params["page"])) if params.get("page", "").isdigit() else 1
    rows = rules.order_by("site__domain__name", "source_path")[(page - 1) * PAGE_SIZE : page * PAGE_SIZE]
    return Response({"count": total, "results": rules_json(rows), "undeployed": waiting})


@api_view(["PATCH", "DELETE"])
def redirect(request, pk):
    rule = _rule(request, pk)
    if request.method == "DELETE":
        gone = services.delete_rule(rule, request.user)
        return Response({"deleted": gone, "remove_on_deploy": not gone})
    form = RuleSerializer(data=request.data, partial=True)
    if not form.is_valid():
        return Response({"detail": "Invalid rule", "errors": form.errors}, status=400)
    data = {k: v for k, v in form.validated_data.items() if k != "site"}
    try:
        rule = services.save_rule(rule.site, data, request.user, rule)
    except ValidationError as exc:
        return _invalid(exc)
    return Response(rule_json(rule))


@api_view(["POST"])
def redirects_bulk(request):
    """{"ids": [...], "action": enable | disable | delete | validate | deploy | test}: on the user's rules."""
    rules = list(_rules(request).filter(pk__in=request.data.get("ids") or []))
    action = request.data.get("action")
    sites = {r.site_id: r.site for r in rules}
    out = {"rules": len(rules)}
    try:
        if action in ("enable", "disable"):
            out["changed"] = services.set_enabled(rules, action == "enable", request.user)
        elif action == "delete":
            out["deleted"] = sum(services.delete_rule(r, request.user) for r in rules)
        elif action == "validate":
            out["issues"] = sum(len(services.validate(s, request.user)) for s in sites.values())
        elif action == "deploy":
            out["jobs"] = [services.request_deploy(s, request.user).pk for s in sites.values()]
        elif action == "test":
            if len(rules) > MAX_TESTED:
                raise ValidationError(f"At most {MAX_TESTED} rules are tested at once")
            pairs = [(r, services.snapshot(r) if r.live is None else r.live) for r in rules]
            out["ok"] = sum(_explained(c.rule, c).ok for c in tester.check_many(pairs))
        else:
            return Response({"detail": "action: enable, disable, delete, validate, deploy or test"}, status=400)
    except ValidationError as exc:
        return _invalid(exc)
    return Response(out)


@api_view(["GET"])
def redirects_export(request):
    rules = _rules(request)
    if (site := request.query_params.get("site", "")).isdigit():
        rules = rules.filter(site_id=int(site))
    rows = rules.order_by("site__domain__name", "source_path").values(*EXPORT_FIELDS)
    return csv_response("redirects", EXPORT, rows.iterator(chunk_size=2000))


@api_view(["POST"])
def redirects_validate(request):
    site = visible_site(request, request.data.get("site"), "server__provider")
    issues = services.validate(site, request.user)
    return Response({"issues": [i.as_dict() for i in issues]})


@api_view(["POST"])
def redirects_deploy(request):
    site = visible_site(request, request.data.get("site"), "server__provider")
    try:
        job = services.request_deploy(site, request.user)
    except ValidationError as exc:
        return _invalid(exc)
    return Response({"job": job.pk, "status": job.status})


@api_view(["POST"])
@throttle_classes([Heavy])
def redirects_test(request):
    """Ask a rule on the live site now (as it is live, or as it would be when not deployed yet)."""
    rule = _rule(request, request.data.get("rule"))
    return Response(check_json(_explained(rule, tester.check(rule, rule.live or services.snapshot(rule)))))


def _explained(rule: RedirectRule, check: RedirectCheck) -> RedirectCheck:
    """A test of a rule the site does not serve as it is says so: a draft fails until it is deployed."""
    if rule.live is None and not check.ok:
        check.result = f"not on the site yet: a draft until deployed (Validate, then Deploy). The site: {check.result}"
    elif rule.live is not None and rule.live != services.snapshot(rule):
        check.result = f"{check.result} (the deployed version: the edit is not on the site until the next deploy)"
    else:
        return check
    check.save(update_fields=["result"])
    return check


@api_view(["GET"])
def redirects_issues(request):
    """Every rule with something to say, by site, and the chains to shorten."""
    rules = _rules(request).exclude(issues=[])
    if (site := request.query_params.get("site", "")).isdigit():
        rules = rules.filter(site_id=int(site))
    return Response({"results": rules_json(rules.order_by("site__domain__name", "source_path")[:500])})


@api_view(["POST"])
def redirects_shorten(request):
    """A chain's suggestion applied: {"rule": id, "destination": url} (the operator confirmed it)."""
    rule = _rule(request, request.data.get("rule"))
    try:
        rule = services.save_rule(rule.site, {"destination_url": request.data.get("destination", "")}, request.user,
                                  rule)  # fmt: skip
    except ValidationError as exc:
        return _invalid(exc)
    return Response(rule_json(rule))


@api_view(["GET"])
def redirects_history(request):
    """A site's deploys (revisions and jobs) and its imports."""
    site = visible_site(request, request.query_params.get("site"), "server__provider")
    revisions = RedirectRevision.objects.filter(site=site).select_related("created_by")[:50]
    jobs = Job.objects.filter(job_type=services.DEPLOY_JOB, content_type__model="site", object_id=str(site.pk))
    imports = RedirectImportBatch.objects.filter(site=site).order_by("-created_at")[:20]
    return Response({
        "revisions": [{"id": v.pk, "created_at": v.created_at, "rules": len(v.snapshot), "job": v.deployment_id,
                       "by": v.created_by.username if v.created_by else ""} for v in revisions],
        "deploys": [{"id": j.pk, "status": j.status, "error": j.error, "created_at": j.created_at,
                     "finished_at": j.finished_at} for j in jobs.order_by("-created_at")[:20]],
        "imports": [{"id": b.pk, "filename": b.filename, "status": b.status, "total": b.total_rows,
                     "valid": b.valid_rows, "invalid": b.invalid_rows, "applied": b.applied_rows,
                     "created_at": b.created_at} for b in imports],
    })  # fmt: skip


@api_view(["POST"])
def redirects_rollback(request):
    revision = get_object_or_404(RedirectRevision.objects.filter(site__in=sites_for(request.user)),
                                 pk=request.data.get("revision"))  # fmt: skip
    try:
        job = services.rollback(revision, request.user)
    except ValidationError as exc:
        return _invalid(exc)
    return Response({"job": job.pk})


@api_view(["POST"])
@throttle_classes([Heavy])
def redirects_import(request):
    """A CSV read and checked (multipart "file", or "csv" as text) for ?site: the preview, nothing applied."""
    site = visible_site(request, request.data.get("site"), "server__provider")
    upload = request.FILES.get("file")
    try:
        text = upload.read().decode("utf-8") if upload else request.data.get("csv", "")
        batch = importer.preview(site, text, filename=upload.name if upload else "", user=request.user,
                                 mode=request.data.get("mode") or RedirectImportBatch.Mode.SKIP)  # fmt: skip
    except UnicodeDecodeError:
        return Response({"detail": "The file is not UTF-8"}, status=400)
    except ValidationError as exc:
        return _invalid(exc)
    return Response(batch_json(batch))


def batch_json(b: RedirectImportBatch) -> dict:
    return {"id": b.pk, "site": b.site_id, "filename": b.filename, "mode": b.mode, "status": b.status,
            "total": b.total_rows, "valid": b.valid_rows, "invalid": b.invalid_rows, "rows": b.rows}  # fmt: skip


def _batch(request, pk) -> RedirectImportBatch:
    return get_object_or_404(RedirectImportBatch.objects.filter(site__in=sites_for(request.user)), pk=pk)


@api_view(["POST"])
def redirects_import_apply(request, pk):
    """The confirmed rows: {"lines": [...]} or every valid one."""
    batch = _batch(request, pk)
    lines = request.data.get("lines")
    try:
        out = importer.apply(batch, request.user, [int(n) for n in lines] if lines is not None else None)
    except (ValidationError, ValueError) as exc:
        return _invalid(exc if isinstance(exc, ValidationError) else ValidationError(str(exc)))
    return Response(out)


@api_view(["GET"])
def redirects_import_report(request, pk):
    batch = _batch(request, pk)
    columns = [("line", lambda r: r["line"]), ("source_url", lambda r: r["source"]),
               ("destination_url", lambda r: r["destination"]), ("status_code", lambda r: r["status"]),
               ("action", lambda r: r["action"]), ("errors", lambda r: "; ".join(r["errors"])),
               ("warnings", lambda r: "; ".join(r["warnings"]))]  # fmt: skip
    return csv_response(f"redirects-import-{batch.pk}", columns, batch.rows)


@api_view(["POST"])
def redirects_suggest(request):
    """Drafts from the site's own history: the archive's addresses with a query (a restored site)."""
    site = visible_site(request, request.data.get("site"), "server__provider")
    return Response({"created": auto.wayback_addresses(site, request.user)})


class SettingsSerializer(serializers.ModelSerializer):
    max_hops = serializers.IntegerField(min_value=1, max_value=20)

    class Meta:
        model = RedirectSettings
        fields = ("allow_external", "test_external", "max_hops", "verify_after_deploy")


@api_view(["GET", "PUT"])
@permission_classes([IsAdmin])
def redirects_settings(request):
    cfg = RedirectSettings.current()
    if request.method == "PUT":
        form = SettingsSerializer(cfg, data=request.data, partial=True)
        if not form.is_valid():
            return Response({"detail": "Invalid settings", "errors": form.errors}, status=400)
        form.save()
        services.audit("settings", None, request.user, fields=sorted(form.validated_data))
    return Response(SettingsSerializer(cfg).data | {"can_edit": is_admin(request.user)})
