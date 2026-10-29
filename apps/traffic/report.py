"""What the Traffic pages show, read from TrafficDay: the sites' table, the head of the page, a site's own page,
and the signals (a site Googlebot stopped visiting, traffic gone to zero, a burst of 404s).

Signals stand only on data that can carry them: a site whose collection is current, complete and without lost
log in the days looked at, and for Googlebot only verified visits (its address in Google's ranges).

Everything is sums over (site, day) rows in SQL, so filtering, sorting and paging happen in the database whatever
the number of sites (the Monitoring page's approach, apps.api.monitoring).
"""

import re
from collections import Counter
from dataclasses import asdict, dataclass, field
from datetime import UTC, date, datetime, time, timedelta

from django.db.models import Count, F, FilteredRelation, IntegerField, Max, Q, Sum
from django.db.models.fields.json import KT
from django.db.models.functions import Cast, Coalesce
from django.utils import timezone

from apps.domains.models import Tag
from apps.projects.access import is_admin, sites_for
from apps.sites.models import Site

from . import agent, ranges
from .models import TrafficDay, TrafficPage, TrafficServerState, TrafficSite

PERIODS = (7, 30, 90)
# The signals (docs/TRAFFIC.md, section 9), over whole days (today is still being counted)
GOOGLEBOT_WINDOW, GOOGLEBOT_GONE_DAYS, LIVE_DAYS = 14, 3, 14
ZERO_DAYS, ZERO_BEFORE_DAYS, ZERO_MIN_AVG = 2, 14, 10
NOT_FOUND_FACTOR, NOT_FOUND_MIN = 5, 100
REFUSED_MIN = 3  # verified search-engine requests turned away in a day: a gate or rule is cutting the site's indexing
# What scanners ask a static site for: server code, dotfiles, configs and secrets, admin and API ends it never had
PROBE_RE = re.compile(r"(?i)(/\.|\.(php\d?|aspx?|jsp|cgi|pl|env|ini|ya?ml|sql|bak|old|conf|config|log|sh|json|toml|"
                      r"pem|key|zip|tar|gz|rar|7z)$|^/(wp-|wordpress|admin|administrator|api|cgi-bin|phpmyadmin|pma|"
                      r"vendor|actuator|_profiler|debug|console|server-status|login|register|soap|xml|owa|ecp|"
                      r"remote|boaform|hnap1|telescope|solr|druid|geoserver|manager)(/|$))")  # fmt: skip
STALE_HOURS = 6
DEPLOY_WINDOW = 7  # days before and after a deploy compared on a site's page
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
    if tags:
        sites = Tag.narrow(sites, tags, domain="domain")
    if q:
        sites = sites.filter(domain__name__icontains=q)
    return sites


# Data Quality of a site's numbers, worst first
QUALITY = ("error", "pending", "stale", "incomplete", "catching_up", "ok")


def quality(state: TrafficSite | None, gaps: int = 0) -> str:
    """error: its log could not be read; pending: never collected; stale: not for STALE_HOURS; incomplete: part of
    the period's log was lost; catching_up: more log than one collection reads (a backlog); ok."""
    if state is None or state.collected_at is None:
        return "error" if state is not None and state.error else "pending"
    if state.error:
        return "error"
    if state.collected_at < timezone.now() - timedelta(hours=STALE_HOURS):
        return "stale"
    if gaps:
        return "incomplete"
    return "ok" if state.complete else "catching_up"


def site_rows(sites, start: date):
    return (
        sites.select_related("domain", "server", "traffic")
        .only("status", "domain__name", "server__name", "traffic__collected_at", "traffic__error",
              "traffic__complete")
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
        "quality": quality(getattr(s, "traffic", None), s.gaps),
    }  # fmt: skip


TOTALS = ("pageviews", "visitors", "googlebot", "googlebot_claimed", "bot_requests", "unknown_requests",
          "human_requests", "not_found", "requests")  # fmt: skip


