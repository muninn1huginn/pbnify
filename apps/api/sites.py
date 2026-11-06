"""Sites: the list, a site's page and what is done to one or many."""

from django.db import transaction
from django.db.models import Q
from django.utils import timezone
from rest_framework import status, viewsets
from rest_framework.decorators import action
from rest_framework.response import Response

from apps.core import remote
from apps.core.jobs import create_job
from apps.core.models import AuditLog, Job
from apps.core.tasks import enqueue_job
from apps.deploy import tasks as deploy_tasks
from apps.deploy.services import BuildFailed, SiteBusy, UndeployFailed
from apps.infra.models import Server
from apps.pipeline.services import launch_sites
from apps.projects.access import (
    sites_for,
)
from apps.sites.models import BrandProfile, Site, new_seed
from apps.wayback.models import WaybackSnapshotPlan
from apps.wayback.services import ensure_plan
from apps.wayback.services import reset as reset_plan

from . import serializers as s
from .common import request_ids, start_job
from .permissions import Heavy


class SiteViewSet(viewsets.ModelViewSet):
    http_method_names = ["get", "post", "put", "patch", "delete"]

    def destroy(self, request, *args, **kwargs):
        """Delete the site (server, platform data, files). ?confirm=<domain> guards against misclicks."""
        site = self.get_object()
        if request.query_params.get("confirm", "").strip().lower() != site.domain.name:
            return Response({"detail": "Type the domain name to confirm"}, status=status.HTTP_400_BAD_REQUEST)
        try:  # on the deploy worker: it holds the key that reaches the server
            summary = remote.call(deploy_tasks.delete_site, site.pk, request.user.pk,
                                  request.query_params.get("everything") == "1", queue="deploy")  # fmt: skip
        except SiteBusy as exc:
            return Response({"detail": str(exc)}, status=status.HTTP_409_CONFLICT)
        except (UndeployFailed, remote.RemoteFailed) as exc:  # server unreachable etc.: nothing was deleted, say why
            return Response(
                {"detail": f"Cleanup failed, nothing was deleted on the platform (try again): {exc}"[:500]},
                status=status.HTTP_502_BAD_GATEWAY,
            )
        return Response(summary)

    def get_serializer_class(self):
        return {"list": s.SiteListSerializer, "create": s.SiteCreateSerializer}.get(self.action, s.SiteDetailSerializer)

    def get_queryset(self):
        qs = sites_for(self.request.user).select_related("domain__project", "server", "brand", "ai_spec", "template")
        qs = qs.order_by("domain__name")
        p = self.request.query_params
        if p.get("status"):
            qs = qs.filter(status__in=p["status"].split(","))
        if p.get("kind"):
            qs = qs.filter(kind=p["kind"])
        if p.get("project", "").isdigit():
            qs = qs.filter(domain__project_id=int(p["project"]))
        if p.get("q"):
            qs = qs.filter(Q(domain__name__icontains=p["q"]) | Q(brand__brand_name__icontains=p["q"]))
        return qs

    def create(self, request, *args, **kwargs):
        serializer = self.get_serializer(data=request.data)
        serializer.is_valid(raise_exception=True)
        site = serializer.save()
        if site.kind == Site.Kind.WAYBACK:
            ensure_plan(site)
        return Response(s.SiteDetailSerializer(site, context=self.get_serializer_context()).data, status=201)

    @action(detail=False, methods=["post"])
    def launch(self, request):
        """A launch job per site; none if a site's content is not ready (its approval missing), said at once."""
        from apps.pipeline.launch import launch_blocker

        sites = list(sites_for(request.user).filter(pk__in=request_ids(request)).select_related("domain"))
        blocked = [f"{site.domain.name}: {reason}" for site in sites if (reason := launch_blocker(site))]
        if blocked:
            return Response({"detail": "; ".join(blocked)}, status=status.HTTP_400_BAD_REQUEST)
        jobs = launch_sites(sites, user=request.user)
        return Response(s.JobListSerializer(jobs, many=True).data)

    @action(detail=False, methods=["post"])
    def redeploy(self, request):
        from apps.pipeline.launch import build_blocker

        sites = list(
            sites_for(request.user).filter(pk__in=request_ids(request)).exclude(server=None).select_related("domain")
        )
        blocked = [f"{site.domain.name}: {reason}" for site in sites if (reason := build_blocker(site))]
        if blocked:
            return Response({"detail": "; ".join(blocked)}, status=status.HTTP_400_BAD_REQUEST)
        jobs = [start_job("redeploy_site", site, request.user, "deploy") for site in sites]
        return Response(s.JobListSerializer(jobs, many=True).data)

    @action(detail=True, methods=["post"])
    def rollback(self, request, pk=None):
        """Back to the previous release, or to a specific one ({"release": "..."}) still on the server."""
        site = self.get_object()
        if site.server_id is None:
            return Response({"detail": "The site is not deployed"}, status=status.HTTP_400_BAD_REQUEST)
        try:
            release = remote.call(deploy_tasks.rollback_site, site.pk, request.data.get("release") or None,
                                  queue="deploy")  # fmt: skip
        except BuildFailed as exc:
            return Response({"detail": str(exc)}, status=status.HTTP_400_BAD_REQUEST)
        except remote.RemoteFailed as exc:
            return Response({"detail": f"Rollback failed: {exc}"[:500]}, status=status.HTTP_502_BAD_GATEWAY)
        return Response({"release": release})

    @action(detail=True, methods=["post"])
    def move(self, request, pk=None):
        """Move the deployed site to another server: {"server": id}. No downtime; see apps.pipeline.move."""
        from apps.pipeline.move import target_server

        site = self.get_object()
        if site.server_id is None or not site.current_release:
            return Response({"detail": "The site is not deployed yet: Launch it instead"}, status=400)
        try:
            server = target_server(site, request.data.get("server"))
        except ValueError as exc:
            return Response({"detail": str(exc)}, status=status.HTTP_400_BAD_REQUEST)
        job = create_job("move_site", site, user=request.user, params={"server_id": server.pk})
        enqueue_job(job, queue="provisioning")  # it may set up the new server: that takes the admin key
        job.refresh_from_db()
        return Response(s.JobListSerializer(job).data)

    @action(detail=True, methods=["get", "post"])
    def placement(self, request, pk=None):
        """Where the site will go and which DNS it will use, with reasons and per-option warnings.

        POST {"server": id|null, "dns_provider": id|null} sets them by hand (null = automatic) before the first
        deploy; afterwards moving is Change server / Change provider.
        """
        from apps.infra import placement as pl

        site = self.get_object()
        if request.method == "POST":
            with transaction.atomic():  # a refused choice is not saved, not even half of it
                refused = self._set_placement(site, request)
                if refused is not None:
                    transaction.set_rollback(True)
            if refused is not None:
                return refused
        return Response(pl.placement(site))

    def _set_placement(self, site, request) -> Response | None:
        from apps.dns.models import DnsProvider
        from apps.infra import placement as pl

        if "server" in request.data:
            if site.current_release:
                return Response({"detail": "Already deployed: use Change server to move it"}, status=409)
            server_id = request.data["server"]
            server = Server.objects.filter(pk=server_id).exclude(status=Server.Status.DELETED).first()
            if server_id and server is None:
                return Response({"detail": "No such server"}, status=400)
            site.server = server
            site.save(update_fields=["server", "updated_at"])
        if "dns_provider" in request.data:
            domain = site.domain
            if domain.dns_zone_id:
                return Response({"detail": "The zone exists: use Change provider on the DNS card"}, status=409)
            dns_id = request.data["dns_provider"]
            dns = DnsProvider.objects.filter(pk=dns_id, is_active=True).first()
            if dns_id and dns is None:
                return Response({"detail": "No such active DNS provider"}, status=400)
            domain.dns_provider = dns
            domain.save(update_fields=["dns_provider", "updated_at"])
        server, _ = pl.recommend_server(site)
        dns, _, _ = pl.recommend_dns(site, server)
        if conflict := pl.tunnel_conflict(server, dns):
            return Response({"detail": conflict}, status=400)
        AuditLog.record(AuditLog.Kind.CONFIG, site, actor=request.user, action="placement_set",
                        server=site.server_id, dns_provider=site.domain.dns_provider_id)  # fmt: skip
        return None

    @action(detail=True, methods=["post"], url_path="change_dns")
    def change_dns(self, request, pk=None):
        """Move the domain's zone to another DNS provider: {"dns_provider": id}."""
        from apps.pipeline.move import target_dns

        site = self.get_object()
        try:
            provider = target_dns(site, request.data.get("dns_provider"))
        except ValueError as exc:
            return Response({"detail": str(exc)}, status=status.HTTP_400_BAD_REQUEST)
        job = create_job("change_dns", site, user=request.user, params={"dns_provider_id": provider.pk})
        enqueue_job(job, queue="provisioning")
        job.refresh_from_db()
        return Response(s.JobListSerializer(job).data)

    @action(detail=True, methods=["post"], url_path="dns_check", throttle_classes=[Heavy])
    def dns_check(self, request, pk=None):
        """Live DNS check (public DoH resolver): nameservers at the registrar, A records -> our server."""
        from apps.dns.live import check_domain

        site = self.get_object()
        server = site.server
        check_domain(site.domain, server.ipv4 if server else None, via_tunnel=bool(server and server.uses_tunnel))
        return Response(s.SiteDetailSerializer(site, context=self.get_serializer_context()).data)

    @action(detail=True, methods=["post"], url_path="health_check", throttle_classes=[Heavy])
    def health_check_now(self, request, pk=None):
        """Probe the site now (HTTPS, status, SSL expiry); the result joins the uptime history."""
        from apps.monitoring.tasks import check_site

        site = self.get_object()
        if site.server_id is None:
            return Response({"detail": "The site is not placed on a server yet"}, status=status.HTTP_400_BAD_REQUEST)
        check_site(site)
        return Response(s.SiteDetailSerializer(site, context=self.get_serializer_context()).data)

    @action(detail=True, methods=["get", "put"])
    def brand(self, request, pk=None):
        site = self.get_object()
        instance = BrandProfile.objects.filter(site=site).first()
        if request.method == "GET":
            return Response(s.BrandProfileSerializer(instance).data if instance else None)
        ser = s.BrandProfileSerializer(instance, data=request.data)
        ser.is_valid(raise_exception=True)
        if instance and instance.approval_status == BrandProfile.Approval.APPROVED:
            ser.validated_data["approval_status"] = BrandProfile.Approval.PROPOSED  # edits need re-approval
        brand = ser.save(site=site)
        return Response(s.BrandProfileSerializer(brand).data)

    @action(detail=True, methods=["get", "put"])
    def crawler_policy(self, request, pk=None):
        """The site's crawler access policy (Crawler Access); PUT, admins: per-site overrides."""
        from . import crawlers

        return crawlers.site_policy(request, self.get_object())

    @action(detail=True, methods=["post"])
    def crawler_rollback(self, request, pk=None):
        """Admins: the previous Caddy config back on the server."""
        from . import crawlers

        return crawlers.site_rollback(request, self.get_object())

    @action(detail=True, methods=["post"])
    def new_look(self, request, pk=None):
        """A new seed: other markup, paths, colours, service files and headers from the next build on."""
        site = self.get_object()
        if site.kind == Site.Kind.HREFLANG:
            return Response({"detail": "An hreflang copy has its main site's look: give the main site a new look"},
                            status=status.HTTP_400_BAD_REQUEST)  # fmt: skip
        site.look_seed = new_seed()
        site.save(update_fields=["look_seed", "updated_at"])
        return Response(s.SiteDetailSerializer(site, context=self.get_serializer_context()).data)

    @action(detail=True, methods=["post"])
    def approve_brand(self, request, pk=None):
        brand = BrandProfile.objects.get(site=self.get_object())
        brand.approval_status = BrandProfile.Approval.APPROVED
        brand.approved_by = request.user
        brand.approved_at = timezone.now()
        brand.save()
        return Response(s.BrandProfileSerializer(brand).data)

    @action(detail=True, methods=["get"])
    def jobs(self, request, pk=None):
        site = self.get_object()
        jobs = Job.objects.filter(
            content_type__model="site", object_id=str(site.pk), created_at__gte=site.created_at
        ).order_by("-created_at")[:50]  # created_at: never an older site's jobs that had the same id
        return Response(s.JobListSerializer(jobs, many=True).data)

    # --- wayback ---
    @action(detail=True, methods=["get", "patch"])
    def wayback(self, request, pk=None):
        plan = ensure_plan(self.get_object())
        if request.method == "PATCH":
            ser = s.WaybackPlanSerializer(plan, data=request.data, partial=True)
            ser.is_valid(raise_exception=True)
            plan = ser.save()
        return Response(s.WaybackPlanSerializer(plan).data)

    @action(detail=True, methods=["post"], url_path="wayback/analyze")
    def wayback_analyze(self, request, pk=None):
        return Response(
            s.JobListSerializer(start_job("wayback_analyze", self.get_object(), request.user, "wayback")).data
        )

    @action(detail=True, methods=["post"], url_path="wayback/restore")
    def wayback_restore(self, request, pk=None):
        site = self.get_object()
        ensure_plan(site)
        return Response(s.JobListSerializer(start_job("wayback_restore", site, request.user, "wayback")).data)

    def _start_over(self, site, request) -> Job | None:
        """Delete the site's archive copy and reports; {"settings": true} also resets date and scope,
        {"analyze": true} starts a fresh analysis right away. Raises SiteBusy while a wayback job runs."""
        busy = Job.objects.filter(
            content_type__model="site", object_id=str(site.pk), job_type__startswith="wayback",
            status__in=Job.ACTIVE,
        ).exists()  # fmt: skip
        if busy:
            raise SiteBusy("a wayback job is still running")
        plan = ensure_plan(site)
        settings_too = bool(request.data.get("settings"))
        reset_plan(plan, settings_too=settings_too)
        AuditLog.record(AuditLog.Kind.CONFIG, plan, actor=request.user, action="wayback_reset", settings=settings_too)
        if request.data.get("analyze"):
            return start_job("wayback_analyze", site, request.user, "wayback")
        return None

    @action(detail=True, methods=["post"], url_path="wayback/reset")
    def wayback_reset(self, request, pk=None):
        site = self.get_object()
        try:
            job = self._start_over(site, request)
        except SiteBusy as exc:
            return Response({"detail": str(exc)}, status=status.HTTP_409_CONFLICT)
        site.refresh_from_db()
        return Response({"plan": s.WaybackPlanSerializer(site.wayback_plan).data, "job": job and job.pk})

    @action(detail=False, methods=["post"], url_path="wayback_start_over")
    def wayback_start_over(self, request):
        """Start over for several archive sites; busy ones and non-archive sites are reported and skipped."""
        done, skipped = [], {}
        for site in sites_for(request.user).filter(pk__in=request_ids(request)).select_related("domain"):
            if site.kind != Site.Kind.WAYBACK:
                skipped[site.domain.name] = "not an archive site"
                continue
            try:
                self._start_over(site, request)
                done.append(site.domain.name)
            except SiteBusy as exc:
                skipped[site.domain.name] = str(exc)
        return Response({"done": done, "skipped": skipped})

    @action(detail=True, methods=["post"], url_path="wayback/approve_quality")
    def wayback_approve_quality(self, request, pk=None):
        plan = ensure_plan(self.get_object())
        if not plan.output_dir:
            return Response({"detail": "Nothing restored yet"}, status=status.HTTP_400_BAD_REQUEST)
        plan.review_status = WaybackSnapshotPlan.Review.APPROVED
        plan.save(update_fields=["review_status", "updated_at"])
        AuditLog.record(AuditLog.Kind.APPROVAL, plan, actor=request.user, action="wayback_quality_approved")
        return Response(s.WaybackPlanSerializer(plan).data)
