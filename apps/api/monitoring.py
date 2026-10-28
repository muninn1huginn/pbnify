"""The Monitoring page: what is down now, uptime and response time per site, and what expires soon.

Alerts are platform-wide (one per incident: a site, a whole server, a batch of expiring domains). An operator
sees those that touch their own sites and domains, with only their own names in the affected list.
"""

from datetime import date, timedelta

from django.db.models import Case, Count, ExpressionWrapper, F, FilteredRelation, FloatField, Q, Sum, Value, When
from django.db.models.functions import Coalesce, NullIf
from django.utils import timezone
from rest_framework import status
from rest_framework.decorators import api_view, permission_classes, throttle_classes
from rest_framework.response import Response

from apps.domains.models import Domain
from apps.monitoring.models import Alert, DailySiteStat
from apps.monitoring.stats import totals
from apps.notifications import catalog
from apps.notifications.events import resolve
from apps.projects.access import domains_for, is_admin, sites_for
from apps.sites.models import Site

from .export import csv_response
from .paging import Listed, SitePages
from .permissions import Heavy, IsAdmin

PERIODS = (7, 30, 90)
EXPIRY_DAYS = 90  # how far ahead the expiry list looks


def _pct(ok: int, n: int) -> float | None:
    return round(100 * ok / n, 2) if n else None


def _alerts(user, site_ids: set[int], names: set[str], since):
    rows = Alert.objects.filter(Q(resolved_at__isnull=True) | Q(resolved_at__gte=since))
    admin = is_admin(user)
    out = []
    for a in rows[:500]:
        affected = list(a.affected or [])
        if not admin:
            part = a.key.split(":")
            own_site = part[0] == "site" and len(part) > 1 and part[1].isdigit() and int(part[1]) in site_ids
            affected = [n for n in affected if n in names]
            if not own_site and not affected:
                continue
        out.append({"id": a.pk, "key": a.key, "severity": a.severity, "message": a.message, "affected": affected,
                    "opened_at": a.opened_at, "resolved_at": a.resolved_at})  # fmt: skip
    return out


def _window(days: int) -> tuple[int, date, list[date]]:
    """Whole local days, read from the daily sums: a page reads days × sites rows, never the raw checks."""
    days = days if days in PERIODS else 7
    start = timezone.localdate() - timedelta(days=days - 1)
    return days, start, [start + timedelta(days=i) for i in range(days)]


def _scope(user, project: int | None):
    """The sites the page watches (placed on a server, not archived) and the domains, as this user sees them."""
    sites = sites_for(user).exclude(status="archived").filter(server__isnull=False)
    domains = domains_for(user)
    if project is not None:
        sites = sites.filter(domain__project_id=project)
        domains = domains.filter(project_id=project)
    return sites, domains


# The state filter, on the last check stored on the site (last_health.ok).
STATES = {"down": Q(last_health__ok=False), "up": Q(last_health__ok=True), "unchecked": Q(last_health__ok__isnull=True)}


def site_rows(sites, start: date):
    """Sites with their uptime and response time over the window computed in SQL, so filtering, sorting and paging
    happen in the database whatever the number of sites."""
    # The window is part of the join (not a filter on the sums), so only its days are read, through (site, day).
    return (
        sites.select_related("domain", "server")
        .only("status", "last_health", "domain__name", "server__name")
        .annotate(w=FilteredRelation("daily_stats", condition=Q(daily_stats__day__gte=start)))
        .annotate(n=Coalesce(Sum("w__checks"), 0), ok_n=Coalesce(Sum("w__ok"), 0), ms_sum=Sum("w__response_ms_sum"),
                  ms_count=Sum("w__response_ms_count"))
        .annotate(
            uptime=Case(When(n=0, then=Value(None)), default=100.0 * F("ok_n") / F("n"), output_field=FloatField()),
            avg_ms=ExpressionWrapper(1.0 * F("ms_sum") / NullIf(F("ms_count"), 0), output_field=FloatField()),
            is_down=Case(When(last_health__ok=False, then=Value(0)), default=Value(1)),
        )
    )  # fmt: skip


ORDERS = {
    "problems": [F("is_down").asc(), F("uptime").asc(nulls_last=True), F("domain__name").asc()],
    "uptime": [F("uptime").asc(nulls_last=True), F("domain__name").asc()],
    "slow": [F("avg_ms").desc(nulls_last=True), F("domain__name").asc()],
    "name": [F("domain__name").asc()],
}