def _totals(days_qs) -> dict:
    sums = {f"t_{k}": Coalesce(Sum(k), 0) for k in TOTALS}
    sums["t_bingbot"] = Coalesce(Sum(Cast(KT("verified__bingbot"), IntegerField())), 0)  # verified only
    return {k[2:]: v for k, v in days_qs.aggregate(**sums).items()}


def sure_sites(sites, today: date):
    """The sites whose numbers for the days before `today` are whole: read after the day ended, completely, without
    an error (days with lost log are told apart per day: TrafficDay.gap)."""
    day_end = timezone.make_aware(datetime.combine(today, time.min))
    return sites.filter(traffic__collected_at__gte=day_end, traffic__complete=True, traffic__error="")


@dataclass
class Signals:
    """The sites that need a look, by kind; how many sites the look had to leave out (unsure data); whether
    Googlebot could be verified at all."""

    googlebot_gone: list[dict] = field(default_factory=list)
    traffic_zero: list[dict] = field(default_factory=list)
    not_found_spike: list[dict] = field(default_factory=list)
    search_engine_refused: list[dict] = field(default_factory=list)
    unsure: int = 0
    googlebot_verified: bool = False

    KINDS = ("googlebot_gone", "traffic_zero", "not_found_spike", "search_engine_refused")

    def of(self, kind: str) -> list[dict]:
        return getattr(self, kind)


def signals(sites, today: date | None = None) -> Signals:
    """Sites that need a look, from whole days (not today): one aggregate over the last few weeks of rows.

    Only sites whose numbers can carry a signal: collected after the last whole day ended, completely, without
    an error, and no day of the span with lost log. The rest are counted in "unsure". "Googlebot stopped
    visiting" needs Google's ranges (verified visits): without them it says nothing."""
    today = today or timezone.localdate()
    last = today - timedelta(days=1)  # the last whole day
    span = max(GOOGLEBOT_WINDOW + GOOGLEBOT_GONE_DAYS, ZERO_BEFORE_DAYS + ZERO_DAYS)
    sure = sure_sites(sites, today)
    verified = ranges.known("googlebot")
    gb_recent = last - timedelta(days=GOOGLEBOT_GONE_DAYS - 1)
    zero_recent = last - timedelta(days=ZERO_DAYS - 1)
    zero_before = zero_recent - timedelta(days=ZERO_BEFORE_DAYS)
    nf_before = last - timedelta(days=ZERO_BEFORE_DAYS)
    rows = (TrafficDay.objects.filter(site__in=sure, day__gt=last - timedelta(days=span), day__lte=last)
            .values("site_id", "site__domain__name", "site__went_live_at")
            .annotate(gb_recent=Sum("googlebot", filter=Q(day__gte=gb_recent)),
                      gb_before=Sum("googlebot", filter=Q(day__lt=gb_recent)),
                      pv_recent=Sum("pageviews", filter=Q(day__gte=zero_recent)),
                      pv_before=Sum("pageviews", filter=Q(day__lt=zero_recent, day__gte=zero_before)),
                      nf_last=Sum("not_found", filter=Q(day=last)),
                      nf_before=Sum("not_found", filter=Q(day__lt=last, day__gte=nf_before)),
                      gb_last=Max("googlebot_last"), gaps=Count("id", filter=Q(gap=True))))  # fmt: skip
    live_since = timezone.now() - timedelta(days=LIVE_DAYS)
    out = Signals(googlebot_verified=verified)
    gapped = 0
    for r in rows:
        if r["gaps"]:
            gapped += 1
            continue
        site = {"id": r["site_id"], "domain": r["site__domain__name"]}
        old_enough = r["site__went_live_at"] is not None and r["site__went_live_at"] <= live_since
        if verified and old_enough and (r["gb_before"] or 0) > 0 and not r["gb_recent"]:
            out.googlebot_gone.append({**site, "last_seen": r["gb_last"]})
        if (r["pv_before"] or 0) >= ZERO_MIN_AVG * ZERO_BEFORE_DAYS and not r["pv_recent"]:
            out.traffic_zero.append({**site, "before_per_day": round(r["pv_before"] / ZERO_BEFORE_DAYS)})
        usual = (r["nf_before"] or 0) / ZERO_BEFORE_DAYS
        if (r["nf_last"] or 0) >= NOT_FOUND_MIN and r["nf_last"] > NOT_FOUND_FACTOR * max(usual, 1):
            out.not_found_spike.append({**site, "not_found": r["nf_last"], "usual": round(usual)})
    for site_id, domain, refused in (TrafficDay.objects.filter(site__in=sure, day=last).exclude(verified_refused={})
                                     .values_list("site_id", "site__domain__name", "verified_refused")):  # fmt: skip
        engines = {name: n for name, n in refused.items() if name in ranges.VERIFIED and n >= REFUSED_MIN}
        if engines:
            out.search_engine_refused.append({"id": site_id, "domain": domain, "refused": engines})
    if out.not_found_spike:
        paths = dict(TrafficDay.objects.filter(site__in=[s["id"] for s in out.not_found_spike], day=last)
                     .values_list("site_id", "not_found_paths"))  # fmt: skip
        for s in out.not_found_spike:
            s.update(not_found_cause(s["not_found"], paths.get(s["id"]) or {}))
    for items in map(out.of, Signals.KINDS):
        items.sort(key=lambda s: s["domain"])
    out.unsure = sites.count() - sure.count() + gapped
    return out


