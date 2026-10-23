"""Server lifecycle: placement, creation (paid, audited), provisioning via Ansible."""

import json
import os
import shlex
import subprocess
import sys
import tempfile
from pathlib import Path

from django.conf import settings
from django.db import transaction
from django.utils import timezone

from apps.core import ssh
from apps.core.models import AuditLog
from apps.core.paid import ensure_paid_allowed
from apps.costs.charges import charge, ensure_budget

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
    """The cheapest provider (by its last checked plan price) among those allowed to auto-provision."""
    from django.db.models import Count, Q

    provider = (
        HostingProvider.objects.filter(is_active=True, auto_provision=True)
        .exclude(api_type=HostingProvider.ApiType.MANUAL)
        .annotate(n=Count("servers", filter=~Q(servers__status=Server.Status.DELETED)))
        .order_by("monthly_cost", "n")
        .first()
    )
    if provider is None:
        raise PlacementError("No free servers and no provider allows auto-provisioning")
    return provider


class ServerNotReady(Exception):
    """The VPS is still booting (no IP yet, not running, or SSH closed): retry the step later."""


def create_server(provider: HostingProvider, *, user=None, region: str | None = None) -> Server:
    ensure_paid_allowed(provider, "Server creation")
    region = region or (provider.regions[0] if provider.regions else "")
    adapter = provider.adapter()
    if provider.default_plan:
        plan_id, cost = provider.default_plan, provider.monthly_cost
    else:
        plan = adapter.cheapest_plan(region)  # "wherever it is cheaper" is decided per region, live
        plan_id, cost = plan.plan_id, plan.monthly_cost
    ensure_budget("servers", cost)
    seq = Server.objects.filter(provider=provider).count() + 1
    name = f"node-{provider.api_type}-{region or 'x'}-{seq:04d}"
    # Reserve the row first so a crash after the API call can be reconciled by name.
    server = Server.objects.create(
        provider=provider, name=name, region=region, capacity=provider.default_capacity, monthly_cost=cost,
        os=provider.default_image, status=Server.Status.CREATING,
    )  # fmt: skip
    info = adapter.create_server(
        name, region=region, plan=plan_id, image=provider.default_image, ssh_public_key=ensure_admin_key()
    )
    server.provider_server_id = info.provider_server_id
    server.ipv4 = info.ipv4
    server.ipv6 = info.ipv6
    server.status = Server.Status.PROVISIONING
    server.save()
    AuditLog.record(
        AuditLog.Kind.SERVER_CREATE, server, actor=user, amount=cost, bucket="servers",
        provider=provider.name, plan=plan_id, ip=info.ipv4,
    )  # fmt: skip
    charge("servers", "server", cost, ref=f"server:{server.pk}:created", label=server.name, provider=provider.name,
           plan=plan_id)  # fmt: skip
    return server


def _public_key(path: str, comment: str) -> str:
    """Public half of a platform key (<path>.pub); the pair is generated on first use when neither half exists."""
    key = Path(path)
    pub = key.with_name(key.name + ".pub")
    if not pub.exists() and not key.exists():
        key.parent.mkdir(parents=True, exist_ok=True, mode=0o700)
        subprocess.run(["ssh-keygen", "-t", "ed25519", "-N", "", "-C", comment, "-f", str(key), "-q"], check=True)
    return pub.read_text().strip()


def ensure_deploy_key() -> str:
    """The key the deploy user accepts."""
    return _public_key(settings.DEPLOY_SSH_KEY_PATH, "pbnify-deploy")


def ensure_admin_key() -> str:
    """The key the server's admin (root or the sudo user) accepts; new servers are created with it."""
    return _public_key(settings.ADMIN_SSH_KEY_PATH, "pbnify-admin")


def admin_identities() -> list[str]:
    """Keys to try for an admin login: the admin key, then the deploy key, which servers set up before the
    split still accept for root until their next setup run replaces it."""
    return list(dict.fromkeys([settings.ADMIN_SSH_KEY_PATH, settings.DEPLOY_SSH_KEY_PATH]))


def forget_host_key(address: str, port: int = 22) -> None:
    """Drop a removed server's host key, so a new machine on the same address is trusted on first contact again."""
    ssh.forget(address, port)


def _ssh_open(ip: str, port: int = 22, timeout: float = 5) -> bool:
    import socket

    try:
        with socket.create_connection((ip, port), timeout=timeout):
            return True
    except OSError:
        return False


