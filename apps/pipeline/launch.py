"""launch_site pipeline: approved domain + BrandProfile -> live HTTPS site.

Every step checks the current state first, so re-running a step (after a crash or "retry step")
never buys a domain twice, never creates a second server, and never duplicates DNS records.
"""

from decimal import Decimal

from django.utils import timezone

from apps.aigen.services import approved_release, has_generator
from apps.core.jobs import StepContext, StepRetry, register_pipeline
from apps.core.models import AuditLog
from apps.core.paid import ensure_paid_allowed
from apps.costs.charges import charge, ensure_budget
from apps.deploy import services as deploy
from apps.dns.adapters import DnsError
from apps.dns.models import DnsRecord
from apps.domains.models import Domain
from apps.infra import services as infra
from apps.infra.services import place_site
from apps.notifications.events import emit
from apps.projects.access import is_admin
from apps.sites.models import BrandProfile, Site

HEALTH_MAX_ATTEMPTS = 60  # ~1 h at 60 s: NS changes at the registrar and certificate issuance take time


def _site(ctx: StepContext) -> Site:
    return Site.objects.select_related("domain", "server__provider", "brand").get(pk=ctx.job.object_id)


def build_blocker(site: Site) -> str | None:
    """Why a release cannot be built (a launch or a redeploy): a migration's build or an AI site's release not
    approved, an hreflang copy's main site not deployed. None otherwise."""
    if site.kind == Site.Kind.HREFLANG:
        from apps.sites.hreflang import build_blocker as copy_blocker

        return copy_blocker(site)
    if site.kind == Site.Kind.MIGRATED:
        job = getattr(site, "migration", None)
        if job is None or not job.artifact_hash:
            return "The migration has no build yet: import the site on the Migration tab first"
        if not job.approved_hash:
            return (
                "The migration's build is not approved: an admin approves it on the Migration tab (Review and approve)"
            )
    elif site.kind != Site.Kind.WAYBACK and has_generator(site) and approved_release(site) is None:
        return "The AI site has no approved release: approve one in the AI Generator first"
    return None


def launch_blocker(site: Site) -> str | None:
    """Why the site's content is not ready to go live (its kind's approval), or None. Asked before a launch job is
    made, so a site that cannot launch says so at once instead of a job failing; `validate` asks it again."""
    if site.kind == Site.Kind.WAYBACK:
        from apps.wayback.models import WaybackSnapshotPlan

        try:
            plan = site.wayback_plan
        except WaybackSnapshotPlan.DoesNotExist:
            return "No restore plan — run wayback_restore first"
        if not plan.quality_ok:
            return "Restored site has not passed quality review (manual review required)"
    elif blocker := build_blocker(site):
        return blocker
    elif site.kind not in (Site.Kind.MIGRATED, Site.Kind.HREFLANG) and not has_generator(site):
        try:
            brand = site.brand
        except BrandProfile.DoesNotExist:
            return "No BrandProfile — create the brand profile first"
        missing = [f for f in ("brand_name", "cosmetic_niche", "market", "locale") if not getattr(brand, f)]
        if missing:
            return f"BrandProfile: missing {', '.join(missing)}"
        if brand.approval_status != BrandProfile.Approval.APPROVED:
            return "BrandProfile is not approved by an operator"
    return None


def validate(ctx):
    site = _site(ctx)
    domain = site.domain
    if blocker := launch_blocker(site):
        raise ValueError(blocker)
    if domain.registrar_id is None:
        raise ValueError("Domain has no registrar")
    if domain.source != Domain.Source.OWNED and domain.status in (Domain.Status.CANDIDATE, Domain.Status.CHECKED):
        # The registrar is the authority: a domain already in the account is ours and is never bought.
        info = domain.registrar.adapter().get_info(domain.name)
        if not info.owned:
            raise ValueError(f"{domain.name} is not in the {domain.registrar} account and not approved for purchase")
        domain.status = Domain.Status.PURCHASED
        domain.expires_at = info.expires_at or domain.expires_at
        domain.nameservers = info.nameservers or domain.nameservers
        domain.save()
        ctx.log(f"{domain.name} is in the {domain.registrar} account: no purchase needed")
    return {"domain": domain.name, "kind": site.kind}