def not_found_cause(total: int, paths: dict) -> dict:
    """Who made a day's 404s: a broken link sends many to a few of the site's own addresses; a scanner sends them
    to hundreds of addresses once each, or to what a static site never has (PROBE_RE). Scanned: nothing to fix.
    paths: the day's top 404 addresses (TrafficDay.not_found_paths)."""
    pages = sorted(((n, p) for p, n in paths.items() if p != agent.OVERFLOW and not PROBE_RE.search(p)), reverse=True)
    top = pages[:3]
    if sum(n for n, _ in top) * 2 >= total:
        return {"cause": "links", "paths": [p for _, p in top]}
    probes = sorted(((n, p) for p, n in paths.items() if p != agent.OVERFLOW and PROBE_RE.search(p)), reverse=True)
    return {"cause": "scan", "paths": [p for _, p in probes[:3]]}


def stale_servers(sites) -> list[dict]:
    """Servers with sites in scope whose last collection missed sites, or that have not been read in full for
    STALE_HOURS (or never)."""
    since = timezone.now() - timedelta(hours=STALE_HOURS)
    states = TrafficServerState.objects.filter(server__in=sites.values("server_id")).filter(
        Q(collected_at__lt=since) | Q(collected_at__isnull=True) | ~Q(status=TrafficServerState.Status.OK)
    ).select_related("server")  # fmt: skip
    return [{"id": s.server_id, "name": s.server.name, "status": s.status, "collected_at": s.collected_at,
             "error": s.error, "failed_sites": s.failed_sites, "logs_bytes": s.logs_bytes} for s in states]  # fmt: skip


def quality_counts(sites) -> dict[str, int]:
    """How many sites are in each Data Quality state (gaps are per period: left to the table)."""
    stale = timezone.now() - timedelta(hours=STALE_HOURS)
    c = sites.aggregate(
        pending=Count("id", filter=Q(traffic__isnull=True) | Q(traffic__collected_at__isnull=True,
                                                                traffic__error="")),
        error=Count("id", filter=~Q(traffic__error="") & Q(traffic__isnull=False)),
        stale=Count("id", filter=Q(traffic__error="", traffic__collected_at__lt=stale)),
        catching_up=Count("id", filter=Q(traffic__error="", traffic__collected_at__gte=stale, traffic__complete=False)),
        total=Count("id"),
    )  # fmt: skip
    c["ok"] = c.pop("total") - c["pending"] - c["error"] - c["stale"] - c["catching_up"]
    return c


