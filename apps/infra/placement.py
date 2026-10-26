"""Where a site will go and which DNS it will use — with the reason, so the choice is never a black box.

The launch pipeline uses the same functions, so what the operator sees before launch is what happens.
A server or DNS provider set by hand is kept; 'auto' means the rules below.
"""

from dataclasses import dataclass

from django.db.models import Count, Q

from apps.dns.models import DnsProvider

from .models import HostingProvider, PlacementPolicy, Server

# How much sharing each footprint costs when servers are compared (a shared /24 is the strongest signal).
# Sharing the server itself is the strongest (it also tells servers apart that have no public IP of their own,
# like tunnel servers), then the /24 and, for a tunnel server, its DNS account (the NS pair every domain of that
# Cloudflare account shows, public to anyone), the ASN and the provider.
WEIGHTS = {"server": 4, "subnet24": 3, "dns": 3, "asn": 2, "provider": 1}


@dataclass
class Footprint:
    """Other network sites that would share this server's /24, ASN and provider."""

    server: int = 0
    subnet24: int = 0
    asn: int = 0
    provider: int = 0
    dns: int = 0  # a tunnel server's: the sites on the DNS account (NS pair) its tunnel ties a domain to

    @property
    def penalty(self) -> int:
        return sum(WEIGHTS[k] * getattr(self, k) for k in WEIGHTS)

    def text(self) -> str:
        text = (f"{self.server} network sites on it; shares its /24 with {self.subnet24}, ASN with {self.asn}, "
                f"provider with {self.provider}")  # fmt: skip
        return text + (f", its DNS account's NS pair with {self.dns}" if self.dns else "")


def _others(exclude_site_id=None):
    from apps.sites.models import Site

    qs = Site.objects.exclude(status="archived").exclude(server=None)
    return qs.exclude(pk=exclude_site_id) if exclude_site_id else qs


def dns_sites(exclude_site_id=None) -> dict[int, int]:
    """Network sites on each DNS account (whatever their server): the domains that show its NS pair."""
    from apps.sites.models import Site

    qs = Site.objects.exclude(status="archived").exclude(domain__dns_provider=None)
    if exclude_site_id:
        qs = qs.exclude(pk=exclude_site_id)
    return {
        r["domain__dns_provider"]: r["n"] for r in qs.values("domain__dns_provider").annotate(n=Count("pk")).order_by()
    }


def ns_pairs() -> dict[int, str]:
    """The NS pair each DNS account gives its zones, as its domains show it ("" before its first zone)."""
    from collections import Counter

    from apps.domains.models import Domain

    seen: dict[int, Counter] = {}
    for provider_id, nameservers in (
        Domain.objects.exclude(dns_provider=None).exclude(dns_zone_id="").values_list("dns_provider", "nameservers")
    ):
        if nameservers:
            seen.setdefault(provider_id, Counter())[" + ".join(sorted(nameservers))] += 1
    return {pid: c.most_common(1)[0][0] for pid, c in seen.items()}


def footprint(server: Server, exclude_site_id=None) -> Footprint:
    return footprints(exclude_site_id)(server)


def footprints(exclude_site_id=None):
    """footprint() for any number of servers from four grouped counts, not four counts a server: the Placement
    card of a network of 400 servers asked 1 600 of them (1.6 s)."""
    others = _others(exclude_site_id)

    def by(field):
        return {row[field]: row["n"] for row in others.values(field).annotate(n=Count("pk")).order_by()}

    on_server, in_subnet, in_asn, at_provider = (
        by("server"),
        by("server__subnet24"),
        by("server__asn"),
        by("server__provider"),
    )
    on_dns = dns_sites(exclude_site_id)

    def of(server: Server) -> Footprint:
        return Footprint(
            server=on_server.get(server.pk, 0),
            subnet24=in_subnet.get(server.subnet24, 0) if server.subnet24 else 0,
            asn=in_asn.get(server.asn, 0) if server.asn else 0,
            provider=at_provider.get(server.provider_id, 0),
            dns=on_dns.get(server.tunnel_provider_id, 0) if server.uses_tunnel and server.tunnel_provider_id else 0,
        )

    return of


def broken_rules(fp: Footprint, policy: PlacementPolicy, server: Server) -> list[str]:
    """Rules this placement would break (counting the new site itself)."""
    out = []
    cap = policy.max_sites_per_subnet24
    if cap is not None and server.subnet24 and fp.subnet24 + 1 > cap:
        out.append(f"more than {policy.max_sites_per_subnet24} sites in {server.subnet24}")
    if policy.max_sites_per_asn is not None and server.asn and fp.asn + 1 > policy.max_sites_per_asn:
        out.append(f"more than {policy.max_sites_per_asn} sites in {server.asn}")
    if policy.max_sites_per_provider is not None and fp.provider + 1 > policy.max_sites_per_provider:
        out.append(f"more than {policy.max_sites_per_provider} sites at {server.provider.name}")
    cap = policy.max_sites_per_dns_account
    if cap is not None and server.uses_tunnel and server.tunnel_provider_id and fp.dns + 1 > cap:
        out.append(f"more than {cap} sites on the DNS account '{server.tunnel_provider}' its tunnel ties them to "
                   f"(one NS pair)")  # fmt: skip
    return out


