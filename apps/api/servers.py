"""Servers: the list, adding one, preparing, auditing and removing it."""

from decimal import Decimal

from django.conf import settings
from django.utils import timezone
from rest_framework import mixins, status, viewsets
from rest_framework.decorators import action
from rest_framework.pagination import PageNumberPagination
from rest_framework.response import Response

from apps.core import remote
from apps.core.models import AuditLog
from apps.infra import tasks as infra_tasks
from apps.infra.models import Server
from apps.projects.access import (
    is_admin,
)

from . import serializers as s
from .common import start_job
from .permissions import AdminWrites, Heavy


class ServerPagination(PageNumberPagination):
    """The Servers page filters and sorts in the browser, like Providers: it asks for all of them at once."""

    page_size_query_param = "page_size"
    max_page_size = 500


class ServerViewSet(mixins.ListModelMixin, mixins.RetrieveModelMixin, mixins.CreateModelMixin, viewsets.GenericViewSet):
    """Servers from providers are created by placement; 'Own server' ones are added here by hand."""

    permission_classes = [*viewsets.GenericViewSet.permission_classes, AdminWrites]
    pagination_class = ServerPagination

    def get_serializer_class(self):
        return s.ServerSerializer if is_admin(self.request.user) else s.ServerBriefSerializer

    def perform_create(self, serializer):
        server = serializer.save(status=Server.Status.PROVISIONING)
        AuditLog.record(AuditLog.Kind.CONFIG, server, actor=self.request.user, action="server_added",
                        ipv4=server.ipv4, ssh_host=server.ssh_host)  # fmt: skip
        # Hardening starts right away: firewall, fail2ban, SSH, automatic updates, then the audit.
        start_job("prepare_server", server, self.request.user, "provisioning")

    @action(detail=True, methods=["post"])
    def audit(self, request, pk=None):
        """Re-run the security audit (read-only) and return the server."""
        server = self.get_object()
        try:  # on the provisioning worker: it holds the admin key
            remote.call(infra_tasks.audit_server, server.pk, queue="provisioning")
        except remote.RemoteFailed as exc:
            return Response({"detail": f"Audit failed: {exc}"[:500]}, status=status.HTTP_502_BAD_GATEWAY)
        return Response(self.get_serializer(Server.objects.with_load().get(pk=server.pk)).data)

    @action(detail=True, methods=["post"])
    def cost(self, request, pk=None):
        """What the server costs a month: {"monthly_cost": "12.50"}. For own servers, which have no billing API;
        a provider's daily sync overwrites it with the plan price where there is one."""
        server = self.get_object()
        try:
            value = Decimal(str(request.data.get("monthly_cost"))).quantize(Decimal("0.01"))
        except ArithmeticError:
            return Response({"detail": "monthly_cost must be a sum of money"}, status=400)
        if not Decimal("0") <= value < Decimal("100000"):
            return Response({"detail": "monthly_cost must be between 0 and 99999.99"}, status=400)
        AuditLog.record(AuditLog.Kind.CONFIG, server, actor=request.user, action="server_cost",
                        old=str(server.monthly_cost), new=str(value))  # fmt: skip
        server.monthly_cost = value
        server.save(update_fields=["monthly_cost", "updated_at"])
        return Response(self.get_serializer(Server.objects.with_load().get(pk=server.pk)).data)

    @action(detail=False, methods=["post"])
    def collect_stats(self, request):
        """Resource snapshots (disk, memory, load, uptime, services) of {"ids": [...]} or, without ids, of every
        server that exists: queued for the provisioning worker (read-only SSH, several servers at once), answered
        at once with 202. Each snapshot lands on its server; the page follows resources.collected_at."""
        if not is_admin(request.user):
            return Response({"detail": "Only admins can do this"}, status=status.HTTP_403_FORBIDDEN)
        servers = Server.objects.exclude(status__in=[Server.Status.CREATING, Server.Status.DELETED])
        if ids := request.data.get("ids"):
            servers = servers.filter(pk__in=ids)
        ids = list(servers.values_list("pk", flat=True))
        started_at = timezone.now()
        if settings.CELERY_TASK_ALWAYS_EAGER:
            infra_tasks.collect_resources(ids)
        else:
            infra_tasks.collect_resources.apply_async(args=[ids], queue="provisioning")
        return Response({"servers": ids, "started_at": started_at}, status=status.HTTP_202_ACCEPTED)

    @action(detail=False, methods=["post"])
    def audit_all(self, request):
        """The security audit of {"ids": [...]} or, without ids, of every server that exists: queued for the
        provisioning worker (several at once), answered at once with 202; the page follows security.checked_at.
        Hundreds of servers were hundreds of requests from the browser, each holding a web thread over SSH."""
        if not is_admin(request.user):
            return Response({"detail": "Only admins can do this"}, status=status.HTTP_403_FORBIDDEN)
        servers = Server.objects.exclude(status__in=[Server.Status.CREATING, Server.Status.DELETED])
        if ids := request.data.get("ids"):
            servers = servers.filter(pk__in=ids)
        ids = list(servers.values_list("pk", flat=True))
        started_at = timezone.now()
        if settings.CELERY_TASK_ALWAYS_EAGER:
            infra_tasks.audit_these(ids)
        else:
            infra_tasks.audit_these.apply_async(args=[ids], queue="provisioning")
        return Response({"servers": ids, "started_at": started_at}, status=status.HTTP_202_ACCEPTED)

    @action(detail=False, methods=["get"], url_path="deploy_key")
    def deploy_key(self, request):
        """Public half of the platform's admin SSH key: goes into /root/.ssh/authorized_keys of own servers."""
        from apps.infra.services import ensure_admin_key

        if not is_admin(request.user):
            return Response({"detail": "Only admins can do this"}, status=status.HTTP_403_FORBIDDEN)
        return Response({"public_key": ensure_admin_key()})

    @action(detail=True, methods=["post"])
    def capacity(self, request, pk=None):
        """How many sites this server may hold: {"capacity": n}; never below the sites already on it."""
        server = self.get_object()
        try:
            value = int(request.data.get("capacity"))
        except (TypeError, ValueError):
            return Response({"detail": "capacity must be a number"}, status=400)
        on_it = server.sites.exclude(status="archived").count()
        if not max(on_it, 1) <= value <= 500:
            return Response({"detail": f"capacity must be between {max(on_it, 1)} and 500"}, status=400)
        AuditLog.record(AuditLog.Kind.CONFIG, server, actor=request.user, action="server_capacity",
                        old=server.capacity, new=value)  # fmt: skip
        server.capacity = value
        server.save(update_fields=["capacity", "updated_at"])
        return Response(self.get_serializer(Server.objects.with_load().get(pk=server.pk)).data)

    @action(detail=False, methods=["get", "put"], url_path="placement_policy")
    def placement_policy(self, request):
        """Limits that spread the network: most sites per /24, ASN, hosting provider and DNS account (empty = no
        limit); with each DNS account's NS pair and network sites."""
        from apps.infra.models import PlacementPolicy

        policy = PlacementPolicy.current()
        if request.method == "PUT":
            ser = s.PlacementPolicySerializer(policy, data=request.data)
            ser.is_valid(raise_exception=True)
            ser.save()
            AuditLog.record(AuditLog.Kind.CONFIG, policy, actor=request.user, action="placement_policy",
                            **{k: v for k, v in ser.validated_data.items()})  # fmt: skip
        data = s.PlacementPolicySerializer(policy).data
        if is_admin(request.user):  # the whole network's DNS accounts: where it shares an NS pair
            from apps.dns.models import DnsProvider
            from apps.infra.placement import dns_sites, ns_pairs

            on_dns, pairs = dns_sites(), ns_pairs()
            data["dns_accounts"] = [
                {"id": p.pk, "name": p.name, "api_type": p.api_type, "nameservers": pairs.get(p.pk, ""),
                 "sites": on_dns.get(p.pk, 0)}
                for p in DnsProvider.objects.filter(is_active=True).order_by("name")
            ]  # fmt: skip
        return Response(data)

    @action(detail=False, methods=["post"], url_path="test_connection", throttle_classes=[Heavy])
    def test_connection(self, request):
        """Log in to a server about to be added; a password, if given, is used once to install the platform key."""
        from apps.infra.connect import install_key_checks
        from apps.infra.connect import result as check_result

        ser = s.ConnectionCheckSerializer(data=request.data)
        ser.is_valid(raise_exception=True)
        d = ser.validated_data
        # The password is used here and goes nowhere else; the key login runs where the admin key is.
        checks = install_key_checks(d["host"], d["port"], d["user"], d["password"]) if d.get("password") else []
        if not checks or check_result(checks)["ok"]:
            try:
                checks += remote.call(infra_tasks.probe_connection, d["host"], d["port"], d["user"], bool(checks),
                                      queue="provisioning")  # fmt: skip
            except remote.RemoteFailed as exc:
                checks.append({"label": "Key login", "ok": False, "value": d["user"], "hint": str(exc)[:200]})
        result = check_result(checks)
        AuditLog.record(AuditLog.Kind.CONFIG, None, actor=request.user, action="server_connection_checked",
                        host=d["host"], port=d["port"], user=d["user"], key_installed=bool(d.get("password")),
                        ok=result["ok"])  # fmt: skip
        return Response(result)

    @action(detail=True, methods=["post"])
    def prepare(self, request, pk=None):
        """Apply the site_node role over SSH (waits for SSH up to ~20 min)."""
        return Response(
            s.JobListSerializer(start_job("prepare_server", self.get_object(), request.user, "provisioning")).data
        )

    def destroy(self, request, pk=None):
        """Remove the server everywhere (see remove_server). ?confirm=<server name> guards against misclicks."""
        from apps.infra.services import ServerInUse

        server = self.get_object()
        if request.query_params.get("confirm", "").strip() != server.name:
            return Response({"detail": "Type the server name to confirm"}, status=status.HTTP_400_BAD_REQUEST)
        try:
            return Response(remote.call(infra_tasks.remove_server, server.pk, request.user.pk, queue="provisioning",
                                        timeout=300))  # fmt: skip
        except ServerInUse as exc:
            return Response({"detail": str(exc)}, status=status.HTTP_409_CONFLICT)
        except Exception as exc:  # noqa: BLE001 - provider/Cloudflare errors reach the operator
            return Response({"detail": f"Removal failed, the server is still listed (try again): {exc}"[:500]},
                            status=status.HTTP_502_BAD_GATEWAY)  # fmt: skip

    def get_queryset(self):
        qs = Server.objects.select_related("provider").with_load().order_by("name")
        p = self.request.query_params
        if p.get("status"):
            qs = qs.filter(status=p["status"])
        if p.get("provider", "").isdigit():
            qs = qs.filter(provider_id=int(p["provider"]))
        return qs
