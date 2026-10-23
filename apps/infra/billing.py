"""What the hosting accounts charge, read from their APIs: month-to-date, balance, each server's plan price.

Only reads. Own servers have no API: their monthly cost is entered by hand on the Servers page.
"""

import logging
from decimal import Decimal

from django.utils import timezone

from apps.core.http import ProviderError
from apps.core.models import AuditLog
from apps.core.ratelimit import RateLimited
from apps.notifications.events import emit, resolve

from .models import HostingProvider, Server

log = logging.getLogger(__name__)


def sync_provider(provider: HostingProvider) -> dict:
    result = {"synced_at": timezone.now().isoformat(), "ok": False}
    adapter = provider.adapter()
    try:
        result.update(adapter.billing())
        repriced = []
        servers = provider.servers.exclude(status=Server.Status.DELETED).exclude(provider_server_id="")
        for server in servers:
            cost = adapter.server_monthly_cost(server.provider_server_id)
            if cost is not None and cost != server.monthly_cost:
                repriced.append({"server": server.name, "old": str(server.monthly_cost), "new": str(cost)})
                server.monthly_cost = cost
                server.save(update_fields=["monthly_cost", "updated_at"])
        result.update(ok=True, repriced=repriced)
        if repriced:
            AuditLog.record(AuditLog.Kind.CONFIG, provider, action="servers_repriced", servers=repriced)
    except NotImplementedError as exc:
        result.update(error=str(exc), unsupported=True)
    except (ProviderError, RateLimited, KeyError) as exc:
        result["error"] = (f"missing credential {exc}" if isinstance(exc, KeyError) else str(exc))[:500]
    except Exception as exc:  # noqa: BLE001 - network errors etc. belong in the result
        log.exception("billing sync of %s failed", provider)
        result["error"] = f"{type(exc).__name__}: {exc}"[:500]
    provider.billing = result
    provider.save(update_fields=["billing", "updated_at"])
    if result["ok"]:
        resolve("billing.sync_failed", obj=provider)
    elif not result.get("unsupported"):
        emit("billing.sync_failed", obj=provider, title=f"Billing sync failed: {provider.name}",
             message=result.get("error", ""))  # fmt: skip
    return result


def sync_all() -> dict:
    providers = HostingProvider.objects.filter(is_active=True).exclude(api_type=HostingProvider.ApiType.MANUAL)
    return {p.name: sync_provider(p) for p in providers}


def month_to_date_total() -> Decimal | None:
    """Sum over the accounts that reported one (None if none did)."""
    values = [Decimal(p.billing["month_to_date"]) for p in HostingProvider.objects.filter(is_active=True)
              if p.billing.get("ok") and p.billing.get("month_to_date") is not None]  # fmt: skip
    return sum(values, Decimal("0")) if values else None