def register_domain(ctx):
    domain = _site(ctx).domain
    if domain.source == Domain.Source.OWNED or domain.status != Domain.Status.APPROVED:
        if domain.status in (Domain.Status.CANDIDATE, Domain.Status.CHECKED, Domain.Status.APPROVED):
            domain.status = Domain.Status.PURCHASED
            domain.save(update_fields=["status", "updated_at"])
        return {"skipped": "domain already owned"}
    if not domain.purchase_approved_at or domain.purchase_price is None:
        raise ValueError("Purchase not approved by an operator (purchase_approved_at / purchase_price)")
    registrar = domain.registrar
    ensure_paid_allowed(registrar, f"Purchase of {domain.name}")
    adapter = registrar.adapter()
    info = adapter.get_info(domain.name)
    if not info.owned:
        ensure_budget("domains", domain.purchase_price)
        info = adapter.register(domain.name, privacy=domain.whois_privacy, max_price=domain.purchase_price)
    # Logged even when the purchase happened in a crashed earlier attempt, but only once.
    already_logged = AuditLog.objects.filter(
        kind=AuditLog.Kind.PURCHASE, content_type__model="domain", object_id=str(domain.pk)
    ).exists()
    if not already_logged:
        AuditLog.record(
            AuditLog.Kind.PURCHASE,
            domain,
            actor=domain.purchase_approved_by,
            amount=domain.purchase_price,
            bucket="domains",
            registrar=registrar.name,
            job=ctx.job.pk,
        )
    charge("domains", "purchase", domain.purchase_price, ref=f"domain:{domain.pk}:purchase", domain=domain,
           registrar=registrar.name)  # fmt: skip
    domain.status = Domain.Status.PURCHASED
    domain.purchased_at = domain.purchased_at or timezone.localdate()
    domain.expires_at = info.expires_at or domain.expires_at
    domain.save()
    ctx.log(f"domain {domain.name} registered")
    if not already_logged:
        emit("domains.purchased", obj=domain, title=f"Domain purchased: {domain.name}",
             message=f"{registrar.name}, {domain.purchase_price} USD", metadata={"job": ctx.job.pk})  # fmt: skip
    return {"purchase_logged_now": not already_logged}


def setup_dns_zone(ctx):
    from apps.infra.placement import recommend_dns

    site = _site(ctx)
    domain = site.domain
    provider, why, _ = recommend_dns(site)  # the hand-picked one, else the server's tunnel account, else least used
    if provider is None:
        raise ValueError(why)
    ctx.log(f"DNS: {provider} — {why}")
    adapter = provider.adapter()
    zone = adapter.ensure_zone(domain.name)
    try:
        settings_applied = adapter.harden_zone(zone.zone_id)
    except DnsError as exc:  # a nice-to-have: the site works without it, so the launch goes on
        settings_applied = {"warning": f"zone settings not changed: {exc}"[:300]}
        ctx.log(settings_applied["warning"])
    domain.dns_provider = provider
    domain.dns_zone_id = zone.zone_id
    if zone.nameservers and sorted(domain.nameservers) != sorted(zone.nameservers):
        registrar = domain.registrar.adapter()
        if not domain.original_nameservers:  # so deleting everything can give the domain back as it was
            before = registrar.get_info(domain.name).nameservers or domain.nameservers
            domain.original_nameservers = [ns for ns in before if ns not in zone.nameservers]
        registrar.set_nameservers(domain.name, zone.nameservers)
        domain.nameservers = zone.nameservers
    domain.save()
    return {"provider": provider.name, "why": why, "zone_id": zone.zone_id, "nameservers": zone.nameservers,
            "zone_settings": settings_applied}  # fmt: skip


def assign_server(ctx):
    from apps.infra.placement import recommend_server

    site = _site(ctx)
    choice, why = recommend_server(site)
    user = ctx.job.started_by
    if choice is None and user is not None and not is_admin(user):
        # Ordering a VPS costs money: an operator's launch only uses servers that have room.
        raise ValueError(f"No server has room for the site ({why}). Ask an admin to add or order a server.")
    server = place_site(site, user=user)
    ctx.log(f"server: {server.name} — {why}")
    return {"server": server.name, "ipv4": server.ipv4, "why": why}


PREPARE_MAX_ATTEMPTS = 40  # ~20 minutes at 30 s: VPS boot + first SSH can take a while


def _prepare(ctx, server):
    try:
        return infra.prepare_server(server)
    except infra.ServerNotReady as exc:
        if ctx.step.attempts < PREPARE_MAX_ATTEMPTS:
            raise StepRetry(str(exc), countdown=30) from exc
        raise RuntimeError(f"server did not become ready: {exc}") from exc


def prepare_server(ctx):
    site = _site(ctx)
    output = _prepare(ctx, site.server)
    return {"server": site.server.name, "ipv4": site.server.ipv4, "ansible": output[-500:]}


