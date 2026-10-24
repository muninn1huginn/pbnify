"""A collection's reply into the database: the hours into their days, the cursors forward, in one transaction.

A site's counts and its cursor move together, so a reply lost on the way is read again next time and nothing
is counted twice. A cursor that moved since the collection read it (another collection got there first) means
this reply's counts for that site are already in: they are dropped.
"""

from collections import Counter, defaultdict
from datetime import UTC, datetime, timedelta

from django.conf import settings
from django.db import transaction
from django.utils import timezone

from . import agent
from .models import TrafficCursor, TrafficDay

FRESH = {"head": "", "offset": 0, "ts": None}


def cursor_of(cursor: TrafficCursor | None) -> dict:
    return cursor.as_agent() if cursor is not None else dict(FRESH)


def _local_day(hour_start: int):
    return timezone.localtime(datetime.fromtimestamp(hour_start, UTC)).date()


def _top(into: dict, add: dict) -> dict:
    total = Counter(into)
    total.update(add)
    return dict(total.most_common(settings.TRAFFIC_TOP_KEPT))


def _add_hour(day: TrafficDay, hour: dict) -> None:
    bots = hour.get("bots") or {}
    status = hour.get("status") or {}
    day.requests += hour.get("requests", 0)
    day.pageviews += hour.get("pageviews", 0)
    day.bytes += hour.get("bytes", 0)
    day.bot_requests += sum(bots.values())
    day.googlebot += bots.get("googlebot", 0)
    day.not_found += status.get("404", 0)
    day.status = dict(Counter(day.status) + Counter(status))
    day.bots = dict(Counter(day.bots) + Counter(bots))
    day.pages = _top(day.pages, hour.get("pages") or {})
    day.referrers = _top(day.referrers, hour.get("referrers") or {})
    day.not_found_paths = _top(day.not_found_paths, hour.get("not_found") or {})
    if hour.get("visitors_hll"):
        # a sketch already dropped (data more than TRAFFIC_SKETCH_DAYS late): the count stays as it was
        if day.visitors_hll is not None or not day.visitors:
            sketch = bytearray(day.visitors_hll) if day.visitors_hll is not None else agent.hll_new()
            agent.hll_merge(sketch, agent.hll_decode(hour["visitors_hll"]))
            day.visitors_hll = bytes(sketch)
            day.visitors = agent.hll_count(sketch)
    if hour.get("googlebot_last"):
        seen = datetime.fromtimestamp(hour["googlebot_last"], UTC)
        day.googlebot_last = max(day.googlebot_last or seen, seen)


def _add_site(site, hours: dict, gap: bool) -> None:
    by_day = defaultdict(list)
    for start, hour in hours.items():
        by_day[_local_day(int(start))].append(hour)
    if gap and not by_day:
        by_day[timezone.localdate()] = []
    for day_date, parts in by_day.items():
        day, _ = TrafficDay.objects.select_for_update().get_or_create(site=site, day=day_date)
        for hour in parts:
            _add_hour(day, hour)
        day.gap = day.gap or gap
        day.save()


def apply(sites: list, sent: dict[int, dict], reply: dict) -> dict:
    """sites: the server's sites the request named; sent: site id -> the cursor the request carried; reply: the
    agent's. -> {"read": n, "errors": {domain: why}, "raced": [domains]}"""
    by_domain = {s.domain.name: s for s in sites}
    now = timezone.now()
    out = {"read": 0, "errors": {}, "raced": []}
    with transaction.atomic():
        cursors = {c.site_id: c for c in TrafficCursor.objects.select_for_update().filter(site__in=sites)}
        for domain, result in (reply.get("sites") or {}).items():
            site = by_domain.get(domain)
            if site is None:
                continue
            cursor = cursors.get(site.pk) or TrafficCursor(site=site)
            if cursor_of(cursors.get(site.pk)) != sent[site.pk]:
                out["raced"].append(domain)
                continue
            if "error" in result:
                cursor.error = str(result["error"])[:500]
                out["errors"][domain] = cursor.error
                cursor.save()
                continue
            _add_site(site, result.get("hours") or {}, bool(result.get("gap")))
            new = result.get("cursor") or {}
            cursor.head, cursor.offset, cursor.ts = new.get("head", ""), int(new.get("offset", 0)), new.get("ts")
            cursor.collected_at, cursor.error = now, ""
            cursor.save()
            out["read"] += 1
    return out


def tidy(today=None) -> dict:
    """Sketches of days long closed and tops past their retention: cleared (the counters stay)."""
    today = today or timezone.localdate()
    sketches = TrafficDay.objects.filter(day__lt=today - timedelta(days=settings.TRAFFIC_SKETCH_DAYS),
                                         visitors_hll__isnull=False).update(visitors_hll=None)  # fmt: skip
    tops = (TrafficDay.objects.filter(day__lt=today - timedelta(days=settings.TRAFFIC_TOPS_RETENTION_DAYS))
            .exclude(pages={}, referrers={}, not_found_paths={})
            .update(pages={}, referrers={}, not_found_paths={}))  # fmt: skip
    return {"sketches": sketches, "tops": tops}
