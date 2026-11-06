"""Index checks: Google's site:<domain> through DataForSEO, against the pages of the site's live release.

    check(site)      one check now: a history row, every page's first/last time in the index, the alerts
    due_sites()      live sites not checked for the interval of IndexingSettings, never-checked first
    dispatch()       a run: as many due sites as its share and the DataForSEO budget allow, one task each
    run_if_scheduled()  every few minutes (beat): a run once in each slot of the admins' schedule

A slot is a weekday of the schedule at its hour, local time (TIME_ZONE). The hour the clock skips in spring starts
an hour later, the one it repeats in autumn runs once. A slot missed while beat or the workers were down still runs
up to INDEXING_CATCH_UP_HOURS after its start; one begun before the schedule last changed does not. A run by hand
is no slot: the scheduled one still follows.

How many results a check reads follows the site: its page count and a margin, in hundreds (DataForSEO bills per
hundred), at most INDEXING_MAX_DEPTH (700, DataForSEO's limit). A site with more pages than that is checked as far
as Google answers and the check says it was cut short.

Alerts (Notification Center, module "indexing"): a site that was in the index and has nothing there now
(critical, until pages are back), a site live for INDEXING_GRACE_DAYS and never indexed (until it is), and a fall
to half the indexed pages or less since the last check.
"""

import logging
import math
import time
from datetime import UTC, date, datetime, timedelta
from datetime import time as clock
from decimal import Decimal
from urllib.parse import unquote, urlsplit

from django.conf import settings
from django.db import transaction
from django.db.models import F, Max, OuterRef, Q, Subquery
from django.utils import timezone

from apps.core.paid import PaidOperationBlocked
from apps.costs import charges
from apps.domains.models import domain_dir
from apps.notifications.events import emit, resolve
from apps.seo import dataforseo
from apps.seo.models import DataForSeoAccount
from apps.sites.models import Site

from .models import IndexCheck, IndexedPage, IndexingSettings

log = logging.getLogger(__name__)
S = IndexCheck.State
DROP_MIN_PAGES = 4  # a fall from 3 to 1 page is noise, not a drop
MARGIN = 1.2  # read a fifth more than the site's pages: Google may also have pages the site no longer has


def page_path(rel: str) -> str:
    """The URL path a built file answers: index.html files are their directory."""
    if rel == "index.html":
        return "/"
    if rel.endswith("/index.html"):
        return "/" + rel[: -len("index.html")]
    return "/" + rel


def site_pages(site: Site) -> set[str] | None:
    """The page paths of the live release, from its build; None when the build is not here to read."""
    if not site.current_release:
        return None
    root = domain_dir(settings.BUILD_ROOT, site.domain.name) / site.current_release
    if not root.is_dir():
        return None
    paths = set()
    for f in root.rglob("*.html"):
        rel = f.relative_to(root).as_posix()
        if rel == "404.html" or any(part.startswith(".") for part in rel.split("/")):
            continue
        paths.add(page_path(rel))
    return paths


def other_host(url: str, domain: str) -> bool:
    """A result on a subdomain other than www: site:<domain> returns those too, and they are not this site."""
    host = (urlsplit(url).hostname or "").lower()
    return host.endswith(f".{domain}") and host != f"www.{domain}"


def google_path(url: str, domain: str) -> str | None:
    """A result's path on this site (http or https, with or without www), or None for another host."""
    parts = urlsplit(url)
    host = (parts.hostname or "").lower()
    if host not in (domain, f"www.{domain}"):
        return None
    path = unquote(parts.path or "/")
    return path[: -len("index.html")] if path.endswith("/index.html") else path


def depth_for(pages: int | None) -> int:
    """Results to read: the site's pages and a margin, in hundreds, within DataForSEO's limit."""
    wanted = math.ceil((pages or 0) * MARGIN / 100) * 100
    return max(100, min(wanted, settings.INDEXING_MAX_DEPTH))


