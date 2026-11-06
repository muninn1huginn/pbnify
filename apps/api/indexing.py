"""The Indexing page: each live site's pages against the ones Google has (apps.indexing), a check on demand and
the schedule of the runs.

Every site is reached through the sites the user may see; a check costs a DataForSEO call, so it is throttled.
The schedule and a run of every due site are the admins'.
"""

from django.conf import settings
from django.db.models import Count, OuterRef, Subquery
from django.utils import timezone
from rest_framework import serializers
from rest_framework.decorators import api_view, permission_classes, throttle_classes
from rest_framework.response import Response

from apps.core.models import AuditLog
from apps.indexing.checks import check, next_slot, queue_checks, run_now
from apps.indexing.models import IndexCheck, IndexingSettings
from apps.projects.access import is_admin, sites_for
from apps.seo.models import DataForSeoAccount
from apps.sites.models import Site

from .common import visible_site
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
        "other_hosts": len(row.other_hosts),
        "cost_usd": str(row.cost_usd),
        "error": row.error,
    }


def _listed(user, params):
    """The live sites the user may see, each with its latest check, as the list filters them (?q, ?project), and
    their counts by state; then ?state (a check state or "unchecked")."""
    latest = IndexCheck.objects.filter(site=OuterRef("pk")).order_by("-checked_at")
    sites = (
        sites_for(user)
        .filter(status=Site.Status.LIVE)
        .annotate(latest_id=Subquery(latest.values("pk")[:1]), latest_state=Subquery(latest.values("state")[:1]))
    )
    if (project := str(params.get("project", "") or "")).isdigit():
        sites = sites.filter(domain__project_id=int(project))
    if q := str(params.get("q", "") or "").strip().lower():
        sites = sites.filter(domain__name__icontains=q)
    by_state = dict(sites.order_by().values_list("latest_state").annotate(n=Count("pk")))
    counts = {"total": sum(by_state.values()), "unchecked": by_state.get(None, 0)}
    counts |= {state: by_state.get(state, 0) for state in IndexCheck.State.values}
    state = params.get("state", "")
    if state == "unchecked":
        sites = sites.filter(latest_state=None)
    elif state in IndexCheck.State.values:
        sites = sites.filter(latest_state=state)
    return sites, counts


@api_view(["GET"])
def indexing_sites(request):
    """Live sites with their latest check, filtered, counted and paged in the database: ?q= (domain), ?state=
    (a check state or "unchecked"), ?project=, ?page=."""
    sites, counts = _listed(request.user, request.query_params)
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


@api_view(["GET"])
def indexing_site(request, pk):
    """A site's checks (newest first), its pages with Google's view of each, and what Google has that it has not."""
    site = visible_site(request, pk)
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
            "other_hosts": latest_ok.other_hosts if latest_ok else [],
        }
    )


@api_view(["POST"])
@throttle_classes([Heavy])
def indexing_check(request, pk):
    """Check the site now (one DataForSEO call)."""
    site = visible_site(request, pk)
    row = check(site)
    return Response(check_json(row), status=200 if row.state != IndexCheck.State.FAILED else 502)


CHECK_MAX = 1000  # sites one bulk check queues at most


@api_view(["POST"])
@throttle_classes([Heavy])
def indexing_check_many(request):
    """{"ids": [...]} or {"matching": {q, state, project}} (every site the list shows with these filters), and
    "dry_run": the sites checked now whatever their last check, as many as the DataForSEO budget allows; those the
    user may not see are not counted. {"queued": [ids], "skipped": [{"id", "reason"}], "estimate_usd"}."""
    if isinstance(request.data.get("matching"), dict):
        sites, _ = _listed(request.user, request.data["matching"])
    else:
        ids = [i for i in request.data.get("ids") or [] if isinstance(i, int)]
        sites, _ = _listed(request.user, {})
        sites = sites.filter(pk__in=ids)
    chosen = list(sites.select_related("domain").order_by("domain__name")[: CHECK_MAX + 1])
    if len(chosen) > CHECK_MAX:
        return Response({"detail": f"At most {CHECK_MAX} sites at once: narrow the list"}, status=400)
    dry = bool(request.data.get("dry_run"))
    out = queue_checks(chosen, dry_run=dry)
    if not dry and out["queued"]:
        AuditLog.record(AuditLog.Kind.CONFIG, IndexingSettings.current(), actor=request.user,
                        action="indexing_check_many", sites=len(out["queued"]),
                        estimate_usd=out["estimate_usd"])  # fmt: skip
    return Response(out)


SCHEDULE_FIELDS = ("enabled", "weekdays", "hour", "interval_days", "max_per_run")
WHEN_FIELDS = {"enabled", "weekdays", "hour"}


class ScheduleSerializer(serializers.ModelSerializer):
    weekdays = serializers.ListField(child=serializers.IntegerField(min_value=0, max_value=6), max_length=7)
    hour = serializers.IntegerField(min_value=0, max_value=23)
    interval_days = serializers.IntegerField(min_value=1, max_value=365)
    max_per_run = serializers.IntegerField(min_value=0, max_value=10000)

    class Meta:
        model = IndexingSettings
        fields = SCHEDULE_FIELDS

    def validate_weekdays(self, value):
        return sorted(set(value))

    def validate(self, attrs):
        if attrs.get("enabled", self.instance.enabled) and not attrs.get("weekdays", self.instance.weekdays):
            raise serializers.ValidationError({"weekdays": "Pick a day at least, or switch the schedule off"})
        return attrs


def schedule_json(config: IndexingSettings) -> dict:
    return {
        **{f: getattr(config, f) for f in SCHEDULE_FIELDS},
        "time_zone": settings.TIME_ZONE,
        "next_run_at": next_slot(config),
        "last_run_at": config.last_run_at,
        "last_run": config.last_run,
    }


@api_view(["PUT"])
@permission_classes([IsAdmin])
def indexing_schedule(request):
    """When runs happen: weekdays (0 = Monday), the local hour, how often a site is checked, sites per run. A
    change of when runs happen applies from the next slot: one already begun is not caught up."""
    config = IndexingSettings.current()
    form = ScheduleSerializer(config, data=request.data or {}, partial=True)
    if not form.is_valid():
        return Response({"detail": "; ".join(f"{k}: {' '.join(map(str, v))}" for k, v in form.errors.items()),
                         "errors": form.errors}, status=400)  # fmt: skip
    changed = sorted(k for k, v in form.validated_data.items() if getattr(config, k) != v)
    if WHEN_FIELDS & set(changed):
        config.last_slot = timezone.now()
    form.save()
    if changed:
        AuditLog.record(AuditLog.Kind.CONFIG, config, actor=request.user, action="indexing_schedule", fields=changed)
    return Response(schedule_json(config))


@api_view(["POST"])
@permission_classes([IsAdmin])
@throttle_classes([Heavy])
def indexing_run(request):
    """A run now, outside the schedule: every due site (within the run's share and the budget), queued."""
    out = run_now()
    AuditLog.record(AuditLog.Kind.CONFIG, IndexingSettings.current(), actor=request.user, action="indexing_run", **out)
    return Response(out)
