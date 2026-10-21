"""Work the web app hands to the provisioning worker, which holds the admin key (see apps.core.remote)."""

from django.contrib.auth import get_user_model

from apps.core.remote import remote_task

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


@remote_task(ServerInUse)
def remove_server(server_id: int, user_id: int) -> dict:
    from .models import Server
    from .services import remove_server

    user = get_user_model().objects.filter(pk=user_id).first()
    return remove_server(Server.objects.select_related("provider", "tunnel_provider").get(pk=server_id), user)
