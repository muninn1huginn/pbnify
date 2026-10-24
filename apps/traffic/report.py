"""What the Traffic pages show, read from TrafficDay: the sites' table, the head of the page, a site's own page,
and the signals (a site Googlebot stopped visiting, traffic gone to zero, a burst of 404s).

Everything is sums over (site, day) rows in SQL, so filtering, sorting and paging happen in the database whatever
the number of sites (the Monitoring page's approach, apps.api.monitoring).
"""

from collections import Counter
from datetime import date, timedelta

from django.db.models import Count, F, FilteredRelation, IntegerField, Max, Q, Sum
from django.db.models.fields.json import KT
from django.db.models.functions import Cast, Coalesce
from django.utils import timezone

from apps.domains.models import Domain
from apps.projects.access import is_admin, sites_for
from apps.sites.models import Site

from .models import TrafficDay, TrafficServerState

PERIODS = (7, 30, 90)
# The signals (docs/TRAFFIC.md, section 9), over whole days (today is still being counted)
GOOGLEBOT_WINDOW, GOOGLEBOT_GONE_DAYS, LIVE_DAYS = 14, 3, 14
ZERO_DAYS, ZERO_BEFORE_DAYS, ZERO_MIN_AVG = 2, 14, 10
NOT_FOUND_FACTOR, NOT_FOUND_MIN = 5, 100
STALE_HOURS = 6
SERIES = ("pageviews", "visitors", "googlebot", "bot_requests", "not_found")  # per day, on every chart


def window(days) -> tuple[int, date, list[date]]:
    days = int(days) if str(days).isdigit() and int(days) in PERIODS else 7
    start = timezone.localdate() - timedelta(days=days - 1)
    return days, start, [start + timedelta(days=i) for i in range(days)]


def scope(user, *, project=None, tags: str = "", q: str = ""):
    """The deployed sites this user sees, with the page's filters (project, tags as in the Sites list, q)."""
    sites = sites_for(user).exclude(current_release="").filter(server__isnull=False)
    if not is_admin(user):
        # an operator's scope is estimated far too wide by the planner (see apps.api.monitoring.filtered)
        sites = Site.objects.filter(pk__in=list(sites.values_list("pk", flat=True)))
    if str(project or "").isdigit():
        sites = sites.filter(domain__project_id=int(project))
    if tags == "none":
        sites = sites.filter(domain__tags=None)
    elif tags:
        ids = [int(t) for t in tags.split(",") if t.isdigit()]
        sites = sites.filter(domain__in=Domain.tags.through.objects.filter(tag_id__in=ids).values("domain_id"))
    if q:
        sites = sites.filter(domain__name__icontains=q)
    return sites


def site_rows(sites, start: date):
    return (
        sites.select_related("domain", "server").only("status", "domain__name", "server__name")
        .annotate(w=FilteredRelation("traffic_days", condition=Q(traffic_days__day__gte=start)))
        .annotate(pageviews=Coalesce(Sum("w__pageviews"), 0), visitors=Coalesce(Sum("w__visitors"), 0),
                  googlebot=Coalesce(Sum("w__googlebot"), 0), bot_requests=Coalesce(Sum("w__bot_requests"), 0),
                  not_found=Coalesce(Sum("w__not_found"), 0), requests=Coalesce(Sum("w__requests"), 0),
                  googlebot_last=Max("w__googlebot_last"), gaps=Count("w", filter=Q(w__gap=True)))
    )  # fmt: skip


# ?sort=<key>&dir=asc|desc; each key's natural direction is the one that puts what needs a look first
SORTS = {"pageviews": ("pageviews", "desc"), "visitors": ("visitors", "desc"), "googlebot": ("googlebot", "desc"),
         "googlebot_last": ("googlebot_last", "asc"), "bots": ("bot_requests", "desc"),
         "not_found": ("not_found", "desc"), "name": ("domain__name", "asc")}  # fmt: skip


def ordering(sort: str, direction: str = "") -> list:
    field, natural = SORTS.get(sort, SORTS["pageviews"])
    desc = (direction or natural) == "desc"
    first = F(field).desc(nulls_last=True) if desc else F(field).asc(nulls_first=True)
    return [first, F("domain__name").asc()]