def prepare_server(server: Server) -> str:
    """Wait until the new VPS is up (IP assigned, running, SSH open), then apply the site_node role."""
    if server.status == Server.Status.ACTIVE:
        return "already provisioned"
    if server.provider.has_api:
        info = server.provider.adapter().get_server(server.provider_server_id)
        if info is None:
            raise RuntimeError(f"{server.name}: the provider no longer knows this server")
        if info.ipv4 and (info.ipv4 != server.ipv4 or info.ipv6 != server.ipv6):
            server.ipv4, server.ipv6 = info.ipv4, info.ipv6
            server.save()  # IPs are often assigned a little after creation
        if info.status != "running" or not server.ipv4:
            raise ServerNotReady(f"{server.name}: provider status {info.status!r}, ip {server.ipv4 or 'pending'}")
    if not server.provider.is_fake:
        if not server.ssh_address:
            raise RuntimeError(f"{server.name}: no IPv4 or SSH address")
        if not _ssh_open(server.ssh_address, server.ssh_port):
            raise ServerNotReady(f"{server.name}: SSH on {server.ssh_address}:{server.ssh_port} not open yet")
    return provision_server(server)


def provision_server(server: Server) -> str:
    """Apply the site_node Ansible role, then audit the result. Idempotent by Ansible's nature.

    The server only becomes active (eligible for sites) when the independent audit passes.
    """
    from .security import audit, failures

    host_vars = {}
    if server.uses_tunnel:
        from .tunnel import ensure_tunnel, sync_ingress

        if server.tunnel_provider is None:
            raise RuntimeError(f"{server.name}: a Cloudflare Tunnel server needs a Cloudflare provider")
        host_vars = {"web_inbound": False, "cloudflared_token": ensure_tunnel(server)}
        sync_ingress(server)
    if server.provider.is_fake:
        out = "fake provider: ansible skipped"
    else:
        out = run_ansible([server], host_vars={server.name: host_vars})
    result = audit(server)
    if not result["ok"]:
        raise RuntimeError(f"{server.name}: security audit failed after setup: {failures(result)}")
    server.status = Server.Status.ACTIVE
    server.provisioned_at = timezone.now()
    server.save(update_fields=["status", "provisioned_at", "updated_at"])
    if not server.provider.is_fake:
        from .asn import fill_asn

        fill_asn(server)  # the network it is in, for spreading sites (a hint: an empty result changes nothing)
    return out


def run_ansible(
    servers: list[Server],
    playbook: str = "site_node.yml",
    extra_vars: dict | None = None,
    host_vars: dict[str, dict] | None = None,
) -> str:
    """The inventory file holds per-host secrets (tunnel token): it is created 0600 and removed afterwards."""
    host_vars = host_vars or {}
    inventory = {
        "all": {
            "hosts": {
                s.name: {
                    "ansible_host": s.ssh_address,
                    "ansible_user": s.ssh_user,
                    "ansible_port": s.ssh_port,
                    "ansible_python_interpreter": "/usr/bin/python3",  # no discovery warning, same on every node
                    "ssh_port": s.ssh_port,  # the role keeps sshd, nftables and fail2ban on this port
                    **host_vars.get(s.name, {}),
                }
                for s in servers
            },
            "vars": {
                "deploy_user": settings.DEPLOY_SSH_USER,
                "sites_root": settings.DEPLOY_REMOTE_ROOT,
                "deploy_public_key": ensure_deploy_key(),
                "admin_public_key": ensure_admin_key(),
                "ssh_key_extra_sources": settings.PLATFORM_SSH_EXTRA_SOURCES,
                **(extra_vars or {}),
            },
        }
    }
    with tempfile.NamedTemporaryFile("w", suffix=".json", delete=False) as inv:
        json.dump(inventory, inv)
    venv_bin = Path(sys.executable).parent  # ansible-core is a project dependency (group "ops")
    cmd = [str(venv_bin / "ansible-playbook"), "-i", inv.name, str(settings.ANSIBLE_DIR / playbook),
           "--private-key", settings.ADMIN_SSH_KEY_PATH]  # fmt: skip
    extra_keys = "".join(f" -i {shlex.quote(k)}" for k in admin_identities()[1:])
    env = {
        "PATH": f"{venv_bin}:/usr/bin:/bin:/usr/local/bin",
        "HOME": os.environ.get("HOME", "/tmp"),
        # Trust a server's host key on first contact and hold it to that key afterwards, like the deploys do.
        "ANSIBLE_SSH_COMMON_ARGS": ssh.openssh_args() + extra_keys,
        "ANSIBLE_COLLECTIONS_PATH": str(settings.ANSIBLE_DIR / "collections"),
        "ANSIBLE_RETRY_FILES_ENABLED": "False",
    }
    try:
        proc = subprocess.run(cmd, capture_output=True, text=True, timeout=1800, env=env)
    finally:  # also on a timeout: the inventory holds secrets
        Path(inv.name).unlink(missing_ok=True)
    if proc.returncode != 0:
        raise RuntimeError(f"ansible-playbook failed ({proc.returncode}): {proc.stdout[-2000:]}{proc.stderr[-1000:]}")
    return proc.stdout[-2000:]


