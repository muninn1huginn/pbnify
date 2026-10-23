"""Moving a running site: to another server, or to another DNS provider.

Both reuse the launch steps, so each stage can be retried on its own. A server move has no downtime:
the old server keeps serving until DNS points at the new one (the health step waits for that), and
only then is the site removed from it. A DNS move leaves the old zone in place for a quick way back.
"""

from apps.core.jobs import register_pipeline
from apps.deploy.deployers import get_deployer
from apps.deploy.models import Release
from apps.dns.models import DnsProvider
from apps.infra.models import Server

from .launch import _site, activate, build_and_upload, dns_records, health, prepare_server, setup_dns_zone


def target_server(site, server_id) -> Server:
    """The server a site may move to, or ValueError explaining why not."""
    server = Server.objects.with_load().select_related("provider").filter(pk=server_id).first()
    if server is None:
        raise ValueError("No such server")
    if server.pk == site.server_id:
        raise ValueError(f"The site is already on {server.name}")
    if server.status not in (Server.Status.ACTIVE, Server.Status.PROVISIONING):
        raise ValueError(f"{server.name} is {server.status}")
    if server.site_count >= server.capacity:
        raise ValueError(f"{server.name} is full ({server.site_count}/{server.capacity} sites)")
    return server


def target_dns(site, provider_id) -> DnsProvider:
    provider = DnsProvider.objects.filter(pk=provider_id, is_active=True).first()
    if provider is None:
        raise ValueError("No such active DNS provider")
    if provider.pk == site.domain.dns_provider_id:
        raise ValueError(f"The domain already uses {provider.name}")
    return provider


# --- move to another server ---------------------------------------------------------
def move_validate(ctx):
    site = _site(ctx)
    if site.server_id is None or not site.current_release:
        raise ValueError("The site is not deployed yet: Launch it instead of moving it")
    server = target_server(site, ctx.job.params.get("server_id"))
    return {"from_server_id": site.server_id, "from": site.server.name, "to_server_id": server.pk, "to": server.name}


def switch_server(ctx):
    site = _site(ctx)
    plan = ctx.output_of("move_validate")
    site.server_id = plan["to_server_id"]
    site.save(update_fields=["server", "updated_at"])
    # Releases kept so far live on the old server only; the next one is built for the new server.
    Release.objects.filter(site=site, pruned=False).update(pruned=True)
    return {"server": plan["to"]}


def cleanup_old_server(ctx):
    """The site off the old server. After a failover the old server is down: its tunnel (Cloudflare's API) still
    stops routing the site, and the files are removed when the server answers again (apps.infra.failover)."""
    site = _site(ctx)
    old = Server.objects.select_related("provider").get(pk=ctx.output_of("move_validate")["from_server_id"])
    out = {"removed_from": old.name}
    try:
        get_deployer(old).remove(site.domain.name)
    except Exception as exc:
        if not ctx.job.params.get("failover"):
            raise
        from apps.infra.failover import leave_behind

        leave_behind(old, site.domain.name)
        out = {"left_on": old.name, "why": f"{type(exc).__name__}: removed when the server is back"}
    if old.uses_tunnel:
        from apps.infra.tunnel import sync_ingress

        sync_ingress(old)  # the site is no longer on it: drop its hostnames from that tunnel
    return out


@register_pipeline("move_site")
def move_site_steps():
    return [
        ("move_validate", move_validate),
        ("switch_server", switch_server),
        ("prepare_server", prepare_server),
        ("build_and_upload", build_and_upload),
        ("activate", activate),
        ("dns_records", dns_records),
        ("health_check", health),
        ("cleanup_old_server", cleanup_old_server),
    ]


# --- move to another DNS provider ---------------------------------------------------
def dns_validate(ctx):
    site = _site(ctx)
    domain = site.domain
    provider = target_dns(site, ctx.job.params.get("dns_provider_id"))
    return {"from": domain.dns_provider.name if domain.dns_provider else None, "old_zone_id": domain.dns_zone_id,
            "to_provider_id": provider.pk, "to": provider.name}  # fmt: skip


def switch_dns_provider(ctx):
    domain = _site(ctx).domain
    domain.dns_provider_id = ctx.output_of("dns_validate")["to_provider_id"]
    domain.dns_zone_id = ""  # setup_dns_zone creates the zone there and points the registrar at it
    domain.save(update_fields=["dns_provider", "dns_zone_id", "updated_at"])
    return {"provider": ctx.output_of("dns_validate")["to"]}


def records_if_placed(ctx):
    site = _site(ctx)
    if site.server_id is None:
        return {"skipped": "the site has no server yet; Launch adds the records"}
    return dns_records(ctx)


@register_pipeline("change_dns")
def change_dns_steps():
    return [
        ("dns_validate", dns_validate),
        ("switch_dns_provider", switch_dns_provider),
        ("setup_dns_zone", setup_dns_zone),
        ("dns_records", records_if_placed),
    ]
