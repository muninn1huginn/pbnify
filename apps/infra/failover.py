"""Automatic failover: the sites of a server that has been down long enough are moved to other servers.

    run()               after every hourly check (apps.monitoring.tasks.check_all_sites)
    remove_leftovers()  sites moved off a dead server are removed from it once it answers again

Only a server outage moves sites: monitoring opens "server:<id>:down" when every site on a server fails, and
that alert must have been open for PlacementPolicy.failover_after_hours (empty: failover is off). A single site
that is down on a healthy server stays where it is: moving it would not help.

Each site is moved by the ordinary move_site job (build on the new server, DNS, health check), to the server the
launch would pick (apps.infra.placement.rank_servers): not a server that is down too, not one whose tunnel cannot
serve the site's DNS account, not a full one. The old server is not reachable, so the job leaves the site there
(failover=True) and it is removed when the server is back. A site is moved at most once a day, and a run moves at
most MAX_MOVES sites, so a monitoring glitch cannot send the whole network around.
"""

import logging
from collections import Counter
from datetime import timedelta

from django.db import transaction
from django.utils import timezone

from apps.core.jobs import create_job
from apps.core.models import AuditLog, Job
from apps.core.tasks import enqueue_job
from apps.notifications.events import emit

from .models import PlacementPolicy, Server
from .placement import rank_servers

log = logging.getLogger(__name__)

MAX_MOVES = 20
COOLDOWN = timedelta(hours=24)
ACTION = "site_failover"


def _down_since(now) -> dict[int, object]:
    """{server id: when its outage alert opened} for the servers down now."""
    from apps.monitoring.models import Alert

    out = {}
    for key, opened in Alert.objects.filter(key__startswith="server:", key__endswith=":down",
                                            resolved_at__isnull=True).values_list("key", "opened_at"):  # fmt: skip
        try:
            out[int(key.split(":")[1])] = opened
        except (IndexError, ValueError):
            continue
    return out


def _moved_recently(site, now) -> bool:
    return AuditLog.objects.filter(details__action=ACTION, content_type__model="site", object_id=str(site.pk),
                                   created_at__gte=now - COOLDOWN).exists()  # fmt: skip


def _busy(site) -> bool:
    from django.contrib.contenttypes.models import ContentType

    return Job.objects.filter(content_type=ContentType.objects.get_for_model(site), object_id=str(site.pk),
                              status__in=Job.ACTIVE).exists()  # fmt: skip


def run(now=None) -> dict:
    from apps.sites.models import Site

    now = now or timezone.now()
    policy = PlacementPolicy.current()
    if not policy.failover_after_hours:
        return {"off": True}
    down = _down_since(now)
    due = [pk for pk, opened in down.items() if opened <= now - timedelta(hours=policy.failover_after_hours)]
    moved, blocked = [], []
    planned: Counter[int] = Counter()  # sites sent to a server by this run: not on it yet
    for server_id in sorted(due):
        sites = (Site.objects.filter(server_id=server_id, status=Site.Status.LIVE).exclude(current_release="")
                 .select_related("domain__dns_provider").order_by("pk"))  # fmt: skip
        for site in sites:
            if len(moved) >= MAX_MOVES:
                break
            if _busy(site) or _moved_recently(site, now):
                continue
            ranked = rank_servers(site, policy, exclude=set(down), extra_load=planned, dns=site.domain.dns_provider)
            if not ranked:
                blocked.append(site.domain.name)
                continue
            target = ranked[0][4]
            job = create_job("move_site", site, params={"server_id": target.pk, "failover": True})
            planned[target.pk] += 1
            AuditLog.record(AuditLog.Kind.CONFIG, site, action=ACTION, from_server=server_id, to_server=target.pk,
                            job=job.pk, down_since=str(down[server_id]))  # fmt: skip
            transaction.on_commit(lambda job=job: enqueue_job(job, queue="provisioning"))
            emit("monitoring.site_failover", obj=site, title=f"{site.domain.name} moved off a dead server",
                 message=f"its server has been down since {down[server_id]:%Y-%m-%d %H:%M}; moving to {target.name}",
                 metadata={"job": job.pk, "to": target.name})  # fmt: skip
            moved.append(site.domain.name)
        if blocked:
            server = Server.objects.filter(pk=server_id).first()
            emit("monitoring.failover_blocked", obj=server, title=f"Sites cannot be moved off {server or server_id}",
                 message=f"no other server can take {', '.join(blocked[:20])}: add a server, or room on one",
                 dedup_key=f"failover_blocked:{server_id}:{now:%Y-%m-%d}")  # fmt: skip
    return {"moved": moved, "blocked": blocked}


def leave_behind(server: Server, domain: str) -> None:
    """The move could not remove the site from its dead server: done once the server answers."""
    with transaction.atomic():
        row = Server.objects.select_for_update().get(pk=server.pk)
        if domain not in row.pending_removals:
            row.pending_removals = [*row.pending_removals, domain]
            row.save(update_fields=["pending_removals", "updated_at"])


def remove_leftovers() -> dict:
    """Each server with sites left behind: remove them (it answers again), else try at the next run."""
    from apps.deploy.deployers import get_deployer

    done: dict[str, list[str]] = {}
    for server in Server.objects.exclude(pending_removals=[]).select_related("provider"):
        here = set(server.sites.values_list("domain__name", flat=True))  # moved back meanwhile: its own files again
        removed = [d for d in server.pending_removals if d in here]
        for domain in [d for d in server.pending_removals if d not in here]:
            try:
                get_deployer(server).remove(domain)
            except Exception as exc:  # noqa: BLE001 - still down: the next run tries again
                log.info("leftover %s on %s not removed yet: %s", domain, server, exc)
                break
            removed.append(domain)
        if removed:
            with transaction.atomic():
                row = Server.objects.select_for_update().get(pk=server.pk)
                row.pending_removals = [d for d in row.pending_removals if d not in removed]
                row.save(update_fields=["pending_removals", "updated_at"])
            done[server.name] = removed
    return done
