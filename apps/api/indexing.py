"""The Indexing page: each live site's pages against the ones Google has (apps.indexing), a check on demand and
the schedule of the runs.

Every site is reached through the sites the user may see; a check costs a DataForSEO call, so it is throttled.
The schedule and a run of every due site are the admins'.
"""

from django.core.exceptions import ValidationError
from django.db.models import Count, OuterRef, Subquery
from django.shortcuts import get_object_or_404
from rest_framework.decorators import api_view, permission_classes, throttle_classes
from rest_framework.response import Response

from apps.core.models import AuditLog
from apps.indexing.checks import check, run_now
from apps.indexing.models import IndexCheck, IndexingSettings
from apps.projects.access import is_admin, sites_for
from apps.seo.models import DataForSeoAccount
from apps.sites.models import Site

from .permissions import Heavy, IsAdmin

PAGE_SIZE = 50
HISTORY = 26  # half a year of weekly checks


def check_json(row: IndexCheck | None) -> dict | None:
    if row is None:
        return None
    return {
        "id": row.pk,
        "checked_at": row.checked_at,
        "state": row.state,
        "google_estimate": row.google_estimate,
        "pages_total": row.pages_total,
        "pages_indexed": row.pages_indexed,
        "found": row.found,
        "depth": row.depth,
        "truncated": row.truncated,
        "not_on_site": len(row.not_on_site),
        "cost_usd": str(row.cost_usd),
        "error": row.error,
    }


@api_view(["GET"])
def indexing_sites(request):
    """Live sites with their latest check, filtered, counted and paged in the database: ?q= (domain), ?state=
    (a check state or "unchecked"), ?project=, ?page=."""
    latest = IndexCheck.objects.filter(site=OuterRef("pk")).order_by("-checked_at")
    sites = (
        sites_for(request.user)
        .filter(status=Site.Status.LIVE)
        .annotate(latest_id=Subquery(latest.values("pk")[:1]), latest_state=Subquery(latest.values("state")[:1]))
    )
    if (project := request.query_params.get("project", "")).isdigit():
        sites = sites.filter(domain__project_id=int(project))
    if q := request.query_params.get("q", "").strip().lower():
        sites = sites.filter(domain__name__icontains=q)
    by_state = dict(sites.order_by().values_list("latest_state").annotate(n=Count("pk")))
    counts = {"total": sum(by_state.values()), "unchecked": by_state.get(None, 0)}
    counts |= {state: by_state.get(state, 0) for state in IndexCheck.State.values}
    state = request.query_params.get("state", "")
    if state == "unchecked":
        sites = sites.filter(latest_state=None)
    elif state in IndexCheck.State.values:
        sites = sites.filter(latest_state=state)
    try:
        page = max(1, int(request.query_params.get("page", "1")))
    except ValueError:
        page = 1
    total = sites.count()
    rows = list(sites.select_related("domain").order_by("domain__name")[(page - 1) * PAGE_SIZE : page * PAGE_SIZE])
    checks = IndexCheck.objects.in_bulk([s.latest_id for s in rows if s.latest_id])
    account = DataForSeoAccount.current()
    return Response(
        {
            "configured": account.has_key and account.is_active,
            "schedule": schedule_json(IndexingSettings.current()),
            "can_edit_schedule": is_admin(request.user),
            "counts": counts,
            "count": total,
            "results": [
                {
                    "site": s.pk,
                    "domain": s.domain.name,
                    "kind": s.kind,
                    "went_live_at": s.went_live_at,
                    "check": check_json(checks.get(s.latest_id)),
                }
                for s in rows
            ],  # fmt: skip
        }
    )


def _site(request, pk) -> Site:
    return get_object_or_404(sites_for(request.user).select_related("domain"), pk=pk)


@api_view(["GET"])
def indexing_site(request, pk):
    """A site's checks (newest first), its pages with Google's view of each, and what Google has that it has not."""
    site = _site(request, pk)
    history = list(site.index_checks.all()[:HISTORY])
    pages = [
        {"path": p.path, "on_site": p.on_site, "indexed": p.indexed,
         "first_indexed_at": p.first_indexed_at, "last_indexed_at": p.last_indexed_at}
        for p in site.indexed_pages.filter(on_site=True).order_by("indexed", "path")
    ]  # fmt: skip
    latest_ok = next((c for c in history if c.state != IndexCheck.State.FAILED), None)
    return Response(
        {
            "site": site.pk,
            "domain": site.domain.name,
            "history": [check_json(c) for c in history],
            "pages": pages,
            "not_on_site": latest_ok.not_on_site if latest_ok else [],
        }
    )


@api_view(["POST"])
@throttle_classes([Heavy])
def indexing_check(request, pk):
    """Check the site now (one DataForSEO call)."""
    site = _site(request, pk)
    row = check(site)
    return Response(check_json(row), status=200 if row.state != IndexCheck.State.FAILED else 502)


SCHEDULE_FIELDS = ("enabled", "weekdays", "hour", "interval_days", "max_per_run")


def schedule_json(config: IndexingSettings) -> dict:
    return {**{f: getattr(config, f) for f in SCHEDULE_FIELDS}, "last_run_at": config.last_run_at,
            "last_run": config.last_run}  # fmt: skip


@api_view(["PUT"])
@permission_classes([IsAdmin])
def indexing_schedule(request):
    """When runs happen: weekdays (0 = Monday), the local hour, how often a site is checked, sites per run."""
    config = IndexingSettings.current()
    data = {k: v for k, v in (request.data or {}).items() if k in SCHEDULE_FIELDS}
    for k, v in data.items():
        setattr(config, k, sorted(set(v)) if k == "weekdays" and isinstance(v, list) else v)
    try:
        config.full_clean()
    except ValidationError as exc:
        return Response({"detail": "; ".join(f"{k}: {' '.join(v)}" for k, v in exc.message_dict.items()),
                         "errors": exc.message_dict}, status=400)  # fmt: skip
    config.save()
    AuditLog.record(AuditLog.Kind.CONFIG, config, actor=request.user, action="indexing_schedule", fields=sorted(data))
    return Response(schedule_json(config))


@api_view(["POST"])
@permission_classes([IsAdmin])
@throttle_classes([Heavy])
def indexing_run(request):
    """A run now, outside the schedule: every due site (within the run's share and the budget), queued."""
    out = run_now()
    AuditLog.record(AuditLog.Kind.CONFIG, IndexingSettings.current(), actor=request.user, action="indexing_run", **out)
    return Response(out)