def describe_server(
    server: Server, site=None, policy: PlacementPolicy | None = None, fp: Footprint | None = None
) -> dict:
    policy = policy or PlacementPolicy.current()
    load = getattr(server, "site_count", None)
    if load is None:
        load = server.sites.exclude(status="archived").count()
    here = site is not None and site.server_id == server.pk
    fp = fp or footprint(server, site.pk if site else None)
    warnings = []
    if server.status != Server.Status.ACTIVE:
        warnings.append(f"not ready ({server.status})")
    if load - (1 if here else 0) >= server.capacity:
        warnings.append(f"full ({load}/{server.capacity})")
    warnings += [f"breaks the rule: {r}" for r in broken_rules(fp, policy, server)]
    if fp.subnet24:
        warnings.append(f"{fp.subnet24} other sites in the same /24 ({server.subnet24})")
    if fp.asn:
        warnings.append(f"{fp.asn} other sites in the same ASN ({server.asn})")
    if fp.dns:
        warnings.append(f"{fp.dns} other sites on its tunnel's DNS account (the same NS pair)")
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
        "footprint_penalty": fp.penalty,
        "warnings": warnings,
    }


def rank_servers(
    site, policy: PlacementPolicy, *, exclude=(), extra_load: dict[int, int] | None = None, dns=None
) -> list[tuple]:
    """Active servers with room, best first: (breaks a rule, footprint penalty, load, created, server, footprint).
    exclude: servers that may not take the site; extra_load: sites already on their way to a server (not yet on
    it); dns: only servers this DNS account can point at (a tunnel serves only its own account's domains)."""
    extra_load = extra_load or {}
    ranked = []
    footprint_of = footprints(site.pk)
    for server in (
        Server.objects.with_free_capacity().select_related("provider", "tunnel_provider").exclude(pk__in=list(exclude))
    ):
        load = server.site_count + extra_load.get(server.pk, 0)
        if load >= server.capacity or (dns is not None and tunnel_conflict(server, dns)):
            continue
        fp = footprint_of(server)
        ranked.append((bool(broken_rules(fp, policy, server)), fp.penalty, load / server.capacity, server.created_at,
                       server, fp))  # fmt: skip
    ranked.sort(key=lambda r: r[:4])
    return ranked


@dataclass
class Choice:
    server: Server | None
    provider: HostingProvider | None  # set when a new VPS is to be ordered there
    why: str


def choose(site, policy: PlacementPolicy | None = None) -> Choice:
    """The automatic choice: among active servers with room, those that break no rule, then the smallest
    shared footprint, then the lightest load. Failing that, a new VPS at the allowed provider that adds the
    least footprint (then the cheapest). A hand-picked or deployed server always wins."""
    from .services import PlacementError, provider_for_new_server

    policy = policy or PlacementPolicy.current()
    if site.server_id:
        why = "deployed here; use Change server to move it" if site.current_release else "set for this site"
        return Choice(site.server, None, why)
    ranked = rank_servers(site, policy)
    if ranked and not ranked[0][0]:
        server, fp = ranked[0][4], ranked[0][5]
        return Choice(server, None, f"smallest footprint among servers with room: {fp.text()}; "
                                    f"{server.site_count}/{server.capacity} sites")  # fmt: skip
    blocked = f"every server with room breaks a rule ({', '.join(broken_rules(ranked[0][5], policy, ranked[0][4]))})" \
        if ranked else "no server has room"  # fmt: skip
    providers = []
    for provider in HostingProvider.objects.filter(is_active=True, auto_provision=True).exclude(
        api_type=HostingProvider.ApiType.MANUAL
    ):
        on_it = _others(site.pk).filter(server__provider=provider).count()
        if policy.max_sites_per_provider is None or on_it + 1 <= policy.max_sites_per_provider:
            providers.append((on_it, provider.monthly_cost, provider.pk, provider))
    if providers:
        on_it, _, _, provider = min(providers)
        return Choice(None, provider, f"{blocked}: a new VPS will be ordered at {provider.name} "
                                      f"({on_it} network sites there)")  # fmt: skip
    try:
        provider_for_new_server()
    except PlacementError:
        return Choice(None, None, f"{blocked}, and no provider may order a server: add one")
    return Choice(None, None, f"{blocked}, and every provider allowed to order servers is at its limit")


def recommend_server(site) -> tuple[Server | None, str]:
    """(server, why). None means a new VPS will be ordered, or nothing can host it (the reason says which)."""
    c = choose(site)
    return c.server, c.why


