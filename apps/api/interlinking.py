"""The Internal Linking page (apps.interlinking): overview, proposals, pages, graph, runs and a site's settings.

Everything is reached through the sites the user may see (an operator: their projects' sites). Changing a page
happens only in a run, as a revision of the page in Content; publishing it needs the publish right of Content.
The AI fallback's switches and budget are the admins'.
"""

from django.core.exceptions import ValidationError
from django.db.models import Count, Exists, OuterRef, Q
from django.shortcuts import get_object_or_404
from rest_framework import serializers
from rest_framework.decorators import api_view
from rest_framework.response import Response

from apps.interlinking import engine, services
from apps.interlinking.models import ANCHOR_TYPES, DEFAULT_WEIGHTS, InterlinkSettings, LinkEdge, LinkPage, LinkRun
from apps.interlinking.models import LinkSuggestion as Suggestion
from apps.projects.access import is_admin, sites_for

from .common import visible_site

PAGE_SIZE = 100
GRAPH_NODES = 400  # the graph view: the most linked pages; the tables have every one
AI_FIELDS = ("ai_enabled", "ai_max_calls_per_run", "ai_max_cost_per_run", "ai_max_tokens_per_call", "ai_batch_size",
             "ai_cache_enabled", "ai_fallback_only")  # fmt: skip


def _invalid(exc: ValidationError) -> Response:
    errors = exc.message_dict if hasattr(exc, "error_dict") else {"detail": exc.messages}
    return Response({"detail": "; ".join(m for ms in errors.values() for m in ms), "errors": errors}, status=400)


def _site_param(request):
    value = request.query_params.get("site", "")
    return visible_site(request, int(value)) if value.isdigit() else None


def _suggestions(request):
    """The proposals of the user's sites, but those being deleted (services.remove: gone from the lists at once)."""
    return (Suggestion.objects.filter(site__in=sites_for(request.user)).exclude(change__has_key=services.DELETING)
            .select_related("site__domain", "decided_by"))  # fmt: skip


def run_json(r: LinkRun, *, full: bool = False) -> dict:
    out = {"id": r.pk, "site": r.site_id, "kind": r.kind, "dry_run": r.dry_run, "status": r.status,
           "job": r.job_id, "job_status": r.job.status if r.job_id else None, "release": r.release,
           "stats": r.stats, "error": r.error, "by": r.started_by.username if r.started_by else "",
           "rolled_back": r.rolled_back_id, "ai_calls": r.ai_calls, "ai_cost_usd": str(r.ai_cost_usd),
           "created_at": r.created_at, "finished_at": r.finished_at,
           "summary": {k: v for k, v in r.result.items() if k != "pages"}}  # fmt: skip
    if full:
        out.update(issues=r.issues, result=r.result)
    return out


def suggestion_json(s: Suggestion) -> dict:
    return {"id": s.pk, "site": s.site_id, "domain": s.site.domain.name, "run": s.run_id, "source": s.source_path,
            "target": s.target_path, "anchor": s.anchor, "anchor_type": s.anchor_type, "context": s.context,
            "score": s.score, "signals": s.signals, "reasons": s.reasons, "warnings": s.warnings, "status": s.status,
            "error": s.error, "decided_by": s.decided_by.username if s.decided_by else "",
            "applied_run": s.applied_run_id, "live": bool(s.change.get("live")),
            "updated_at": s.updated_at}  # fmt: skip


def settings_json(cfg: InterlinkSettings, user) -> dict:
    fields = [f.name for f in InterlinkSettings._meta.fields
              if f.name not in ("id", "site", "created_at", "updated_at")]  # fmt: skip
    out = {f: getattr(cfg, f) for f in fields}
    out["ai_max_cost_per_run"] = str(cfg.ai_max_cost_per_run)
    out.update(site=cfg.site_id, can_edit_ai=is_admin(user), anchor_choices=list(ANCHOR_TYPES),
               signals=list(DEFAULT_WEIGHTS))  # fmt: skip
    return out


OVERVIEW_PAGE = 50


