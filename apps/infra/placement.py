"""Where a site will go and which DNS it will use — with the reason, so the choice is never a black box.

The launch pipeline uses the same functions, so what the operator sees before launch is what happens.
A server or DNS provider set by hand is kept; 'auto' means the rules below.
"""

from django.db.models import Count, Q

from apps.dns.models import DnsProvider

from .models import Server


def _network_sites(server: Server, exclude_site_id=None):
    """Other sites of the network that share this server's /24 and ASN (footprint neighbours)."""
    from apps.sites.models import Site

    others = Site.objects.exclude(status="archived").exclude(server=None)
    if exclude_site_id:
        others = others.exclude(pk=exclude_site_id)
    same_subnet = others.filter(server__subnet24=server.subnet24).count() if server.subnet24 else 0
    same_asn = others.filter(server__asn=server.asn).count() if server.asn else 0
    return same_subnet, same_asn


def describe_server(server: Server, site=None) -> dict:
    load = getattr(server, "site_count", None)
    if load is None:
        load = server.sites.exclude(status="archived").count()
    here = site is not None and site.server_id == server.pk
    warnings = []
    if server.status != Server.Status.ACTIVE:
        warnings.append(f"not ready ({server.status})")
    if load - (1 if here else 0) >= server.capacity:
        warnings.append(f"full ({load}/{server.capacity})")
    same_subnet, same_asn = _network_sites(server, site.pk if site else None)
    if same_subnet:
        warnings.append(f"{same_subnet} other sites in the same /24 ({server.subnet24})")
    if same_asn:
        warnings.append(f"{same_asn} other sites in the same ASN ({server.asn})")
    return {
        "id": server.pk,
        "name": server.name,
        "provider": server.provider.name,
        "status": server.status,
        "sites": load,
        "capacity": server.capacity,
        "subnet24": server.subnet24,
        "asn": server.asn,
        "tunnel": server.uses_tunnel,
        "tunnel_provider": server.tunnel_provider_id,
        "warnings": warnings,
    }


def recommend_server(site) -> tuple[Server | None, str]:
    """(server, why). None means a new VPS will be ordered, or nothing can host it (the reason says which)."""
    from .services import PlacementError, provider_for_new_server

    if site.server_id:
        if site.current_release:
            return site.server, "deployed here; use Change server to move it"
        return site.server, "set for this site"
    best = Server.objects.with_free_capacity().order_by("site_count", "created_at").first()
    if best is not None:
        return best, f"least loaded active server with room ({best.site_count}/{best.capacity} sites)"
    try:
        provider = provider_for_new_server()
    except PlacementError:
        return None, "no server has room and no provider may order one: add a server"
    return None, f"no server has room: a new VPS will be ordered at {provider.name} (cheapest allowed)"


def _least_used_dns() -> DnsProvider | None:
    providers = DnsProvider.objects.filter(is_active=True).annotate(n=Count("domain")).order_by("n")
    return next((p for p in providers if p.max_zones is None or p.n < p.max_zones), None)


def recommend_dns(site, server: Server | None = None) -> tuple[DnsProvider | None, str, bool]:
    """(provider, why, locked). Locked once the zone exists: moving DNS is a job of its own."""
    domain = site.domain
    if domain.dns_zone_id:
        return domain.dns_provider, "the zone exists here; use Change provider on the DNS card to move it", True
    if domain.dns_provider_id:
        return domain.dns_provider, "set for this domain", False
    server = server if server is not None else recommend_server(site)[0]
    if server is not None and server.uses_tunnel and server.tunnel_provider_id:
        return server.tunnel_provider, f"{server.name} serves through a tunnel in this Cloudflare account", False
    provider = _least_used_dns()
    if provider is None:
        return None, "no active DNS provider with free zones", False
    return provider, "active DNS provider with the fewest zones", False


def tunnel_conflict(server: Server | None, dns: DnsProvider | None) -> str:
    if server is not None and server.uses_tunnel and dns is not None and dns.pk != server.tunnel_provider_id:
        return (f"{server.name} serves through a Cloudflare Tunnel of '{server.tunnel_provider}': "
                f"the domain's DNS must be there too")  # fmt: skip
    return ""


def placement(site) -> dict:
    server, server_why = recommend_server(site)
    dns, dns_why, dns_locked = recommend_dns(site, server)
    servers = (
        Server.objects.exclude(status=Server.Status.DELETED)
        .select_related("provider", "tunnel_provider")
        .with_load()
        .order_by("name")
    )
    dns_options = DnsProvider.objects.filter(is_active=True).annotate(
        n=Count("domain", filter=~Q(domain__dns_zone_id=""))
    )  # fmt: skip
    return {
        "deployed": bool(site.current_release),
        "server": {
            "manual": bool(site.server_id),
            "id": server.pk if server else None,
            "name": server.name if server else None,
            "reason": server_why,
            "options": [describe_server(s, site) for s in servers],
        },
        "dns": {
            "manual": bool(site.domain.dns_provider_id),
            "locked": dns_locked,
            "id": dns.pk if dns else None,
            "name": str(dns) if dns else None,
            "reason": dns_why,
            "options": [
                {"id": p.pk, "name": p.name, "api_type": p.api_type, "zones": p.n, "max_zones": p.max_zones}
                for p in dns_options
            ],  # fmt: skip
        },
        "conflict": tunnel_conflict(server, dns),
    }