def cost_estimate(depth: int) -> Decimal:
    return settings.INDEXING_COST_PER_100 * (depth // 100)


def check(site: Site) -> IndexCheck:
    """One check of the site now. A refusal (no account, budget, DataForSEO) is a failed check, never an alert."""
    domain = site.domain.name
    ours = site_pages(site)
    depth = depth_for(len(ours) if ours is not None else None)
    ever_indexed = site.index_checks.filter(found__gt=0).exists()
    previous = site.index_checks.exclude(state=S.FAILED).first()
    try:
        if not DataForSeoAccount.current().is_active:
            raise dataforseo.SeoProviderError("DataForSEO is switched off in Settings")
        try:
            charges.ensure_budget("dataforseo", cost_estimate(depth))
        except PaidOperationBlocked as exc:
            raise dataforseo.SeoProviderError(f"{exc}; raise it in Costs or wait for the next month") from None
        found = _site_search(domain, depth)
    except dataforseo.SeoProviderError as exc:
        return IndexCheck.objects.create(site=site, state=S.FAILED, depth=depth, error=str(exc)[:2000],
                                         pages_total=len(ours) if ours is not None else None)  # fmt: skip
    charges.charge("dataforseo", "index_check", found["cost"], ref=charges.new_ref("dataforseo:index"), site=site,
                   domain_name=domain, depth=depth)  # fmt: skip

    google = {p for p in (google_path(u, domain) for u in found["urls"]) if p is not None}
    indexed = google & ours if ours is not None else google
    if not google:
        state = S.NOT_INDEXED
    elif ours is not None and len(indexed) < len(ours):
        state = S.PARTIAL
    else:
        state = S.INDEXED
    with transaction.atomic():
        row = IndexCheck.objects.create(
            site=site,
            state=state,
            depth=depth,
            truncated=len(found["urls"]) >= depth,
            google_estimate=found["total"],
            pages_total=len(ours) if ours is not None else None,
            pages_indexed=len(indexed),
            found=len(google),
            not_on_site=sorted(google - ours)[: settings.INDEXING_KEEP_NOT_ON_SITE] if ours is not None else [],
            other_hosts=sorted({u for u in found["urls"] if other_host(u, domain)})[
                : settings.INDEXING_KEEP_NOT_ON_SITE
            ],
            cost_usd=found["cost"],
        )
        _record_pages(site, ours, google, row.checked_at)
    _notify(site, row, previous, ever_indexed)
    return row


RETRY_PAUSES = (3, 10)  # seconds before the second and the third try of a call DataForSEO failed on its side


def _site_search(domain: str, depth: int) -> dict:
    """site: through DataForSEO, tried again after a pause when the failure is DataForSEO's own."""
    for pause in (*RETRY_PAUSES, None):
        try:
            return dataforseo.site_search(domain, depth=depth, location_code=settings.INDEXING_LOCATION_CODE,
                                          language_code=settings.INDEXING_LANGUAGE)  # fmt: skip
        except dataforseo.SeoProviderError as exc:
            if not exc.transient or pause is None:
                raise
            log.warning("index check of %s: %s; again in %ss", domain, exc, pause)
            time.sleep(pause)
    raise AssertionError("unreachable")


def _record_pages(site: Site, ours: set[str] | None, google: set[str], now) -> None:
    known = {p.path: p for p in site.indexed_pages.all()}
    new = [
        IndexedPage(site=site, path=path[:1000], on_site=ours is None or path in ours, indexed=path in google,
                    first_indexed_at=now if path in google else None, last_indexed_at=now if path in google else None)
        for path in ((ours or set()) | google) - set(known)
    ]  # fmt: skip
    IndexedPage.objects.bulk_create(new, ignore_conflicts=True, batch_size=1000)
    for path, page in known.items():
        page.on_site = page.on_site if ours is None else path in ours
        page.indexed = path in google
        if page.indexed:
            page.first_indexed_at = page.first_indexed_at or now
            page.last_indexed_at = now
    IndexedPage.objects.bulk_update(
        known.values(), ["on_site", "indexed", "first_indexed_at", "last_indexed_at"], batch_size=1000
    )


def _notify(site: Site, row: IndexCheck, previous: IndexCheck | None, ever_indexed: bool) -> None:
    if row.found == 0:
        if ever_indexed:
            emit("indexing.deindexed", obj=site, title=f"{site} is out of Google's index",
                 message="Google returns no page of the site for site:; it had some before.")  # fmt: skip
            return
        live_since = site.went_live_at or site.created_at
        if live_since <= timezone.now() - timedelta(days=settings.INDEXING_GRACE_DAYS):
            emit("indexing.not_indexed", obj=site, title=f"{site} is not in Google's index yet",
                 message=f"Live since {live_since:%Y-%m-%d}; Google returns none of its pages.")  # fmt: skip
        return
    resolve("indexing.deindexed", obj=site, message=f"{row.found} pages in the index again")
    resolve("indexing.not_indexed", obj=site, message=f"{row.found} pages in the index")
    fell = previous is not None and previous.pages_indexed >= DROP_MIN_PAGES
    if fell and row.pages_indexed * 2 <= previous.pages_indexed:
        emit("indexing.dropped", obj=site, title=f"{site}: indexed pages fell to {row.pages_indexed}",
             message=f"{previous.pages_indexed} → {row.pages_indexed} pages in Google's index since "
                     f"{previous.checked_at:%Y-%m-%d}.",
             dedup_key=f"indexing.dropped:{site.pk}:{row.pk}")  # fmt: skip


def due_sites(interval_days: int | None = None):
    """Live sites whose last check (failed ones too) is older than the interval, never-checked ones first; each
    with `last_pages`, the page count its last check saw (what the budget estimate reads, no build walked)."""
    days = interval_days or IndexingSettings.current().interval_days
    last_pages = (
        IndexCheck.objects.filter(site=OuterRef("pk"))
        .exclude(pages_total=None)
        .order_by("-checked_at")
        .values("pages_total")[:1]
    )
    return (
        Site.objects.filter(status=Site.Status.LIVE)
        .select_related("domain")
        .annotate(last=Max("index_checks__checked_at"), last_pages=Subquery(last_pages))
        .filter(Q(last=None) | Q(last__lt=timezone.now() - timedelta(days=days)))  # never checked: due too
        .order_by(F("last").asc(nulls_first=True), "pk")
    )


def is_due(site: Site) -> bool:
    return due_sites().filter(pk=site.pk).exists()


def run_share(config: IndexingSettings) -> int:
    """Sites one run checks: the setting, or (0) every live site once an interval over the runs that fall in it,
    twice as many while there is a backlog."""
    if config.max_per_run:
        return config.max_per_run
    live = Site.objects.filter(status=Site.Status.LIVE).count()
    runs = max(1.0, len(config.weekdays) * config.interval_days / 7)
    return 2 * math.ceil(live / runs)


def dispatch(config: IndexingSettings | None = None) -> dict:
    """A run: the due sites, one task each (queue "monitoring"), as many as the run's share and the budget allow."""
    from .tasks import check_site

    config = config or IndexingSettings.current()
    account = DataForSeoAccount.current()
    if not (account.has_key and account.is_active):
        return {"skipped": "DataForSEO is not set up"}
    share = run_share(config)
    cap = charges.limit("dataforseo")
    room = None if cap is None else cap - charges.spent("dataforseo")
    queued, left = 0, room
    for site in due_sites(config.interval_days)[:share]:
        estimate = cost_estimate(depth_for(site.last_pages))
        if left is not None:
            if left < estimate:
                break
            left -= estimate
        if settings.CELERY_TASK_ALWAYS_EAGER:  # tests and dev without Redis: inline, as apps.core.tasks does
            check_site(site.pk)
        else:
            check_site.apply_async(args=[site.pk], queue="monitoring")
        queued += 1
    return {"queued": queued, "share": share, "budget_room": str(room) if room is not None else None}


def last_page_counts(sites) -> dict[int, int | None]:
    """Each site's page count as its last check saw it (what a cost estimate reads)."""
    last_pages = (IndexCheck.objects.filter(site=OuterRef("pk")).exclude(pages_total=None).order_by("-checked_at")
                  .values("pages_total")[:1])  # fmt: skip
    return dict(sites.annotate(last_pages=Subquery(last_pages)).values_list("pk", "last_pages"))


def queue_checks(sites, *, dry_run: bool = False) -> dict:
    """The sites chosen by hand, checked now whatever their last check (one task each, queue "monitoring"), as many
    as the DataForSEO budget allows: the rest are skipped with the reason. dry_run: what it would queue and cost."""
    from .tasks import check_site

    account = DataForSeoAccount.current()
    if not (account.has_key and account.is_active):
        return {"queued": [], "skipped": [{"id": s.pk, "reason": "DataForSEO is not set up"} for s in sites],
                "estimate_usd": "0"}  # fmt: skip
    pages = last_page_counts(Site.objects.filter(pk__in=[s.pk for s in sites]))
    cap = charges.limit("dataforseo")
    left = None if cap is None else cap - charges.spent("dataforseo")
    out = {"queued": [], "skipped": [], "estimate_usd": Decimal(0)}
    for site in sites:
        cost = cost_estimate(depth_for(pages.get(site.pk)))
        if left is not None:
            if left < cost:
                out["skipped"].append({"id": site.pk, "reason": "Over the DataForSEO budget (Costs)"})
                continue
            left -= cost
        out["estimate_usd"] += cost
        out["queued"].append(site.pk)
        if dry_run:
            continue
        if settings.CELERY_TASK_ALWAYS_EAGER:
            check_site(site.pk, force=True)
        else:
            check_site.apply_async(args=[site.pk], kwargs={"force": True}, queue="monitoring")
    out["estimate_usd"] = str(out["estimate_usd"])
    return out


def slot_start(day: date, hour: int) -> datetime:
    """The schedule's hour on that day, local time, in UTC (aware datetimes in one zone compare by the wall clock).
    make_aware reads a wall time the clock skips with the offset before the change (03:00 on the spring day is
    04:00) and a repeated one as its first pass."""
    return timezone.make_aware(datetime.combine(day, clock(hour))).astimezone(UTC)


def current_slot(config: IndexingSettings, now: datetime) -> datetime | None:
    """The slot begun at or before `now` and less than INDEXING_CATCH_UP_HOURS ago, if any."""
    if not config.enabled:
        return None
    now, catch_up = now.astimezone(UTC), timedelta(hours=settings.INDEXING_CATCH_UP_HOURS)
    today = timezone.localdate(now)
    for day in (today, today - timedelta(days=1)):  # an hour late at night is still caught up after midnight
        start = slot_start(day, config.hour)
        if day.weekday() in config.weekdays and start <= now < start + catch_up:
            return start
    return None


def next_slot(config: IndexingSettings, now: datetime | None = None) -> datetime | None:
    """When the next scheduled run starts: the current slot while it has not run, else the next one."""
    now = (now or timezone.now()).astimezone(UTC)
    current = current_slot(config, now)
    if current and not (config.last_slot and config.last_slot >= current):
        return current
    if not (config.enabled and config.weekdays):
        return None
    today = timezone.localdate(now)
    for offset in range(8):
        day = today + timedelta(days=offset)
        if day.weekday() in config.weekdays and (start := slot_start(day, config.hour)) > now:
            return start
    return None


def run_if_scheduled(now: datetime | None = None) -> dict:
    """Called every few minutes: a run once in each slot of the schedule."""
    now = now or timezone.now()
    with transaction.atomic():
        config = IndexingSettings.objects.select_for_update().get(pk=IndexingSettings.current().pk)
        slot = current_slot(config, now)
        if slot is None:
            return {"skipped": "not scheduled now"}
        if config.last_slot and config.last_slot >= slot:
            return {"skipped": "this slot ran already"}
        config.last_slot = slot
        config.save(update_fields=["last_slot", "updated_at"])
    return run_now(config, trigger="schedule")


def run_now(config: IndexingSettings | None = None, trigger: str = "manual") -> dict:
    """A run of the due sites, scheduled or by hand; what it queued is kept for the page."""
    config = config or IndexingSettings.current()
    out = dispatch(config) | {"trigger": trigger}
    IndexingSettings.objects.filter(pk=config.pk).update(last_run=out, last_run_at=timezone.now())
    return out