def dns_records(ctx):
    """A/AAAA to the server's IP, or (Cloudflare Tunnel servers) a proxied CNAME to the tunnel.

    A name holds either a CNAME or addresses, so records of the other kind are removed first: this is
    what lets a site move between a direct and a tunnel server in both directions.
    """
    site = _site(ctx)
    domain, server = site.domain, site.server
    adapter = domain.dns_provider.adapter()
    names = [domain.name, f"www.{domain.name}"]
    if server.uses_tunnel:
        from apps.infra.tunnel import cname_target, sync_ingress

        if domain.dns_provider_id != server.tunnel_provider_id:
            raise ValueError(
                f"{server.name} serves sites through a Cloudflare Tunnel of '{server.tunnel_provider}': "
                f"{domain.name} must use that DNS provider (now '{domain.dns_provider}'); change DNS first"
            )
        wanted = [("CNAME", n, cname_target(server)) for n in names]
        proxied = True
    else:
        wanted = [("A", n, server.ipv4) for n in names] + (
            [("AAAA", n, server.ipv6) for n in names] if server.ipv6 else []
        )
        proxied = False
    keep = {t for t, _, _ in wanted}
    for name in names:
        adapter.clear_address_records(domain.dns_zone_id, name, keep)
        DnsRecord.objects.filter(domain=domain, name=name, record_type__in=["A", "AAAA", "CNAME"]).exclude(
            record_type__in=keep
        ).delete()
    for rtype, name, content in wanted:
        rid = adapter.upsert_record(domain.dns_zone_id, rtype, name, content, proxied=proxied)
        DnsRecord.objects.update_or_create(
            domain=domain, record_type=rtype, name=name, defaults={"content": content, "provider_record_id": rid}
        )
    if server.uses_tunnel:
        sync_ingress(server)
    domain.status = Domain.Status.CONFIGURED
    domain.save(update_fields=["status", "updated_at"])
    return {"records": [f"{n} {t} {c}" for t, n, c in wanted]}


def build_and_upload(ctx):
    site = _site(ctx)
    release = deploy.build_and_upload(site)
    site.status = Site.Status.CONTENT_READY
    site.save(update_fields=["status", "updated_at"])
    return {"release": release}


def activate(ctx):
    site = _site(ctx)
    release = ctx.output_of("build_and_upload")["release"]
    deploy.activate_release(site, release)
    site.status = Site.Status.DEPLOYED
    site.save(update_fields=["status", "updated_at"])
    return {"release": release, "path": site.remote_path}


def resolves_to(hostname: str, ip: str) -> tuple[bool, list[str]]:
    import socket

    try:
        addresses = sorted({ai[4][0] for ai in socket.getaddrinfo(hostname, 443, proto=socket.IPPROTO_TCP)})
    except socket.gaierror:
        return False, []
    return ip in addresses, addresses


def health(ctx):
    site = _site(ctx)
    if not site.server.provider.is_fake and not site.server.uses_tunnel:  # tunnel: resolves to Cloudflare
        ok, seen = resolves_to(site.domain.name, site.server.ipv4)
        if not ok:
            # Typical right after the NS switch: the registry still serves the old name servers.
            message = (
                f"DNS for {site.domain.name} does not point at {site.server.ipv4} yet (resolves to {seen or 'nothing'})"
            )
            if ctx.step.attempts < HEALTH_MAX_ATTEMPTS:
                raise StepRetry(message, countdown=60)
            raise RuntimeError(message)
    result = deploy.health_check(site)
    if not result["ok"]:
        if ctx.step.attempts < HEALTH_MAX_ATTEMPTS:
            raise StepRetry(f"health-check: {'; '.join(result['problems'])}", countdown=60)
        site.status = Site.Status.ERROR
        site.save(update_fields=["status", "updated_at"])
        raise RuntimeError(f"health check failed: {result['problems']}")
    site.status = Site.Status.LIVE
    site.went_live_at = site.went_live_at or timezone.now()
    site.save(update_fields=["status", "went_live_at", "updated_at"])
    Domain.objects.filter(pk=site.domain_id).update(status=Domain.Status.LIVE)
    return result


@register_pipeline("launch_site", not_resumed=("assign_server",))  # cut short, it may have ordered a VPS
def launch_site_steps():
    return [
        ("validate", validate),
        ("register_domain", register_domain),
        ("setup_dns_zone", setup_dns_zone),
        ("assign_server", assign_server),
        ("prepare_server", prepare_server),
        ("dns_records", dns_records),
        ("build_and_upload", build_and_upload),
        ("activate", activate),
        ("health_check", health),
    ]


def prepare_standalone_server(ctx):
    from apps.infra.models import Server

    server = Server.objects.get(pk=ctx.job.object_id)
    # Re-apply on an active server: the role is idempotent and brings it up to the current hardening.
    output = infra.provision_server(server) if server.status == Server.Status.ACTIVE else _prepare(ctx, server)
    return {"server": server.name, "ssh": server.ssh_address, "ansible": output[-1500:]}


@register_pipeline("prepare_server")
def prepare_server_steps():
    """Set up a server before any site lands on it (e.g. one added by hand)."""
    return [("prepare_server", prepare_standalone_server)]


@register_pipeline("redeploy_site")
def redeploy_steps():
    return [("build_and_upload", build_and_upload), ("activate", activate), ("health_check", health)]


def approve_purchase(domain: Domain, user, max_price: Decimal) -> None:
    domain.purchase_approved_by = user
    domain.purchase_approved_at = timezone.now()
    domain.purchase_price = max_price
    domain.status = Domain.Status.APPROVED
    domain.save()
    AuditLog.record(AuditLog.Kind.APPROVAL, domain, actor=user, amount=max_price, action="approve_purchase")