def _dns_pool() -> list[DnsProvider]:
    """Active DNS accounts with room for another zone; the fake one only when there is nothing real."""
    providers = DnsProvider.objects.filter(is_active=True).annotate(n=Count("domain")).order_by("pk")
    pool = [p for p in providers if p.max_zones is None or p.n < p.max_zones]
    real = [p for p in pool if p.api_type != "fake"]
    return real or pool


def _least_used_dns(site, policy: PlacementPolicy) -> tuple[DnsProvider | None, int, int]:
    """(account, accounts in the pool, its network sites): the account with the fewest network sites under the
    limit; among equals one picked at random, the same every time for this domain (the Placement card and the
    launch agree). None when every account is at the limit."""
    import random

    pool, load, cap = _dns_pool(), dns_sites(site.pk), policy.max_sites_per_dns_account
    allowed = [p for p in pool if cap is None or load.get(p.pk, 0) + 1 <= cap]
    if not allowed:
        return None, len(pool), 0
    best = min(allowed, key=lambda p: (load.get(p.pk, 0), random.Random(f"{site.domain.name}:{p.pk}").random()))
    return best, len(pool), load.get(best.pk, 0)


def _ns(provider: DnsProvider) -> str:
    pair = ns_pairs().get(provider.pk)
    return f", NS {pair}" if pair else ""


def recommend_dns(site, server: Server | None = None) -> tuple[DnsProvider | None, str, bool]:
    """(provider, why, locked). Locked once the zone exists: moving DNS is a job of its own."""
    domain = site.domain
    if domain.dns_zone_id:
        return domain.dns_provider, "the zone exists here; use Change provider on the DNS card to move it", True
    if domain.dns_provider_id:
        return domain.dns_provider, "set for this domain", False
    policy = PlacementPolicy.current()
    server = server if server is not None else recommend_server(site)[0]
    if server is not None and server.uses_tunnel and server.tunnel_provider_id:
        provider = server.tunnel_provider
        n, cap = dns_sites(site.pk).get(provider.pk, 0), policy.max_sites_per_dns_account
        why = f"{server.name} serves through a tunnel in this Cloudflare account ({n} network sites{_ns(provider)})"
        if cap is not None and n + 1 > cap:
            why += f"; breaks the rule: more than {cap} sites on one DNS account"
        return provider, why, False
    provider, pool, n = _least_used_dns(site, policy)
    if provider is None:
        if pool and policy.max_sites_per_dns_account is not None:
            return None, (f"every DNS account already has {policy.max_sites_per_dns_account} network sites (the limit "
                          "per NS pair): add a DNS account in Providers → DNS, or raise the limit"), False  # fmt: skip
        return None, "no active DNS provider with free zones", False
    if pool == 1:
        return provider, f"the only DNS account with room ({n} network sites{_ns(provider)})", False
    return provider, f"the least used of {pool} DNS accounts ({n} network sites{_ns(provider)})", False


def tunnel_conflict(server: Server | None, dns: DnsProvider | None) -> str:
    if server is not None and server.uses_tunnel and dns is not None and dns.pk != server.tunnel_provider_id:
        return (f"{server.name} serves through a Cloudflare Tunnel of '{server.tunnel_provider}': "
                f"the domain's DNS must be there too")  # fmt: skip
    return ""


def placement(site) -> dict:
    policy = PlacementPolicy.current()
    server, server_why = recommend_server(site)
    dns, dns_why, dns_locked = recommend_dns(site, server)
    servers = (
        Server.objects.exclude(status=Server.Status.DELETED)
        .select_related("provider", "tunnel_provider")
        .with_load()
        .order_by("name")
    )
    footprint_of = footprints(site.pk)
    dns_options = DnsProvider.objects.filter(is_active=True).annotate(
        n=Count("domain", filter=~Q(domain__dns_zone_id=""))
    )  # fmt: skip
    on_dns, pairs = dns_sites(site.pk), ns_pairs()
    return {
        "deployed": bool(site.current_release),
        "server": {
            "manual": bool(site.server_id),
            "id": server.pk if server else None,
            "name": server.name if server else None,
            "reason": server_why,
            "options": [describe_server(s, site, policy, footprint_of(s)) for s in servers],
        },
        "dns": {
            "manual": bool(site.domain.dns_provider_id),
            "locked": dns_locked,
            "id": dns.pk if dns else None,
            "name": str(dns) if dns else None,
            "reason": dns_why,
            "sites": on_dns.get(dns.pk, 0) if dns else 0,
            "nameservers": pairs.get(dns.pk, "") if dns else "",
            "options": [
                {
                    "id": p.pk,
                    "name": p.name,
                    "api_type": p.api_type,
                    "zones": p.n,
                    "max_zones": p.max_zones,
                    "sites": on_dns.get(p.pk, 0),
                    "nameservers": pairs.get(p.pk, ""),
                }
                for p in dns_options
            ],  # fmt: skip
        },
        "conflict": tunnel_conflict(server, dns),
    }
