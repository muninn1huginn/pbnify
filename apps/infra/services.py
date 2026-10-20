"""Server lifecycle: placement, creation (paid, audited), provisioning via Ansible."""

import json
import subprocess
import tempfile
from pathlib import Path

from django.conf import settings
from django.db import transaction
from django.utils import timezone

from apps.core.models import AuditLog
from apps.core.paid import ensure_budget, ensure_paid_allowed

from .models import HostingProvider, Server


class PlacementError(Exception):
    pass


def pick_server(*, region: str | None = None, exclude_ids=()) -> Server | None:
    """Least-loaded active server with free capacity (locked to avoid racing placements)."""
    qs = Server.objects.with_free_capacity().exclude(pk__in=exclude_ids)
    if region:
        qs = qs.filter(region=region)
    candidate = qs.order_by("site_count", "created_at").first()
    if candidate is None:
        return None
    with transaction.atomic():
        locked = Server.objects.select_for_update().get(pk=candidate.pk)
        if locked.sites.exclude(status="archived").count() >= locked.capacity:
            return None
        return locked


def provider_for_new_server() -> HostingProvider:
    """Choose the provider with the fewest servers among those allowed to auto-provision."""
    from django.db.models import Count, Q

    provider = (
        HostingProvider.objects.filter(is_active=True, auto_provision=True)
        .annotate(n=Count("servers", filter=~Q(servers__status=Server.Status.DELETED)))
        .order_by("n", "monthly_cost")
        .first()
    )
    if provider is None:
        raise PlacementError("Немає вільних серверів і жоден провайдер не дозволяє автостворення")
    return provider


def create_server(provider: HostingProvider, *, user=None, region: str | None = None) -> Server:
    ensure_paid_allowed(provider, "Створення сервера")
    ensure_budget("servers", provider.monthly_cost)
    region = region or (provider.regions[0] if provider.regions else "")
    seq = Server.objects.filter(provider=provider).count() + 1
    name = f"node-{provider.api_type}-{region or 'x'}-{seq:04d}"
    # Reserve the row first so a crash after the API call can be reconciled by name.
    server = Server.objects.create(
        provider=provider,
        name=name,
        region=region,
        capacity=provider.default_capacity,
        monthly_cost=provider.monthly_cost,
        os=provider.default_image,
        status=Server.Status.CREATING,
    )
    info = provider.adapter().create_server(
        name,
        region=region,
        plan=provider.default_plan,
        image=provider.default_image,
        ssh_public_key=_deploy_public_key(),
    )
    server.provider_server_id = info.provider_server_id
    server.ipv4 = info.ipv4
    server.ipv6 = info.ipv6
    server.status = Server.Status.PROVISIONING
    server.save()
    AuditLog.record(
        AuditLog.Kind.SERVER_CREATE,
        server,
        actor=user,
        amount=provider.monthly_cost,
        bucket="servers",
        provider=provider.name,
        ip=info.ipv4,
    )
    return server


def _deploy_public_key() -> str:
    path = settings.DEPLOY_SSH_KEY_PATH
    pub = Path(f"{path}.pub") if path else None
    return pub.read_text().strip() if pub and pub.exists() else ""


def provision_server(server: Server) -> str:
    """Apply the site_node Ansible role. Idempotent by Ansible's nature."""
    if server.provider.is_fake:
        out = "fake provider: ansible skipped"
    else:
        out = run_ansible([server])
    server.status = Server.Status.ACTIVE
    server.provisioned_at = timezone.now()
    server.save(update_fields=["status", "provisioned_at", "updated_at"])
    return out


def run_ansible(servers: list[Server], playbook: str = "site_node.yml", extra_vars: dict | None = None) -> str:
    inventory = {
        "all": {
            "hosts": {s.name: {"ansible_host": s.ipv4, "ansible_user": "root"} for s in servers},
            "vars": {
                "deploy_user": settings.DEPLOY_SSH_USER,
                "sites_root": settings.DEPLOY_REMOTE_ROOT,
                "deploy_public_key": _deploy_public_key(),
                **(extra_vars or {}),
            },
        }
    }
    with tempfile.NamedTemporaryFile("w", suffix=".json", delete=False) as inv:
        json.dump(inventory, inv)
    cmd = ["ansible-playbook", "-i", inv.name, str(settings.ANSIBLE_DIR / playbook)]
    if settings.DEPLOY_SSH_KEY_PATH:
        cmd += ["--private-key", settings.DEPLOY_SSH_KEY_PATH]
    proc = subprocess.run(
        cmd,
        capture_output=True,
        text=True,
        timeout=1800,
        env={"ANSIBLE_HOST_KEY_CHECKING": "False", "PATH": "/usr/bin:/bin:/usr/local/bin"},
    )
    Path(inv.name).unlink(missing_ok=True)
    if proc.returncode != 0:
        raise RuntimeError(f"ansible-playbook failed ({proc.returncode}): {proc.stdout[-2000:]}{proc.stderr[-1000:]}")
    return proc.stdout[-2000:]


def place_site(site, *, user=None) -> Server:
    """Assign a server to the site (idempotent: keeps an existing assignment)."""
    if site.server_id:
        return site.server
    server = pick_server()
    if server is None:
        server = create_server(provider_for_new_server(), user=user)
        provision_server(server)
    site.server = server
    site.save(update_fields=["server", "updated_at"])
    return server
