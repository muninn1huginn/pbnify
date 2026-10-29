"""Beat's hourly collection, fanned out a task per server and spread over the hour; the daily tidy."""

from celery import shared_task
from django.conf import settings

from apps.infra.models import Server

from . import alerts, collect, ranges, store


def collected_servers():
    return Server.objects.filter(sites__current_release__gt="").exclude(status=Server.Status.DELETED).distinct()


@shared_task
def collect_all() -> int:
    """A collection per server with deployed sites, each at its own minute (by id): 400 SSH sessions do not
    start in the same second, and a server's collection comes at the same time every hour."""
    if not ranges.current():  # a fresh install: the bots' addresses before the first collection
        ranges.refresh()
    servers = list(collected_servers().values_list("pk", flat=True))
    for pk in servers:
        collect_server.apply_async((pk,), countdown=(pk * 97) % settings.TRAFFIC_SPREAD_SECONDS)
    return len(servers)


@shared_task(acks_late=True, soft_time_limit=settings.TRAFFIC_SSH_TIMEOUT * 2)
def collect_server(server_id: int) -> dict:
    server = Server.objects.select_related("provider").filter(pk=server_id).first()
    if server is None:
        return {"skipped": "gone"}
    try:
        return collect.collect_server(server)
    except Exception as exc:  # noqa: BLE001 - kept on the server's TrafficServerState; the next hour tries again
        return {"error": f"{type(exc).__name__}: {exc}"[:500]}


@shared_task
def tidy() -> dict:
    return store.tidy()


@shared_task
def evaluate() -> dict:
    """The signals as notifications, once a day after the day closed (and the night's collections are in)."""
    return alerts.evaluate()


@shared_task
def refresh_ranges() -> dict:
    """The published IP lists (what makes a visit "verified"); the sites a gate opens to a list that changed get
    the new addresses at once, or the bot's new ones would be turned away."""
    from apps.crawlers.services import reapply_gated

    from .models import BotRanges

    before = dict(BotRanges.objects.values_list("name", "cidrs"))
    out = ranges.refresh()
    changed = {name for name, cidrs in BotRanges.objects.values_list("name", "cidrs") if cidrs != before.get(name)}
    out["gated_sites_applied"] = reapply_gated(changed)
    return out