def filtered(user, params) -> tuple[int, date, list[date], Listed]:
    """Monitoring's site list with the page's filters (state, q, sort), for the list and its CSV alike."""
    days, start, dates = _window(int(params.get("days", "7")) if str(params.get("days", "")).isdigit() else 7)
    project = params.get("project", "")
    sites, _ = _scope(user, int(project) if project.isdigit() else None)
    if not is_admin(user):
        # An operator's scope (project membership OR authorship) is estimated far too wide by the planner, which
        # then sums every site's days; their own ids (hundreds) make it read just theirs, through (site, day).
        sites = Site.objects.filter(pk__in=list(sites.values_list("pk", flat=True)))
    if params.get("state") in STATES:
        sites = sites.filter(STATES[params["state"]])
    if params.get("q"):
        sites = sites.filter(Q(domain__name__icontains=params["q"]) | Q(server__name__icontains=params["q"]))
    rows = site_rows(sites, start).order_by(*ORDERS.get(params.get("sort", ""), ORDERS["problems"]))
    return days, start, dates, Listed(rows, sites)


def _row(s, daily: dict | None = None, dates: list[date] | None = None) -> dict:
    health = s.last_health or {}
    out = {
        "id": s.pk, "domain": s.domain.name, "status": s.status, "server": s.server.name,
        "up": health.get("ok"), "status_code": health.get("status_code"), "response_ms": health.get("response_ms"),
        "ssl_days_left": health.get("ssl_days_left"), "problems": health.get("problems", []),
        "checked_at": health.get("checked_at"), "uptime_pct": _pct(s.ok_n, s.n), "checks": s.n,
        "avg_response_ms": round(s.avg_ms) if s.avg_ms is not None else None,
    }  # fmt: skip
    if dates is not None:
        out["daily"] = [(daily or {}).get(d) for d in dates]
    return out


EXPIRING_SHOWN = 60  # on the page; at 20 000 sites some 5 000 domains expire within 90 days


def _expiring_domains(domains):
    soon = timezone.localdate() + timedelta(days=EXPIRY_DAYS)
    return domains.filter(status__in=Domain.REGISTERED, expires_at__isnull=False, expires_at__lte=soon)


def _expiring_certificates(sites):
    # a certificate that could not be read is null, which jsonb orders below every number: not "expiring"
    return sites.filter(last_health__ssl_days_left__lte=30).exclude(last_health__ssl_days_left=None)


def _expiring(sites, domains, limit: int | None = None) -> list[dict]:
    """Domains expiring within EXPIRY_DAYS and certificates within 30 days, soonest first (the first `limit`)."""
    today = timezone.localdate()
    found = [
        {"kind": "domain", "name": d.name, "date": d.expires_at, "days_left": (d.expires_at - today).days,
         "auto_renew": d.auto_renew, "site_id": getattr(getattr(d, "site", None), "id", None)}
        for d in _expiring_domains(domains).select_related("site").order_by("expires_at")[:limit]
    ] + [
        {"kind": "ssl", "name": name, "date": None, "days_left": health["ssl_days_left"], "auto_renew": True,
         "site_id": pk}
        for pk, name, health in _expiring_certificates(sites).order_by("last_health__ssl_days_left")
        .values_list("pk", "domain__name", "last_health")[:limit]
    ]  # fmt: skip
    found.sort(key=lambda e: e["days_left"])
    return found[:limit]


def summary(user, days: int, project: int | None) -> dict:
    """The page's head: counts, uptime over the window, alerts and what expires soon (no per-site rows)."""
    days, start, dates = _window(days)
    since = timezone.now() - timedelta(days=days)
    sites, domains = _scope(user, project)
    counts = sites.aggregate(total=Count("id"), up=Count("id", filter=STATES["up"]),
                             down=Count("id", filter=STATES["down"]))  # fmt: skip
    total = totals(DailySiteStat.objects.filter(site__in=sites, day__gte=start))
    expiring = _expiring(sites, domains, EXPIRING_SHOWN)
    soon_30 = timezone.localdate() + timedelta(days=30)
    expiring_30 = (_expiring_domains(domains).filter(expires_at__lte=soon_30).count()
                   + _expiring_certificates(sites).count())  # fmt: skip
    admin = is_admin(user)
    site_ids = set() if admin else set(sites.values_list("pk", flat=True))
    names = set() if admin else set(domains.values_list("name", flat=True))
    alerts = _alerts(user, site_ids, names, since)
    return {
        "days": days,
        "dates": dates,
        "summary": {
            "sites": counts["total"],
            "up": counts["up"],
            "down": counts["down"],
            "unchecked": counts["total"] - counts["up"] - counts["down"],
            "uptime_pct": _pct(total["ok"], total["n"]),
            "avg_response_ms": round(total["ms"]) if total["ms"] is not None else None,
            "checks": total["n"],
            "open_alerts": sum(1 for a in alerts if a["resolved_at"] is None),
            "expiring_30": expiring_30,
        },
        "alerts": alerts,
        "expiring": expiring,
        # the list above is the soonest EXPIRING_SHOWN; the CSV (expiring/export/) has all of them
        "expiring_total": _expiring_domains(domains).count() + _expiring_certificates(sites).count(),
    }


