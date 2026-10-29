"""A collection's reply into the database: the hours into their days, the cursors forward, in one transaction.

Each site's reply is a batch: the log span between the cursor the request carried and the one the agent moved it
to (batch_id). It is stored only if the site's cursor is still the one the request carried, in the same
transaction as the counts, so:
- a reply lost on the way (or a failed transaction) is read again next time, nothing missing;
- a reply stored twice (a retried task, two collections of one server) is refused the second time, nothing
  counted twice: counters, sketch and tops alike.
"""

import hashlib
import json
from collections import Counter, defaultdict
from datetime import UTC, datetime, timedelta

from django.conf import settings
from django.db import transaction
from django.utils import timezone

from . import agent
from .models import TrafficDay, TrafficPage, TrafficSite

FRESH = {"head": "", "offset": 0, "ts": None}


def cursor_of(state: TrafficSite | None) -> dict:
    return state.as_agent() if state is not None else dict(FRESH)


def batch_id(site_id: int, before: dict, after: dict) -> str:
    span = json.dumps([site_id, before, after], sort_keys=True, default=str)
    return hashlib.sha256(span.encode()).hexdigest()


def _at(epoch) -> datetime | None:
    return datetime.fromtimestamp(float(epoch), UTC) if epoch else None


def _local_day(hour_start: int):
    return timezone.localtime(datetime.fromtimestamp(hour_start, UTC)).date()


def _top(into: dict, add: dict) -> dict:
    total = Counter(into)
    total.update(add)
    return dict(total.most_common(settings.TRAFFIC_TOP_KEPT))


def _add_hour(day: TrafficDay, hour: dict) -> None:
    bots, verified, status = hour.get("bots") or {}, hour.get("verified") or {}, hour.get("status") or {}
    for field in ("requests", "pageviews", "human_requests", "unknown_requests", "own_requests", "bytes"):
        setattr(day, field, getattr(day, field) + hour.get(field, 0))
    day.bot_requests += sum(bots.values())
    day.googlebot += verified.get("googlebot", 0)
    day.googlebot_claimed += bots.get("googlebot", 0)
    day.not_found += status.get("404", 0)
    day.status = dict(Counter(day.status) + Counter(status))
    day.refused = dict(Counter(day.refused) + Counter(hour.get("refused") or {}))
    day.verified_refused = dict(Counter(day.verified_refused) + Counter(hour.get("verified_refused") or {}))
    day.bots = dict(Counter(day.bots) + Counter(bots))
    day.verified = dict(Counter(day.verified) + Counter(verified))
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
    seen = _at((hour.get("verified_last") or {}).get("googlebot"))
    if seen:
        day.googlebot_last = max(day.googlebot_last or seen, seen)


def _add_days(site, hours: dict, gap: bool) -> None:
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


def _latest(into: dict, add: dict) -> dict:
    out = dict(into)
    for name, ts in add.items():
        out[name] = max(float(out.get(name) or 0), float(ts))
    return out


def _add_state(state: TrafficSite, hours: dict) -> None:
    for hour in hours.values():
        state.bot_last = _latest(state.bot_last, hour.get("bot_last") or {})
        state.verified_last = _latest(state.verified_last, hour.get("verified_last") or {})
    first = min((h["verified_last"]["googlebot"] for h in hours.values()
                 if (h.get("verified_last") or {}).get("googlebot")), default=None)  # fmt: skip
    # the first verified visit is the earliest hour that had one (the hour's last is close enough to it)
    if first and (state.first_googlebot_at is None or _at(first) < state.first_googlebot_at):
        state.first_googlebot_at = _at(first)


