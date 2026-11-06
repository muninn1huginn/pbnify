"""The Traffic pages (apps.traffic.report): the head, the sites' table and its CSV, one site's traffic."""

from django.conf import settings
from django.core.cache import cache
from rest_framework.decorators import api_view, throttle_classes
from rest_framework.response import Response

from apps.projects.access import is_admin, sites_for
from apps.traffic import report

from .export import csv_response
from .paging import Listed, SitePages
from .permissions import Heavy


def _filtered(request):
    p = request.query_params
    days, start, dates = report.window(p.get("days", "7"))
    sites = report.scope(request.user, project=p.get("project", ""), tags=p.get("tags", ""), q=p.get("q", ""))
    rows = report.site_rows(sites, start).order_by(*report.ordering(p.get("sort", ""), p.get("dir", "")))
    return days, dates, Listed(rows, sites)


@api_view(["GET"])
def traffic(request):
    """KPIs against the previous period, the days, the signals; ?days=7|30|90, project, tags. Kept a few minutes:
    the numbers move once an hour."""
    p = request.query_params
    key = (f"traffic:summary:{'admin' if is_admin(request.user) else request.user.pk}:"
           f"{p.get('days', '7')}:{p.get('project', '')}:{p.get('tags', '')}")  # fmt: skip
    data = cache.get(key) if settings.TRAFFIC_CACHE_SECONDS else None
    if data is None:
        data = report.summary(request.user, days=p.get("days", "7"), project=p.get("project", ""),
                              tags=p.get("tags", ""))  # fmt: skip
        if settings.TRAFFIC_CACHE_SECONDS:
            cache.set(key, data, settings.TRAFFIC_CACHE_SECONDS)
    return Response(data)


@api_view(["GET"])
def traffic_sites(request):
    """One page of the sites (?sort=pageviews|visitors|googlebot|googlebot_last|bots|not_found|name, dir, q, tags,
    project, days), each with its daily page views for a sparkline, read for this page only."""
    days, dates, rows = _filtered(request)
    pager = SitePages()
    page = pager.paginate_queryset(rows, request)
    trends = report.daily([s.pk for s in page], dates)
    return pager.get_paginated_response([report.row(s, days, trends[s.pk]) for s in page])


@api_view(["GET"])
@throttle_classes([Heavy])
def traffic_sites_export(request):
    days, _, rows = _filtered(request)
    columns = [
        ("Site", lambda r: r["domain"]), ("Server", lambda r: r["server"]),
        (f"Page views ({days} d)", lambda r: r["pageviews"]), ("Visitors a day", lambda r: r["visitors_per_day"]),
        ("Googlebot requests", lambda r: r["googlebot"]), ("Googlebot last seen", lambda r: r["googlebot_last"]),
        ("Bot requests", lambda r: r["bot_requests"]), ("404s", lambda r: r["not_found"]),
        ("All requests", lambda r: r["requests"]), ("Incomplete", lambda r: r["incomplete"]),
    ]  # fmt: skip
    return csv_response("traffic", columns, (report.row(s, days) for s in rows.rows.iterator(chunk_size=500)))


@api_view(["POST"])
def googlebot_gone_dismiss(request):
    """{"sites": [ids]}: the Dashboard's "Googlebot stopped visiting" for these sites seen and dealt with, off it
    until Googlebot is back and goes again (apps.notifications.events.dismiss_incidents). Sites the user cannot
    see are passed over."""
    from apps.notifications.events import dismiss_incidents

    from .dashboard import forget_cached

    ids = request.data.get("sites")
    if not isinstance(ids, list) or not ids or not all(isinstance(i, int) for i in ids):
        return Response({"detail": "sites: a list of site ids"}, status=400)
    visible = list(sites_for(request.user).filter(pk__in=ids).values_list("pk", flat=True))
    dismissed = dismiss_incidents("traffic.googlebot_gone", visible)
    if dismissed:
        forget_cached()
    return Response({"dismissed": dismissed})


@api_view(["GET"])
def site_traffic(request, pk: int):
    site = sites_for(request.user).select_related("traffic").filter(pk=pk).first()
    if site is None:
        return Response({"detail": "Not found."}, status=404)
    return Response(report.site_report(site, request.query_params.get("days", "30")))