def place_site(site, *, user=None) -> Server:
    """Assign a server to the site (idempotent: keeps an existing assignment)."""
    from .models import PlacementPolicy
    from .placement import choose

    if site.server_id:
        return site.server
    with transaction.atomic():
        # One placement at a time: five sites launched together see each other's choice and spread out,
        # instead of all reading the same state and landing on the same server.
        PlacementPolicy.objects.select_for_update().get(pk=PlacementPolicy.current().pk)
        choice = choose(site)  # the same rules the operator sees on the Placement card
        server = choice.server
        if server is None:
            if choice.provider is None:
                raise PlacementError(choice.why)
            server = create_server(choice.provider, user=user)  # prepared by the next pipeline step
        site.server = server
        site.save(update_fields=["server", "updated_at"])
    return server


class ServerInUse(Exception):
    pass


# Run on an own machine when it leaves the platform: the platform keeps no way in and nothing keeps running.
# Keys are matched by their base64 body (what the comment says is up to whoever made the key).
RELEASE_SCRIPT = r"""
systemctl disable --now cloudflared >/dev/null 2>&1
rm -f /etc/caddy/sites/*.caddy && systemctl reload caddy >/dev/null 2>&1
for f in /root/.ssh/authorized_keys /home/*/.ssh/authorized_keys; do
  [ -f "$f" ] && sed -i -e '/pbnify-deploy/d' -e '/pbonica-deploy/d' -e '/pbnify-admin/d' {key_patterns} "$f"
done
echo released
"""


def release_script() -> str:
    bodies = {key.split()[1] for key in (ensure_deploy_key(), ensure_admin_key()) if len(key.split()) > 1}
    # A key body is base64 ([A-Za-z0-9+/=]): "|" never occurs in it, so it delimits the sed address.
    patterns = " ".join(f"-e '\\|{b}|d'" for b in sorted(bodies))
    return RELEASE_SCRIPT.replace("{key_patterns}", patterns)


def remove_server(server: Server, user=None) -> dict:
    """Take a server off the platform for good. Refused while sites use it.

    A provider VPS is destroyed (billing stops); an own machine stays, but the platform's key, cloudflared
    and site configs are removed from it (best effort: it may already be gone). The Cloudflare tunnel is
    deleted. A failing provider or Cloudflare call stops before the platform forgets the server: retry.
    """
    from apps.core.models import AuditLog

    from .security import _ssh_root

    if server.sites.exists():
        raise ServerInUse(f"{server.sites.count()} sites still use this server; move or delete them first")
    summary = {"server": server.name, "provider": server.provider.name}
    own = not server.provider.has_api and not server.provider.is_fake
    if own and server.ssh_address:
        try:
            summary["platform_access_removed"] = "released" in _ssh_root(server, release_script())
        except Exception as exc:  # noqa: BLE001 - the machine may be gone already; the rest must still happen
            summary["cleanup_warning"] = f"could not log in to clean up the machine: {exc}"[:300]
    if server.tunnel_id and server.tunnel_provider is not None:
        server.tunnel_provider.adapter().delete_tunnel(server.tunnel_id)
        summary["tunnel_deleted"] = server.tunnel_id
    if not own and server.provider_server_id:
        server.provider.adapter().delete_server(server.provider_server_id)
        summary["destroyed_at_provider"] = server.provider_server_id
    AuditLog.record(AuditLog.Kind.SERVER_DELETE, server, actor=user, ipv4=server.ipv4, **summary)
    server.delete()
    if server.ssh_address:
        forget_host_key(server.ssh_address, server.ssh_port)
    return summary