def summary(user, *, days=7, project=None, tags: str = "") -> dict:
    days, start, dates = window(days)
    sites = scope(user, project=project, tags=tags)
    rows = TrafficDay.objects.filter(site__in=sites)
    now = _totals(rows.filter(day__gte=start))
    before = _totals(rows.filter(day__gte=start - timedelta(days=days), day__lt=start))
    series = by_day(sites, dates)
    return {
        "days": days, "now": now, "before": before, "series": series, "sites": sites.count(),
        "signals": asdict(signals(sites)), "stale_servers": stale_servers(sites) if is_admin(user) else [],
        "quality": quality_counts(sites), "ranges": {r: ranges.known(r) for r in ranges.VERIFIED},
        "collected_at": TrafficServerState.objects.filter(server__in=sites.values("server_id"))
        .aggregate(at=Max("collected_at"))["at"],
    }  # fmt: skip


MOVERS_SHOWN, MOVERS_MIN_VIEWS, MOVERS_MIN_CHANGE = 5, 30, 0.3  # a week of 30+ views, moving 30 % or more


def movers(sites, today: date | None = None) -> dict[str, list[dict]]:
    """The last whole week against the one before, per site: the biggest falls and rises in page views (and what
    verified Googlebot did meanwhile). Weeks with lost log are left out (a gap is not a fall). One aggregate."""
    today = today or timezone.localdate()
    now_from, before_from = today - timedelta(days=7), today - timedelta(days=14)
    week = Q(day__gte=now_from, day__lt=today)
    rows = (TrafficDay.objects.filter(site__in=sites, day__gte=before_from, day__lt=today)
            .values("site_id", "site__domain__name")
            .annotate(views=Sum("pageviews", filter=week), views_before=Sum("pageviews", filter=~week),
                      gb=Sum("googlebot", filter=week), gb_before=Sum("googlebot", filter=~week),
                      gaps=Count("id", filter=Q(gap=True))))  # fmt: skip
    falling, rising = [], []
    for r in rows:
        now, before = r["views"] or 0, r["views_before"] or 0
        if r["gaps"] or max(now, before) < MOVERS_MIN_VIEWS:
            continue
        change = (now - before) / before if before else None  # None: new (nothing the week before)
        item = {"id": r["site_id"], "domain": r["site__domain__name"], "views": now, "views_before": before,
                "change": round(change, 3) if change is not None else None,
                "googlebot": r["gb"] or 0, "googlebot_before": r["gb_before"] or 0}  # fmt: skip
        if change is not None and change <= -MOVERS_MIN_CHANGE:
            falling.append(item)
        elif change is None or change >= MOVERS_MIN_CHANGE:
            rising.append(item)
    falling.sort(key=lambda m: (m["change"], -m["views_before"]))
    rising.sort(key=lambda m: (-(m["change"] if m["change"] is not None else 99), -m["views"]))
    return {"falling": falling[:MOVERS_SHOWN], "rising": rising[:MOVERS_SHOWN]}


def by_day(sites, dates: list[date]) -> list[dict]:
    """The sites' traffic per day over these dates (the Dashboard's chart): one aggregate."""
    sums = {d["day"]: d for d in TrafficDay.objects.filter(site__in=sites, day__gte=dates[0]).values("day")
            .annotate(**{k: Sum(k) for k in SERIES})}  # fmt: skip
    return [{"date": d, **{k: (sums.get(d) or {}).get(k) or 0 for k in SERIES}} for d in dates]


def _merge_tops(values, top: int = 20) -> dict:
    total = Counter()
    for v in values:
        total.update(v or {})
    return dict(total.most_common(top))