def _add_pages(site, hours: dict) -> None:
    """New Page Discovery: the paths verified Googlebot fetched, first and last time."""
    seen: dict[str, list] = {}
    for start, hour in hours.items():
        at = _at(int(start) + 3599)
        for path, n in (hour.get("gb_pages") or {}).items():
            if path == agent.OVERFLOW:
                continue
            first, last, hits = seen.get(path, (at, at, 0))
            seen[path] = (min(first, at), max(last, at), hits + n)
    if not seen:
        return
    known = {p.path: p for p in TrafficPage.objects.select_for_update().filter(site=site, path__in=list(seen))}
    room = settings.TRAFFIC_PAGES_PER_SITE - TrafficPage.objects.filter(site=site).count()
    new = []
    for path, (first, last, hits) in seen.items():
        page = known.get(path)
        if page is not None:
            page.first_googlebot_at = min(page.first_googlebot_at, first)
            page.last_googlebot_at = max(page.last_googlebot_at, last)
            page.googlebot_hits += hits
            page.save(update_fields=["first_googlebot_at", "last_googlebot_at", "googlebot_hits"])
        elif room > 0:
            new.append(TrafficPage(site=site, path=path[:200], first_googlebot_at=first, last_googlebot_at=last,
                                   googlebot_hits=hits))  # fmt: skip
            room -= 1
    TrafficPage.objects.bulk_create(new, ignore_conflicts=True)


def apply(sites: list, sent: dict[int, dict], reply: dict) -> dict:
    """sites: the server's sites the request named; sent: site id -> the cursor the request carried; reply: the
    agent's. -> {"read", "errors": {domain: why}, "raced": [domains], "skipped": [domains], "backlog": n}"""
    by_domain = {s.domain.name: s for s in sites}
    now = timezone.now()
    out = {"read": 0, "errors": {}, "raced": [], "skipped": [], "backlog": 0}
    with transaction.atomic():
        states = {c.site_id: c for c in TrafficSite.objects.select_for_update().filter(site__in=sites)}
        for domain, result in (reply.get("sites") or {}).items():
            site = by_domain.get(domain)
            if site is None:
                continue
            state = states.get(site.pk) or TrafficSite(site=site)
            if cursor_of(states.get(site.pk)) != sent[site.pk]:
                out["raced"].append(domain)  # stored already (a repeat) or by another collection: not again
                continue
            if "skipped" in result:
                out["skipped"].append(domain)  # out of time this round: the next one starts with it
                continue
            if "error" in result:
                state.error = str(result["error"])[:500]
                out["errors"][domain] = state.error
                state.save()
                continue
            hours, after = result.get("hours") or {}, result.get("cursor") or {}
            batch = batch_id(site.pk, sent[site.pk], after)
            if batch == state.last_batch and hours:
                out["raced"].append(domain)
                continue
            _add_days(site, hours, bool(result.get("gap")))
            _add_state(state, hours)
            _add_pages(site, hours)
            state.head, state.offset, state.ts = after.get("head", ""), int(after.get("offset", 0)), after.get("ts")
            state.last_batch, state.collected_at, state.error = batch, now, ""
            state.complete = bool(result.get("complete"))
            if result.get("truncated"):
                state.truncated_at = now
            state.save()
            out["read"] += 1
            out["backlog"] += not state.complete
    return out


def tidy(today=None) -> dict:
    """Sketches of days long closed, tops and bot detail past their retention: cleared (the counters stay)."""
    today = today or timezone.localdate()
    sketches = TrafficDay.objects.filter(day__lt=today - timedelta(days=settings.TRAFFIC_SKETCH_DAYS),
                                         visitors_hll__isnull=False).update(visitors_hll=None)  # fmt: skip
    tops = (TrafficDay.objects.filter(day__lt=today - timedelta(days=settings.TRAFFIC_TOPS_RETENTION_DAYS))
            .exclude(pages={}, referrers={}, not_found_paths={})
            .update(pages={}, referrers={}, not_found_paths={}))  # fmt: skip
    bots = (TrafficDay.objects.filter(day__lt=today - timedelta(days=settings.TRAFFIC_BOTS_RETENTION_DAYS))
            .exclude(bots={}, verified={}, status={}).update(bots={}, verified={}, status={}))  # fmt: skip
    return {"sketches": sketches, "tops": tops, "bots": bots}