@api_view(["GET"])
def monitoring(request):
    days = request.query_params.get("days", "7")
    project = request.query_params.get("project", "")
    project_id = int(project) if project.isdigit() else None
    return Response(summary(request.user, int(days) if days.isdigit() else 7, project_id))


@api_view(["GET"])
def monitoring_sites(request):
    """One page of the site list (?state=down|up|unchecked, q, sort=problems|uptime|slow|name, page), each row with
    its daily uptime strip; the strip is read for this page's sites only."""
    _, start, dates, rows = filtered(request.user, request.query_params)
    pager = SitePages()
    page = pager.paginate_queryset(rows, request)
    daily: dict[int, dict] = {}
    stats = DailySiteStat.objects.filter(site_id__in=[s.pk for s in page], day__gte=start)
    for site_id, day, n, ok in stats.values_list("site_id", "day", "checks", "ok"):
        daily.setdefault(site_id, {})[day] = _pct(ok, n)
    return pager.get_paginated_response([_row(s, daily.get(s.pk), dates) for s in page])


@api_view(["GET"])
@throttle_classes([Heavy])
def monitoring_sites_export(request):
    """The site list as CSV with the same filters: every matching site, not only the page."""
    days, _, _, rows = filtered(request.user, request.query_params)
    columns = [
        ("Site", lambda r: r["domain"]), ("Site status", lambda r: r["status"]), ("Server", lambda r: r["server"]),
        ("Up", lambda r: r["up"]), ("HTTP status", lambda r: r["status_code"]),
        ("Response ms", lambda r: r["response_ms"]), (f"Uptime % ({days} d)", lambda r: r["uptime_pct"]),
        ("Checks", lambda r: r["checks"]), ("Avg response ms", lambda r: r["avg_response_ms"]),
        ("Certificate days left", lambda r: r["ssl_days_left"]),
        ("Problems", lambda r: "; ".join(r["problems"])), ("Checked", lambda r: r["checked_at"]),
    ]  # fmt: skip
    return csv_response("monitoring", columns, (_row(s) for s in rows.rows.iterator(chunk_size=500)))


@api_view(["GET"])
@throttle_classes([Heavy])
def monitoring_expiring_export(request):
    """Everything expiring (the page lists the soonest only) as CSV, for the same project."""
    project = request.query_params.get("project", "")
    sites, domains = _scope(request.user, int(project) if project.isdigit() else None)
    columns = [
        ("What", lambda e: "certificate" if e["kind"] == "ssl" else "domain"), ("Name", lambda e: e["name"]),
        ("Expires", lambda e: e["date"]), ("Days left", lambda e: e["days_left"]),
        ("Auto-renew", lambda e: e["auto_renew"]),
    ]  # fmt: skip
    return csv_response("expiring", columns, _expiring(sites, domains))


@api_view(["POST"])
@permission_classes([IsAdmin])
def resolve_alert(request, pk: int):
    """Close an alert by hand (the next failing check opens a new one)."""
    from apps.core.models import AuditLog

    alert = Alert.objects.filter(pk=pk, resolved_at__isnull=True).first()
    if alert is None:
        return Response({"detail": "No such open alert"}, status=status.HTTP_404_NOT_FOUND)
    alert.resolved_at = timezone.now()
    alert.save(update_fields=["resolved_at"])
    if catalog.EVENT_TYPES.get(alert.event_type) and catalog.get(alert.event_type).incident:
        resolve(alert.event_type, dedup_key=alert.key, message=f"Closed by hand by {request.user.username}")
    AuditLog.record(AuditLog.Kind.CONFIG, None, actor=request.user, action="alert_resolved", key=alert.key)
    return Response({"id": alert.pk, "resolved_at": alert.resolved_at})