def _deploys(site: Site, by_day: dict) -> list[dict]:
    """The site's last deploys and its traffic the DEPLOY_WINDOW days before and after each (Traffic
    Before/After Deployment): a new release that lost Googlebot or visitors shows here."""
    from apps.core.models import Job

    jobs = (Job.objects.filter(content_type__model="site", content_type__app_label="sites", object_id=str(site.pk),
                               job_type__in=["launch_site", "redeploy_site"], status=Job.Status.SUCCEEDED)
            .exclude(finished_at=None).order_by("-finished_at")[:5])  # fmt: skip
    today = timezone.localdate()
    out = []
    for job in jobs:
        day = timezone.localtime(job.finished_at).date()
        before = [by_day.get(day - timedelta(days=i)) for i in range(1, DEPLOY_WINDOW + 1)]
        after_days = [day + timedelta(days=i) for i in range(1, DEPLOY_WINDOW + 1) if day + timedelta(days=i) < today]
        after = [by_day.get(d) for d in after_days]
        out.append({
            "at": job.finished_at, "job_id": job.pk, "kind": job.job_type, "days_after": len(after_days),
            "before": {k: sum(getattr(r, k) for r in before if r) for k in ("pageviews", "googlebot")},
            "after": {k: sum(getattr(r, k) for r in after if r) for k in ("pageviews", "googlebot")},
        })  # fmt: skip
    return out


def site_report(site: Site, days=30) -> dict:
    days, start, dates = window(days)
    since = min(start, timezone.localdate() - timedelta(days=60))  # the deploys' windows too
    every = {r.day: r for r in TrafficDay.objects.filter(site=site, day__gte=since)}
    rows = [every[d] for d in dates if d in every]
    bots, verified = Counter(), Counter()
    for r in rows:
        bots.update(r.bots or {})
        verified.update(r.verified or {})
    state = getattr(site, "traffic", None)
    seen = {**(state.bot_last if state else {})}
    sure = state.verified_last if state else {}
    timeline = sorted(({"bot": name, "last": ts, "verified_last": sure.get(name)} for name, ts in seen.items()),
                      key=lambda b: -b["last"])  # fmt: skip
    return {
        "days": days,
        "series": [{"date": d, **{k: getattr(every[d], k) if d in every else 0 for k in SERIES}} for d in dates],
        "totals": {**{k: sum(getattr(r, k) for r in rows) for k in TOTALS if k != "visitors"},
                   "bytes": sum(r.bytes for r in rows),
                   "visitors_per_day": round(sum(r.visitors for r in rows) / days, 1)},
        "pages": _merge_tops(r.pages for r in rows), "referrers": _merge_tops(r.referrers for r in rows),
        "not_found_paths": _merge_tops(r.not_found_paths for r in rows),
        "bots": dict(bots.most_common()), "verified": dict(verified.most_common()),
        "refused": dict(sum((Counter(r.refused or {}) for r in rows), Counter())),
        "verified_refused": dict(sum((Counter(r.verified_refused or {}) for r in rows), Counter())),
        "googlebot_last": max((r.googlebot_last for r in rows if r.googlebot_last), default=None),
        "first_googlebot_at": state.first_googlebot_at if state else None,
        "timeline": [{**b, "last": datetime.fromtimestamp(b["last"], UTC),
                      "verified_last": datetime.fromtimestamp(b["verified_last"], UTC) if b["verified_last"] else None}
                     for b in timeline[:15]],
        "new_pages": [{"path": p.path, "first": p.first_googlebot_at, "last": p.last_googlebot_at,
                       "hits": p.googlebot_hits}
                      for p in TrafficPage.objects.filter(site=site).order_by("-first_googlebot_at")[:20]],
        "deploys": _deploys(site, every),
        "incomplete_days": [r.day for r in rows if r.gap],
        "quality": quality(state, sum(1 for r in rows if r.gap)),
        "collected_at": state.collected_at if state else None, "error": state.error if state else "",
        "googlebot_verified": ranges.known("googlebot"),
    }  # fmt: skip
