"""Work the web app hands to the provisioning worker, which holds the admin key (see apps.core.remote)."""

from celery import shared_task
from django.contrib.auth import get_user_model

from apps.core.remote import remote_task

from .files import errors as file_errors
from .services import ServerInUse


@remote_task()
def probe_connection(host: str, port: int, user: str, port_checked: bool) -> list:
    from .connect import probe_checks

    return probe_checks(host, port, user, port_checked=port_checked)


@remote_task()
def audit_server(server_id: int) -> dict:
    from .models import Server
    from .security import audit

    return audit(Server.objects.select_related("provider").get(pk=server_id))


@shared_task
def audit_servers() -> dict:
    """Daily, on the provisioning worker (it holds the admin key): every active server audited again, so a server
    whose protection drifted (a changed config, an update) is noticed and alerted on."""
    from .models import HostingProvider, Server
    from .security import audit_many

    servers = (
        Server.objects.select_related("provider")
        .filter(status=Server.Status.ACTIVE)
        .exclude(provider__api_type=HostingProvider.ApiType.FAKE)
    )
    results = audit_many(servers)
    return {"audited": len(results), "failing": sum(1 for r in results.values() if not r["ok"])}


@shared_task(acks_late=True)
def audit_these(server_ids: list[int]) -> dict:
    """Audit all (the Servers page): these servers in the background on the provisioning worker, several at once;
    the page follows each server's security.checked_at."""
    from .models import Server
    from .security import audit_many

    results = audit_many(Server.objects.select_related("provider").filter(pk__in=server_ids))
    return {"audited": len(results), "failing": sum(1 for r in results.values() if not r["ok"])}


@shared_task(acks_late=True)
def collect_resources(server_ids: list[int]) -> int:
    """Resource snapshots of these servers, in the background on the provisioning worker (it holds the admin
    key); the Servers page follows each server's resources.collected_at."""
    from .models import Server
    from .resources import collect_many

    return len(collect_many(Server.objects.select_related("provider").filter(pk__in=server_ids)))


@remote_task(*file_errors.ALL)
def file_op(server_id: int, user_id: int, op: str, params: dict) -> dict:
    """A file manager operation (apps.infra.files) on the deploy worker, which holds the deploy key."""
    from .files.ops import run

    return run(server_id, user_id, op, params)


@remote_task(ServerInUse)
def remove_server(server_id: int, user_id: int) -> dict:
    from .models import Server
    from .services import remove_server

    user = get_user_model().objects.filter(pk=user_id).first()
    return remove_server(Server.objects.select_related("provider", "tunnel_provider").get(pk=server_id), user)


@shared_task
def sync_hosting_billing() -> dict:
    """Daily: month-to-date charges and plan prices from the hosting accounts that have an API."""
    from .billing import sync_all

    return {name: r.get("ok") for name, r in sync_all().items()}