def daily(site_ids: list[int], dates: list[date]) -> dict[int, list[int]]:
    """Page views per day of the given sites (the table's sparklines): one query for a page of rows."""
    by = {(sid, d): n for sid, d, n in TrafficDay.objects.filter(site_id__in=site_ids, day__gte=dates[0])
          .values_list("site_id", "day", "pageviews")}  # fmt: skip
    return {sid: [by.get((sid, d), 0) for d in dates] for sid in site_ids}


def week(site_ids: list[int]) -> dict[int, dict]:
    """The last 7 days of the given sites (a page of the Sites list): visitors a day and Googlebot, one query."""
    start = timezone.localdate() - timedelta(days=6)
    sums = (TrafficDay.objects.filter(site_id__in=site_ids, day__gte=start).values("site_id")
            .annotate(visitors=Sum("visitors"), googlebot=Sum("googlebot"), pageviews=Sum("pageviews")))  # fmt: skip
    return {r["site_id"]: {"visitors_per_day": round(r["visitors"] / 7, 1), "googlebot": r["googlebot"],
                           "pageviews": r["pageviews"]} for r in sums}  # fmt: skip


def row(s, days: int, trend: list[int] | None = None) -> dict:
    return {
        "id": s.pk, "domain": s.domain.name, "status": s.status, "server": s.server.name,
        "pageviews": s.pageviews, "visitors_per_day": round(s.visitors / days, 1), "googlebot": s.googlebot,
        "bot_requests": s.bot_requests, "not_found": s.not_found, "requests": s.requests,
        "googlebot_last": s.googlebot_last, "incomplete": bool(s.gaps), "trend": trend,
    }  # fmt: skip


def _totals(days_qs) -> dict:
    t = days_qs.aggregate(pageviews=Coalesce(Sum("pageviews"), 0), visitors=Coalesce(Sum("visitors"), 0),
                          googlebot=Coalesce(Sum("googlebot"), 0), bot_requests=Coalesce(Sum("bot_requests"), 0),
                          not_found=Coalesce(Sum("not_found"), 0), requests=Coalesce(Sum("requests"), 0))  # fmt: skip
    t["bingbot"] = days_qs.aggregate(n=Coalesce(Sum(Cast(KT("bots__bingbot"), IntegerField())), 0))["n"]
    return t


def signals(sites, today: date | None = None) -> dict[str, list[dict]]:
    """Sites that need a look, from whole days (not today): one aggregate over the last few weeks of rows."""
    today = today or timezone.localdate()
    last = today - timedelta(days=1)  # the last whole day
    span = max(GOOGLEBOT_WINDOW + GOOGLEBOT_GONE_DAYS, ZERO_BEFORE_DAYS + ZERO_DAYS)
    gb_recent = last - timedelta(days=GOOGLEBOT_GONE_DAYS - 1)
    zero_recent = last - timedelta(days=ZERO_DAYS - 1)
    zero_before = zero_recent - timedelta(days=ZERO_BEFORE_DAYS)
    nf_before = last - timedelta(days=ZERO_BEFORE_DAYS)
    rows = (TrafficDay.objects.filter(site__in=sites, day__gt=last - timedelta(days=span), day__lte=last)
            .values("site_id", "site__domain__name", "site__went_live_at")
            .annotate(gb_recent=Sum("googlebot", filter=Q(day__gte=gb_recent)),
                      gb_before=Sum("googlebot", filter=Q(day__lt=gb_recent)),
                      pv_recent=Sum("pageviews", filter=Q(day__gte=zero_recent)),
                      pv_before=Sum("pageviews", filter=Q(day__lt=zero_recent, day__gte=zero_before)),
                      nf_last=Sum("not_found", filter=Q(day=last)),
                      nf_before=Sum("not_found", filter=Q(day__lt=last, day__gte=nf_before)),
                      gb_last=Max("googlebot_last")))  # fmt: skip
    live_since = timezone.now() - timedelta(days=LIVE_DAYS)
    out = {"googlebot_gone": [], "traffic_zero": [], "not_found_spike": []}
    for r in rows:
        site = {"id": r["site_id"], "domain": r["site__domain__name"]}
        old_enough = r["site__went_live_at"] is not None and r["site__went_live_at"] <= live_since
        if old_enough and (r["gb_before"] or 0) > 0 and not r["gb_recent"]:
            out["googlebot_gone"].append({**site, "last_seen": r["gb_last"]})
        if (r["pv_before"] or 0) >= ZERO_MIN_AVG * ZERO_BEFORE_DAYS and not r["pv_recent"]:
            out["traffic_zero"].append({**site, "before_per_day": round(r["pv_before"] / ZERO_BEFORE_DAYS)})
        usual = (r["nf_before"] or 0) / ZERO_BEFORE_DAYS
        if (r["nf_last"] or 0) >= NOT_FOUND_MIN and r["nf_last"] > NOT_FOUND_FACTOR * max(usual, 1):
            out["not_found_spike"].append({**site, "not_found": r["nf_last"], "usual": round(usual)})
    for items in out.values():
        items.sort(key=lambda s: s["domain"])
    return out