@api_view(["GET"])
def overview(request):
    """?site: the site's numbers; without it, one page (?page, ?q a part of the domain) of the user's sites that
    have been scanned."""
    if (site := _site_param(request)) is None:
        scanned = sites_for(request.user).filter(Exists(LinkPage.objects.filter(site=OuterRef("pk"))))
        if q := request.query_params.get("q", "").strip():
            scanned = scanned.filter(domain__name__icontains=q)
        count = scanned.count()
        page = request.query_params.get("page", "")
        page = max(1, min(int(page) if page.isdigit() else 1, -(-count // OVERVIEW_PAGE)))
        start = (page - 1) * OVERVIEW_PAGE
        ids = scanned.order_by("domain__name").values_list("pk", flat=True)[start : start + OVERVIEW_PAGE]
        rows = (LinkPage.objects.filter(site__in=list(ids)).values("site_id", "site__domain__name")
                .annotate(pages=Count("id"), orphans=Count("id", filter=Q(inbound=0) & ~Q(path="/")))
                .order_by("site__domain__name"))  # fmt: skip
        return Response({"sites": [{"site": r["site_id"], "domain": r["site__domain__name"], "pages": r["pages"],
                                    "orphans": r["orphans"]} for r in rows],
                         "count": count, "page": page, "page_size": OVERVIEW_PAGE})  # fmt: skip
    last = LinkRun.objects.filter(site=site).exclude(kind=LinkRun.Kind.ROLLBACK).first()
    scanned = (LinkRun.objects.filter(site=site, kind__in=["analyze", "suggest", "auto"], status="done")
               .exclude(release="").first())  # fmt: skip
    by_status = dict(Suggestion.objects.filter(site=site).exclude(change__has_key=services.DELETING)
                     .values_list("status").annotate(n=Count("id")))  # fmt: skip
    runs = LinkRun.objects.filter(site=site)
    return Response({
        "site": site.pk, "domain": site.domain.name,
        "pages": LinkPage.objects.filter(site=site).count(),
        "links": sum(LinkEdge.objects.filter(site=site).values_list("count", flat=True)),
        "orphans": LinkPage.objects.filter(site=site, inbound=0).exclude(path="/").count(),
        "broken": LinkEdge.objects.filter(site=site, target__isnull=True, status=404).count(),
        "suggestions": {s: by_status.get(s, 0) for s in Suggestion.Status.values},
        "last_run": run_json(last) if last else None,
        "last_scan": run_json(scanned, full=True) if scanned else None,
        "ai": {"enabled": InterlinkSettings.of(site).ai_enabled, "calls": sum(r.ai_calls for r in runs),
               "cost_usd": str(sum(r.ai_cost_usd for r in runs))},
        "settings": settings_json(InterlinkSettings.of(site), request.user),
    })  # fmt: skip


class RunSerializer(serializers.Serializer):
    site = serializers.IntegerField()
    kind = serializers.ChoiceField(choices=LinkRun.Kind.values)
    dry_run = serializers.BooleanField(default=False)
    full = serializers.BooleanField(default=False)
    ids = serializers.ListField(child=serializers.IntegerField(), required=False)
    undo = serializers.IntegerField(required=False)


@api_view(["GET", "POST"])
def runs(request):
    """GET ?site: the runs (history). POST: a run queued ({site, kind, dry_run, full, ids, undo})."""
    if request.method == "POST":
        form = RunSerializer(data=request.data)
        if not form.is_valid():
            return Response({"detail": "Invalid run", "errors": form.errors}, status=400)
        data = form.validated_data
        site = visible_site(request, data["site"])
        undo = get_object_or_404(LinkRun, pk=data["undo"], site=site) if data.get("undo") else None
        try:
            run = services.start(site, data["kind"], request.user, dry_run=data["dry_run"], full=data["full"],
                                 ids=data.get("ids"), undo=undo)  # fmt: skip
        except ValidationError as exc:
            return _invalid(exc)
        return Response(run_json(run, full=True), status=201)
    qs = LinkRun.objects.filter(site__in=sites_for(request.user)).select_related("job", "started_by")
    if site := _site_param(request):
        qs = qs.filter(site=site)
    page = max(1, int(request.query_params["page"])) if request.query_params.get("page", "").isdigit() else 1
    return Response({"count": qs.count(),
                     "results": [run_json(r) for r in qs[(page - 1) * PAGE_SIZE : page * PAGE_SIZE]]})  # fmt: skip


@api_view(["GET"])
def run_detail(request, pk):
    run = get_object_or_404(LinkRun.objects.filter(site__in=sites_for(request.user)), pk=pk)
    return Response(run_json(run, full=True))


@api_view(["POST"])
def run_cancel(request, pk):
    run = get_object_or_404(LinkRun.objects.filter(site__in=sites_for(request.user)), pk=pk)
    try:
        services.cancel(run, request.user)
    except ValidationError as exc:
        return _invalid(exc)
    return Response(run_json(run))


@api_view(["GET"])
def suggestions(request):
    """?site, ?status, ?q (a path or an anchor), ?page."""
    qs = _suggestions(request)
    params = request.query_params
    if site := _site_param(request):
        qs = qs.filter(site=site)
    if status := params.get("status"):
        qs = qs.filter(status=status)
    if q := params.get("q", "").strip():
        qs = qs.filter(Q(source_path__icontains=q) | Q(target_path__icontains=q) | Q(anchor__icontains=q))
    page = max(1, int(params["page"])) if params.get("page", "").isdigit() else 1
    rows = qs.order_by("-score", "pk")[(page - 1) * PAGE_SIZE : page * PAGE_SIZE]
    return Response({"count": qs.count(), "results": [suggestion_json(s) for s in rows]})


class EditSerializer(serializers.Serializer):
    anchor = serializers.CharField(max_length=300, required=False)
    target = serializers.CharField(max_length=1000, required=False)


@api_view(["PATCH"])
def suggestion(request, pk):
    s = get_object_or_404(_suggestions(request), pk=pk)
    form = EditSerializer(data=request.data)
    if not form.is_valid():
        return Response({"detail": "Invalid change", "errors": form.errors}, status=400)
    try:
        engine.edit(s, request.user, anchor=form.validated_data.get("anchor"),
                    target=form.validated_data.get("target"))  # fmt: skip
    except ValidationError as exc:
        return _invalid(exc)
    return Response(suggestion_json(s))


@api_view(["GET"])
def suggestion_preview(request, pk):
    s = get_object_or_404(_suggestions(request), pk=pk)
    try:
        return Response(engine.preview(s))
    except ValidationError as exc:
        return _invalid(exc)


@api_view(["GET"])
def suggestion_page_preview(request, pk):
    """{"url": the whole source page with the link in it}: a build for an AI site, so asked for on its own."""
    s = get_object_or_404(_suggestions(request), pk=pk)
    try:
        return Response({"url": engine.page_preview(s)})
    except ValidationError as exc:
        return _invalid(exc)


@api_view(["POST"])
def suggestions_bulk(request):
    """{"ids": [...], "action": approve | reject | reopen | take_out | delete}. take_out: the applied ones out of
    their pages (a rollback run a site); delete: the same, and every one chosen deleted (services.remove)."""
    chosen = list(_suggestions(request).filter(pk__in=request.data.get("ids") or []))
    action = request.data.get("action", "")
    if action in ("take_out", "delete"):
        out = services.remove(chosen, request.user, delete=action == "delete")
        return Response({**out, "changed": len(chosen) - len(out["skipped"]), "asked": len(chosen)})
    try:
        changed = services.decide(chosen, action, request.user)
    except ValidationError as exc:
        return _invalid(exc)
    return Response({"changed": changed, "asked": len(chosen)})


@api_view(["GET"])
def pages(request):
    """?site (required), ?issue (orphan | menu_only | low_inbound | many_outbound | deep), ?q, ?page."""
    site = _site_param(request)
    if site is None:
        return Response({"detail": "site is required"}, status=400)
    cfg = InterlinkSettings.of(site)
    qs = LinkPage.objects.filter(site=site)
    issue = request.query_params.get("issue", "")
    filters = {"orphan": Q(inbound=0) & ~Q(path="/"), "menu_only": Q(content_inbound=0, inbound__gt=0) & ~Q(path="/"),
               "low_inbound": Q(inbound__lt=cfg.min_inbound) & ~Q(path="/"), "many_outbound": Q(
                   outbound__gt=cfg.max_outbound), "deep": Q(depth__gt=cfg.max_depth) | Q(depth__isnull=True),
               "noindex": Q(noindex=True)}  # fmt: skip
    if issue in filters:
        qs = qs.filter(filters[issue])
    if q := request.query_params.get("q", "").strip():
        qs = qs.filter(Q(path__icontains=q) | Q(title__icontains=q))
    page = max(1, int(request.query_params["page"])) if request.query_params.get("page", "").isdigit() else 1
    rows = qs.order_by("path")[(page - 1) * PAGE_SIZE : page * PAGE_SIZE]
    fields = ("path", "title", "h1", "page_type", "inbound", "content_inbound", "outbound", "content_outbound",
              "external_links", "depth", "words", "noindex", "canonical", "in_sitemap", "editable",
              "scanned_at")  # fmt: skip
    return Response({"count": qs.count(), "results": [{f: getattr(r, f) for f in fields} for r in rows]})


@api_view(["GET"])
def page_links(request):
    """?site&path: a page's links out and in (the graph, one page at a time)."""
    site = _site_param(request)
    path = request.query_params.get("path", "")
    if site is None or not path:
        return Response({"detail": "site and path are required"}, status=400)
    row = get_object_or_404(LinkPage, site=site, path=path)

    def edge(e: LinkEdge, other: str) -> dict:
        return {"page": other, "anchor": e.anchor, "in_content": e.in_content, "status": e.status, "hops": e.hops,
                "final": e.final_path, "rel": e.rel, "count": e.count}  # fmt: skip

    out = [edge(e, e.target_path) for e in row.out_edges.all().order_by("target_path")]
    inbound = [edge(e, e.source.path) for e in row.in_edges.select_related("source").order_by("source__path")]
    return Response({"path": row.path, "title": row.title, "out": out, "in": inbound})


@api_view(["GET"])
def graph_view(request):
    """?site: the most linked pages and the links among them, for a picture (the tables have everything)."""
    site = _site_param(request)
    if site is None:
        return Response({"detail": "site is required"}, status=400)
    top = list(LinkPage.objects.filter(site=site).order_by("-inbound", "path")[:GRAPH_NODES])
    ids = {r.pk for r in top}
    edges = (LinkEdge.objects.filter(site=site, source_id__in=ids, target_id__in=ids)
             .values("source__path", "target__path", "in_content").distinct())  # fmt: skip
    return Response({
        "nodes": [{"id": r.path, "title": r.title, "inbound": r.inbound, "outbound": r.outbound, "depth": r.depth,
                   "orphan": r.inbound == 0 and r.path != "/"} for r in top],
        "edges": [{"source": e["source__path"], "target": e["target__path"], "content": e["in_content"]}
                  for e in edges if e["source__path"] != e["target__path"]],
        "total": LinkPage.objects.filter(site=site).count(),
    })  # fmt: skip


class SettingsSerializer(serializers.ModelSerializer):
    class Meta:
        model = InterlinkSettings
        exclude = ("id", "site", "created_at", "updated_at")

    def _fractions(self, value, name):
        if not 0 <= value <= 1:
            raise serializers.ValidationError(f"{name} is between 0 and 1")
        return value

    def validate_min_score(self, value):
        return self._fractions(value, "The minimum score")

    def validate_auto_min_score(self, value):
        return self._fractions(value, "The minimum score")

    def validate_anchor_repeat_share(self, value):
        return self._fractions(value, "The share")

    def validate_weights(self, value):
        if not isinstance(value, dict) or set(value) - set(DEFAULT_WEIGHTS):
            raise serializers.ValidationError(f"Weights of {', '.join(DEFAULT_WEIGHTS)}")
        if any(not isinstance(v, int | float) or v < 0 for v in value.values()) or not sum(value.values()):
            raise serializers.ValidationError("Weights are numbers of 0 or more, not all 0")
        return {**{k: 0 for k in DEFAULT_WEIGHTS}, **value}

    def validate_anchor_types(self, value):
        if not isinstance(value, list) or not value or set(value) - set(ANCHOR_TYPES):
            raise serializers.ValidationError(f"Anchor types, some of {', '.join(ANCHOR_TYPES)}")
        return list(dict.fromkeys(value))

    def _paths(self, value):
        if not isinstance(value, list) or not all(isinstance(p, str) and p.startswith("/") for p in value):
            raise serializers.ValidationError("Path prefixes, each starting with /")
        return value[:200]

    def validate_include_paths(self, value):
        return self._paths(value)

    def validate_exclude_paths(self, value):
        return self._paths(value)

    def validate_page_types(self, value):
        if not isinstance(value, list) or not all(isinstance(p, str) for p in value):
            raise serializers.ValidationError("A list of page types")
        return value[:50]

    def validate_strip_query(self, value):
        if not isinstance(value, list) or not all(isinstance(p, str) and p for p in value):
            raise serializers.ValidationError("A list of query parameter names (a prefix ends with _)")
        return value[:100]


@api_view(["GET", "PATCH"])
def site_settings(request, pk):
    site = visible_site(request, pk)
    cfg = InterlinkSettings.of(site)
    if request.method == "PATCH":
        if any(f in request.data for f in AI_FIELDS) and not is_admin(request.user):
            return Response({"detail": "The AI fallback's settings are the admins'"}, status=403)
        form = SettingsSerializer(cfg, data=request.data, partial=True)
        if not form.is_valid():
            return Response({"detail": "Invalid settings", "errors": form.errors}, status=400)
        form.save()
        from apps.core.models import AuditLog

        AuditLog.record(AuditLog.Kind.CONFIG, site, actor=request.user, action="internal_linking_settings",
                        fields=sorted(request.data))  # fmt: skip
    return Response(settings_json(cfg, request.user))
