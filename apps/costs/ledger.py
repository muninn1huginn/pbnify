"""One row per server, domain and proxy: what is committed to (recurring bills), as the Costs tabs list it."""

from collections import defaultdict
from datetime import date
from decimal import Decimal

from django.db.models import Count
from django.utils import timezone

from apps.domains.adapters import ADAPTERS
from apps.domains.models import Domain
from apps.domains.sync import yearly
from apps.infra.models import HostingProvider, Server
from apps.sites.models import Site

BILLING_APIS = (HostingProvider.ApiType.VULTR, HostingProvider.ApiType.DIGITALOCEAN)
CENT = Decimal("0.01")


def money(value) -> str | None:
    return None if value is None else str(Decimal(value).quantize(CENT))


def server_rows() -> list[dict]:
    servers = list(Server.objects.exclude(status=Server.Status.DELETED).select_related("provider").with_load()
                   .order_by("name"))  # fmt: skip
    projects: dict[int, list[dict]] = defaultdict(list)
    for r in (Site.objects.exclude(status=Site.Status.ARCHIVED).filter(server__in=servers)
              .values("server_id", "domain__project_id", "domain__project__name").annotate(n=Count("id"))
              .order_by("server_id", "-n")):  # fmt: skip
        projects[r["server_id"]].append({"id": r["domain__project_id"], "name": r["domain__project__name"] or "—",
                                         "sites": r["n"]})  # fmt: skip
    live = dict(Site.objects.filter(status=Site.Status.LIVE, server__in=servers).values("server_id")
                .annotate(n=Count("id")).values_list("server_id", "n"))  # fmt: skip
    rows = []
    for s in servers:
        cost = s.monthly_cost or Decimal("0")
        from_api = s.provider.api_type in BILLING_APIS and bool(s.provider_server_id)
        res = s.resources or {}
        rows.append({
            "id": s.pk, "name": s.name, "provider": s.provider.name, "provider_id": s.provider_id,
            "provider_type": s.provider.api_type, "status": s.status, "region": s.region, "ipv4": s.ipv4,
            "ssh_host": s.ssh_host, "asn": s.asn, "ingress": s.ingress,
            "capacity": s.capacity, "sites": s.site_count, "live_sites": live.get(s.pk, 0),
            "utilization_pct": round(100 * s.site_count / s.capacity, 1) if s.capacity else None,
            "monthly_cost": money(cost), "cost_source": "provider API" if from_api else "entered by hand",
            "cost_per_site": money(cost / s.site_count) if s.site_count else None,
            "idle": s.site_count == 0, "unpriced": cost == 0 and not s.provider.is_fake,
            "projects": projects.get(s.pk, []),
            "disk_pct": (res.get("disk") or {}).get("pct"), "ram_pct": (res.get("memory") or {}).get("pct"),
            "resources_at": res.get("collected_at"),
            "paid_until": s.paid_until, "created_at": s.created_at,
        })  # fmt: skip
    return rows


def domain_rows(today: date | None = None) -> list[dict]:
    today = today or timezone.localdate()
    rows = []
    # Only what a row shows: a few thousand domains with every column (JSON included) cost more than the page.
    fields = ("name", "status", "source", "project__name", "registrar__name", "site__status", "site__server__name",
              "expires_at", "auto_renew", "renewal_price", "renewal_years", "purchase_price", "purchased_at",
              "registrar_synced_at", "registrar__api_type", "health")  # fmt: skip
    for d in Domain.objects.select_related("registrar", "project", "site__server").only(*fields).order_by("name"):
        site = getattr(d, "site", None)
        per_year = yearly(d)
        registered, days_left = d.registered, d.days_left(today)
        rows.append({
            "id": d.pk, "name": d.name, "status": d.status, "source": d.source, "registered": registered,
            "project_id": d.project_id, "project": d.project.name if d.project else None,
            "registrar_id": d.registrar_id, "registrar": d.registrar.name if d.registrar else None,
            "site_id": site.pk if site else None, "site_status": site.status if site else None,
            "server": site.server.name if site and site.server else None,
            "expires_at": d.expires_at, "days_left": days_left, "auto_renew": d.auto_renew,
            "renewal_price": money(d.renewal_price), "renewal_years": d.renewal_years,
            "yearly_cost": money(per_year),
            "price_source": "registrar" if d.renewal_price is not None else "purchase" if d.purchase_price else None,
            "purchase_price": money(d.purchase_price), "purchased_at": d.purchased_at,
            "synced_at": d.registrar_synced_at,
            "lapsing": d.lapsing(today),
            **_health(d),
        })  # fmt: skip
    return rows


def proxy_rows() -> list[dict]:
    """Egress proxies: a monthly bill each, shared by the whole platform (no project carries it)."""
    from apps.infra.models import EgressProxy

    return [{"id": p.pk, "name": p.name, "api_type": p.api_type, "is_active": p.is_active, "purposes": p.purposes,
             "monthly_cost": money(p.monthly_cost), "unpriced": p.is_active and not p.monthly_cost}
            for p in EgressProxy.objects.order_by("name")]  # fmt: skip


def _health(d: Domain) -> dict:
    """The registry check (apps.domains.health) and what the registrar's API lets Costs do with the domain."""
    h = d.health or {}
    adapter = ADAPTERS.get(d.registrar.api_type) if d.registrar_id else None
    return {"health": h.get("state"), "health_problems": h.get("problems", []),
            "health_checked_at": h.get("checked_at"), "registry_statuses": h.get("statuses", []),
            "can_renew": bool(adapter and adapter.can_renew and d.registered),
            "can_set_auto_renew": bool(adapter and adapter.can_set_auto_renew and d.registered)}  # fmt: skip


def renewal_cost(row: dict) -> Decimal | None:
    """What the next renewal costs: the registrar's price for its period, else the purchase price."""
    value = row["renewal_price"] or row["purchase_price"]
    return Decimal(value) if value is not None else None