def stale_servers(sites) -> list[dict]:
    """Servers with sites in scope whose collection has not answered for STALE_HOURS (or never did)."""
    since = timezone.now() - timedelta(hours=STALE_HOURS)
    states = TrafficServerState.objects.filter(server__in=sites.values("server_id")).filter(
        Q(collected_at__lt=since) | Q(collected_at__isnull=True)).select_related("server")  # fmt: skip
    return [{"id": s.server_id, "name": s.server.name, "collected_at": s.collected_at, "error": s.error}
            for s in states]  # fmt: skip


def summary(user, *, days=7, project=None, tags: str = "") -> dict:
    days, start, dates = window(days)
    sites = scope(user, project=project, tags=tags)
    rows = TrafficDay.objects.filter(site__in=sites)
    now = _totals(rows.filter(day__gte=start))
    before = _totals(rows.filter(day__gte=start - timedelta(days=days), day__lt=start))
    by_day = {d["day"]: d for d in rows.filter(day__gte=start).values("day").annotate(
        pageviews=Sum("pageviews"), visitors=Sum("visitors"), googlebot=Sum("googlebot"),
        bot_requests=Sum("bot_requests"), not_found=Sum("not_found"))}  # fmt: skip
    series = [{"date": d, **{k: (by_day.get(d) or {}).get(k) or 0 for k in SERIES}} for d in dates]
    return {
        "days": days, "now": now, "before": before, "series": series, "sites": sites.count(),
        "signals": signals(sites), "stale_servers": stale_servers(sites) if is_admin(user) else [],
        "collected_at": TrafficServerState.objects.filter(server__in=sites.values("server_id"))
        .aggregate(at=Max("collected_at"))["at"],
    }  # fmt: skip


def _merge_tops(values, top: int = 20) -> dict:
    total = Counter()
    for v in values:
        total.update(v or {})
    return dict(total.most_common(top))


def site_report(site: Site, days=30) -> dict:
    days, start, dates = window(days)
    rows = list(TrafficDay.objects.filter(site=site, day__gte=start).order_by("day"))
    by = {r.day: r for r in rows}
    bots = Counter()
    for r in rows:
        bots.update(r.bots or {})
    cursor = getattr(site, "traffic_cursor", None)
    return {
        "days": days,
        "series": [{"date": d, **{k: getattr(by[d], k) if d in by else 0 for k in SERIES}} for d in dates],
        "totals": {"pageviews": sum(r.pageviews for r in rows), "requests": sum(r.requests for r in rows),
                   "bytes": sum(r.bytes for r in rows), "bot_requests": sum(r.bot_requests for r in rows),
                   "not_found": sum(r.not_found for r in rows),
                   "visitors_per_day": round(sum(r.visitors for r in rows) / days, 1)},
        "pages": _merge_tops(r.pages for r in rows), "referrers": _merge_tops(r.referrers for r in rows),
        "not_found_paths": _merge_tops(r.not_found_paths for r in rows), "bots": dict(bots.most_common()),
        "googlebot_last": max((r.googlebot_last for r in rows if r.googlebot_last), default=None),
        "incomplete_days": [r.day for r in rows if r.gap],
        "collected_at": cursor.collected_at if cursor else None, "error": cursor.error if cursor else "",
    }  # fmt: skip
