"""The daily look at the signals (report.signals) as notifications: one incident per site and kind, closed when the
site is fine again; a server whose collection stopped answering is told to the admins."""

from django.utils import timezone

from apps.infra.models import Server
from apps.notifications.events import default_key, emit, open_incidents, resolve
from apps.notifications.models import Severity
from apps.sites.models import Site

from . import report

INCIDENTS = {"googlebot_gone": "traffic.googlebot_gone", "traffic_zero": "traffic.zero",
             "search_engine_refused": "traffic.search_engine_refused"}  # fmt: skip


def _close_the_rest(event_type: str, still: set[int], message: str) -> int:
    """Resolve the open incidents of this type whose object is no longer in `still` (only those: no query per site)."""
    closed = 0
    for object_id, key in open_incidents(event_type).items():
        if int(object_id) not in still:
            resolve(event_type, dedup_key=key, message=message)
            closed += 1
    return closed


def evaluate(today=None) -> dict:
    sites = Site.objects.exclude(current_release="").filter(server__isnull=False)
    found = report.signals(sites, today)
    by_id = Site.objects.in_bulk([s["id"] for k in report.Signals.KINDS for s in found.of(k)])
    for s in found.googlebot_gone:
        seen = f"last seen {timezone.localtime(s['last_seen']):%Y-%m-%d %H:%M}" if s["last_seen"] else "not seen lately"
        emit("traffic.googlebot_gone", obj=by_id[s["id"]], title=f"Googlebot stopped visiting {s['domain']}",
             message=f"It came in the two weeks before and not in the last {report.GOOGLEBOT_GONE_DAYS} days ({seen}).",
             target_url=f"/sites/{s['id']}?tab=traffic")  # fmt: skip
    for s in found.traffic_zero:
        emit("traffic.zero", obj=by_id[s["id"]], title=f"No visitors on {s['domain']}",
             message=f"No page views for {report.ZERO_DAYS} days; it had {s['before_per_day']} a day before.",
             target_url=f"/sites/{s['id']}?tab=traffic")  # fmt: skip
    for s in found.search_engine_refused:
        who = ", ".join(f"{name} {n}×" for name, n in sorted(s["refused"].items()))
        emit("traffic.search_engine_refused", obj=by_id[s["id"]], title=f"Search engines turned away on {s['domain']}",
             message=f"Verified by address, answered 403/410/429/503 yesterday: {who}. A gate or a Crawler Access "
                     "rule is cutting the site's indexing.", target_url=f"/sites/{s['id']}?tab=traffic")  # fmt: skip
    day = (today or timezone.localdate()).isoformat()
    for s in found.not_found_spike:
        site = by_id[s["id"]]
        listed = ", ".join(s["paths"])
        if s["cause"] == "links":
            title = f"{s['not_found']} 404s on {s['domain']}: a broken link?"
            message = f"Usually {s['usual']} a day; most went to {listed} (the site's Traffic tab lists them)."
        else:  # below the Telegram default: there is nothing to fix
            title = f"{s['not_found']} 404s on {s['domain']}: a scanner"
            message = (
                f"Usually {s['usual']} a day. Bots probing for files a static site does not have"
                f"{f' ({listed}, …)' if listed else ''}, each address a few times: nothing to fix on the site."
            )
        emit("traffic.not_found_spike", obj=site, title=title, message=message,
             severity=Severity.WARNING if s["cause"] == "links" else Severity.INFO,
             target_url=f"/sites/{s['id']}?tab=traffic",
             dedup_key=f"{default_key('traffic.not_found_spike', site)}:{day}")  # fmt: skip
    # an incident closes when its site is fine again on sure data; a site whose data is unsure keeps it open
    sure = report.sure_sites(sites, today or timezone.localdate()).values_list("pk", flat=True)
    unsure = set(sites.values_list("pk", flat=True)) - set(sure) if found.unsure else set()
    closed = sum(_close_the_rest(event, {s["id"] for s in found.of(signal)} | unsure, "Fine again")
                 for signal, event in INCIDENTS.items()
                 if signal != "googlebot_gone" or found.googlebot_verified)  # fmt: skip
    stale = report.stale_servers(sites)
    servers = Server.objects.in_bulk([s["id"] for s in stale])
    for s in stale:
        emit("traffic.collection_stale", obj=servers[s["id"]], title=f"Traffic of {s['name']} is not collected",
             message=s["error"] or "Its collection has not answered for hours.", target_url="/traffic")  # fmt: skip
    closed += _close_the_rest("traffic.collection_stale", {s["id"] for s in stale}, "Collected again")
    return {**{k: len(found.of(k)) for k in report.Signals.KINDS}, "unsure": found.unsure, "stale_servers": len(stale),
            "closed": closed}  # fmt: skip
