import logging
from datetime import timedelta
from decimal import Decimal

from django.conf import settings
from django.contrib.auth import authenticate, login, logout
from django.core.exceptions import ValidationError as DjangoValidationError
from django.db import transaction
from django.db.models import Count, Q
from django.utils import timezone
from django.views.decorators.csrf import ensure_csrf_cookie
from rest_framework import mixins, serializers, status, viewsets
from rest_framework.decorators import action, api_view, permission_classes
from rest_framework.pagination import PageNumberPagination
from rest_framework.permissions import AllowAny, IsAuthenticated
from rest_framework.response import Response

from apps.core import remote, twofactor
from apps.core.jobs import create_job, reset_step
from apps.core.middleware import client_ip
from apps.core.models import AuditLog, Job
from apps.core.tasks import enqueue_job
from apps.deploy import tasks as deploy_tasks
from apps.deploy.services import BuildFailed, SiteBusy, UndeployFailed
from apps.domains.models import Domain, Registrar, Tag
from apps.infra import tasks as infra_tasks
from apps.infra.models import Server
from apps.pipeline.launch import approve_purchase
from apps.pipeline.services import launch_sites
from apps.projects.access import (
    can_manage,
    default_project,
    domains_for,
    is_admin,
    jobs_for,
    jobs_in_project,
    projects_for,
    sites_for,
)
from apps.sites.models import BrandProfile, CosmeticNiche, Site, Template, new_seed
from apps.wayback.models import WaybackSnapshotPlan
from apps.wayback.services import ensure_plan
from apps.wayback.services import reset as reset_plan

from . import serializers as s
from .export import csv_response
from .permissions import AdminWrites, Heavy, enforce_csrf

log = logging.getLogger("apps.security")


def _site(domain):
    return getattr(domain, "site", None)


# --- auth -------------------------------------------------------------------------
@api_view(["GET"])
@permission_classes([AllowAny])
@ensure_csrf_cookie
def me(request):
    if not request.user.is_authenticated:
        return Response({"authenticated": False}, status=status.HTTP_401_UNAUTHORIZED)
    return Response(_me(request.user))


def _me(user) -> dict:
    otp_on = twofactor.enabled(user)
    return {"authenticated": True, "username": user.username, "is_superuser": user.is_superuser,
            "role": "admin" if user.is_superuser else "operator",
            "otp_enabled": otp_on, "needs_2fa_setup": settings.REQUIRE_2FA and not otp_on}  # fmt: skip


@api_view(["POST"])
@permission_classes([AllowAny])
def login_view(request):
    """Password, then the authenticator code if the operator has one. Repeated failures lock sign-in."""
    enforce_csrf(request)
    ip, name = client_ip(request), str(request.data.get("username") or "")
    if wait := twofactor.locked_for(ip, name):
        _sign_in_event("login_locked", None, ip, name)
        return Response({"detail": f"Too many failed sign-ins: try again in {wait // 60} minutes"},
                        status=status.HTTP_429_TOO_MANY_REQUESTS)  # fmt: skip
    user = authenticate(request, username=name, password=request.data.get("password"))
    if user is None or not user.is_staff:
        twofactor.record_failure(ip, name)
        _sign_in_event("login_failed", None, ip, name, reason="password")
        return Response({"detail": "Invalid credentials"}, status=status.HTTP_400_BAD_REQUEST)
    if twofactor.enabled(user):
        if not request.data.get("code"):
            return Response({"detail": "Enter the code from your authenticator app", "otp_required": True},
                            status=status.HTTP_401_UNAUTHORIZED)  # fmt: skip
        if not twofactor.verify(user.otp, request.data["code"]):
            twofactor.record_failure(ip, name)
            _sign_in_event("login_failed", user, ip, name, reason="second factor")
            return Response({"detail": "Wrong or already used code", "otp_required": True},
                            status=status.HTTP_400_BAD_REQUEST)  # fmt: skip
    twofactor.clear_failures(ip, name)
    login(request, user)
    _sign_in_event("login", user, ip, name)
    return Response(_me(user))


def _sign_in_event(action: str, user, ip: str, name: str, **details) -> None:
    """Every sign-in, failure and lockout in the audit log (and the security log), with the address it came from.
    The name tried is kept as typed (bounded): it is how a guessing run shows up."""
    AuditLog.record(AuditLog.Kind.AUTH, None, actor=user, action=action, ip=ip, username=name[:150], **details)
    (log.info if action == "login" else log.warning)("%s: %s from %s", action, name[:150], ip)


@api_view(["GET"])
@permission_classes([IsAuthenticated])
def twofactor_setup(request):
    """A new secret for the authenticator app (replaces an unfinished setup; a finished one must be turned off)."""
    if twofactor.enabled(request.user):
        return Response({"detail": "Two-factor authentication is already on"}, status=status.HTTP_409_CONFLICT)
    secret, uri = twofactor.start_setup(request.user)
    return Response({"secret": secret, "uri": uri, "qr_svg": twofactor.qr_svg(uri)})


@api_view(["POST"])
@permission_classes([IsAuthenticated])
def twofactor_confirm(request):
    otp = getattr(request.user, "otp", None)
    if otp is None or otp.confirmed_at or not twofactor.verify(otp, request.data.get("code")):
        return Response({"detail": "Wrong code: check the time on your phone and try the next one"},
                        status=status.HTTP_400_BAD_REQUEST)  # fmt: skip
    otp.confirmed_at = timezone.now()
    otp.save(update_fields=["confirmed_at", "updated_at"])
    AuditLog.record(AuditLog.Kind.CONFIG, None, actor=request.user, action="2fa_enabled")
    return Response(_me(request.user))


@api_view(["POST"])
@permission_classes([IsAuthenticated])
def twofactor_disable(request):
    """Needs the password and a current code: a stolen session alone cannot turn it off."""
    otp = getattr(request.user, "otp", None)
    if otp is None or not otp.confirmed_at:
        return Response(_me(request.user))
    if not request.user.check_password(request.data.get("password") or "") or not twofactor.verify(
        otp, request.data.get("code")
    ):
        return Response({"detail": "Wrong password or code"}, status=status.HTTP_400_BAD_REQUEST)
    otp.delete()
    request.user.refresh_from_db()
    AuditLog.record(AuditLog.Kind.CONFIG, None, actor=request.user, action="2fa_disabled")
    return Response(_me(request.user))


@api_view(["POST"])
@permission_classes([AllowAny])  # also for a session that still has to set up the second factor
def logout_view(request):
    if request.user.is_authenticated:
        _sign_in_event("logout", request.user, client_ip(request), request.user.username)
    logout(request)
    return Response({"authenticated": False})


# --- helpers ----------------------------------------------------------------------


class IdsSerializer(serializers.Serializer):
    ids = serializers.ListField(child=serializers.IntegerField(), min_length=1, max_length=5000)


MATCHING_MAX = 5000  # IdsSerializer's limit: what a bulk action takes at once


def _ids(request) -> list[int]:
    ser = IdsSerializer(data=request.data)
    ser.is_valid(raise_exception=True)
    return ser.validated_data["ids"]


def _project(request):
    """The project named in the request (one the user may see), or the user's default one."""
    pid = request.data.get("project")
    if pid in (None, ""):
        return default_project(request.user)
    project = projects_for(request.user).filter(pk=pid).first()
    if project is None:
        raise serializers.ValidationError({"project": "No such project"})
    return project


def _enqueue(job_type, target, user, queue):
    job = create_job(job_type, target, user=user)
    enqueue_job(job, queue=queue)
    job.refresh_from_db()
    return job


# --- meta / dashboard ---------------------------------------------------------------
@api_view(["GET"])
def meta(request):
    def ch(choices):
        return [{"value": v, "label": label} for v, label in choices]

    return Response({
        "domain_statuses": ch(Domain.Status.choices),
        "domain_sources": ch(Domain.Source.choices),
        "site_statuses": ch(Site.Status.choices),
        "site_kinds": ch(Site.Kind.choices),
        "niches": ch(CosmeticNiche.choices),
        "job_statuses": ch(Job.Status.choices),
        "migration_renderer": bool(settings.MIGRATION_RENDERER_URL),  # pages written by JavaScript can be rendered
        "review_statuses": ch(WaybackSnapshotPlan.Review.choices),
        "registrars": [
            r if is_admin(request.user) else {k: r[k] for k in ("id", "name", "api_type")}
            for r in s.RegistrarSerializer(Registrar.objects.filter(is_active=True), many=True).data
        ],
        "templates": s.TemplateSerializer(Template.objects.filter(is_active=True), many=True).data,
    })  # fmt: skip


@api_view(["GET"])
def dashboard(request):
    from .dashboard import cached_build

    days = request.query_params.get("days", "30")
    project = request.query_params.get("project", "")
    project = int(project) if project.isdigit() else None
    return Response(cached_build(int(days) if days.isdigit() else 30, request.user, project))


# --- domains ----------------------------------------------------------------------
class DomainViewSet(viewsets.ModelViewSet):
    serializer_class = s.DomainSerializer
    http_method_names = ["get", "post", "patch", "delete"]

    def get_queryset(self):
        qs = (
            domains_for(self.request.user)
            .select_related(
                "registrar", "site__server", "site__brand", "site__ai_spec", "site__wayback_plan", "project"
            )
            .prefetch_related("tags")
        )
        qs = qs.order_by("name")
        p = self.request.query_params
        if p.get("status"):
            qs = qs.filter(status__in=p["status"].split(","))
        if p.get("site_status"):
            qs = qs.filter(site__status__in=p["site_status"].split(","))
        if p.get("site_kind"):
            qs = qs.filter(site__kind__in=p["site_kind"].split(","))
        if p.get("expiring_days", "").isdigit():
            qs = qs.filter(expires_at__lte=timezone.localdate() + timedelta(days=int(p["expiring_days"])))
        if p.get("source"):
            qs = qs.filter(source=p["source"])
        if p.get("project", "").isdigit():
            qs = qs.filter(project_id=int(p["project"]))
        if p.get("has_site") in ("true", "false"):
            qs = qs.filter(site__isnull=p["has_site"] == "false")
        if p.get("tags"):
            qs = Tag.narrow(qs, p["tags"])
        if p.get("q"):
            q = p["q"].strip()
            qs = qs.filter(Q(name__icontains=q.lower()) | Q(site__brand__brand_name__icontains=q))
        return qs

    def list(self, request, *args, **kwargs):
        """A page of domains, their sites with the last 7 days of traffic (one query for the page)."""
        from apps.traffic.report import week

        page = self.paginate_queryset(self.filter_queryset(self.get_queryset()))
        sites = [d.site.pk for d in page if getattr(d, "site", None) is not None]
        ctx = {**self.get_serializer_context(), "traffic": week(sites)}
        return self.get_paginated_response(s.DomainSerializer(page, many=True, context=ctx).data)

    @action(detail=False, methods=["get"], throttle_classes=[Heavy])
    def export(self, request):
        """The Sites list as CSV: every row the current filters match, not one page of them."""
        rows = self.get_queryset().select_related("site__domain")
        return csv_response("sites", [
            ("Domain", lambda d: d.name), ("Project", lambda d: d.project.name if d.project else None),
            ("Domain status", lambda d: d.status), ("Source", lambda d: d.source),
            ("Registrar", lambda d: d.registrar.name if d.registrar else None),
            ("Expires", lambda d: d.expires_at), ("Auto-renew", lambda d: d.auto_renew),
            ("Site", lambda d: getattr(_site(d), "status", None)),
            ("Site type", lambda d: getattr(_site(d), "kind", None)),
            ("Brand", lambda d: getattr(getattr(_site(d), "brand", None), "brand_name", None)),
            ("Server", lambda d: getattr(getattr(_site(d), "server", None), "name", None)),
            ("Live since", lambda d: getattr(_site(d), "went_live_at", None)), ("Added", lambda d: d.created_at),
            ("Tags", lambda d: ", ".join(t.name for t in d.tags.all())),
        ], rows.iterator(chunk_size=500))  # fmt: skip

    def perform_create(self, serializer):
        project = serializer.validated_data.get("project") or default_project(self.request.user)
        serializer.save(project=project, created_by=self.request.user)

    def perform_destroy(self, instance):
        if instance.status not in (Domain.Status.CANDIDATE, Domain.Status.CHECKED):
            raise serializers.ValidationError("Only candidate/checked domains can be deleted")
        instance.delete()

    @action(detail=False, methods=["post"])
    def bulk_create(self, request):
        ser = s.BulkDomainCreateSerializer(data=request.data, context={"request": request})
        ser.is_valid(raise_exception=True)
        d = ser.validated_data
        names = set(d["names"])
        project = _project(request)
        existing = set(Domain.objects.filter(name__in=names).values_list("name", flat=True))
        Domain.objects.bulk_create([
            Domain(name=n, registrar=d.get("registrar"), source=d["source"], project=project, created_by=request.user)
            for n in sorted(names - existing)
        ])  # fmt: skip
        return Response({"created": len(names - existing), "skipped_existing": sorted(existing)})

    @action(detail=False, methods=["post"])
    def bulk_delete(self, request):
        """Delete the sites on these domains in the background: one delete_domain job each (apps.pipeline.remove).

        everything=True also gives each domain back (name servers, DNS zone) and removes it from the platform,
        with or without a site. Guarded like a single delete: confirm must be "delete <N>".
        -> {"jobs": [...], "kept": [domains without a site that were to stay: nothing to do]}
        """
        domains = list(domains_for(request.user).filter(pk__in=_ids(request)).select_related("site"))
        if request.data.get("confirm", "").strip().lower() != f"delete {len(domains)}":
            return Response({"detail": f'Type "delete {len(domains)}" to confirm'}, status=400)
        everything = bool(request.data.get("everything"))
        kept = sorted(d.name for d in domains if not everything and getattr(d, "site", None) is None)
        jobs = []
        for domain in domains:
            if domain.name not in kept:
                job = create_job("delete_domain", domain, user=request.user, params={"everything": everything})
                enqueue_job(job, queue="deploy")
                job.refresh_from_db()
                jobs.append(job)
        return Response({"jobs": s.JobListSerializer(jobs, many=True).data, "kept": kept})

    @action(detail=False, methods=["get"])
    def matching(self, request):
        """Every row the current filters match, a few fields each (up to MATCHING_MAX): "select all" across pages,
        for the bulk actions."""
        rows = self.get_queryset().select_related(None).prefetch_related(None)
        rows = rows.values("id", "name", "status", "site__id", "site__kind", "site__status")[:MATCHING_MAX]
        return Response([{"id": r["id"], "name": r["name"], "status": r["status"],
                          "site": {"id": r["site__id"], "kind": r["site__kind"], "status": r["site__status"]}
                          if r["site__id"] else None} for r in rows])  # fmt: skip

    @action(detail=False, methods=["post"])
    def tag(self, request):
        """{"ids", "add": [names], "remove": [tag ids]}: on the domains among ids this user may see. A name not yet
        a tag becomes one (Tag.named)."""
        domains = list(domains_for(request.user).filter(pk__in=_ids(request)).values_list("pk", flat=True))
        add, remove = request.data.get("add") or [], request.data.get("remove") or []
        if not isinstance(add, list) or not isinstance(remove, list) or not (add or remove):
            return Response({"detail": "add: tag names, remove: tag ids (lists)"}, status=400)
        through = Domain.tags.through
        try:
            with transaction.atomic():
                tags = [Tag.named(name, request.user) for name in add]
                through.objects.bulk_create([through(domain_id=d, tag_id=t.pk) for d in domains for t in tags],
                                            ignore_conflicts=True)  # fmt: skip
                gone = Tag.visible_to(request.user).filter(pk__in=[int(t) for t in remove if str(t).isdigit()])
                through.objects.filter(domain_id__in=domains, tag__in=gone).delete()
        except DjangoValidationError as exc:
            return Response({"add": exc.messages}, status=400)
        return Response(
            {"domains": len(domains), "tags": s.TagSerializer(Tag.visible_to(request.user), many=True).data}
        )

    @action(detail=False, methods=["post"])
    def move(self, request):
        """{"ids", "project"}: the domains among ids this user may see, with their sites and jobs, into a project
        of theirs (owned or shared). Taking a domain out of its project is that project's owner's (or an admin's),
        as for one domain (serializers._may_move): the others are refused by name."""
        target = projects_for(request.user).filter(pk=request.data.get("project") or 0).first()
        if target is None:
            return Response({"project": ["No such project"]}, status=400)
        moved, refused = [], []
        with transaction.atomic():
            for domain in domains_for(request.user).filter(pk__in=_ids(request)).select_related("project"):
                if domain.project_id == target.pk:
                    continue
                if domain.project is not None and not can_manage(request.user, domain.project):
                    refused.append(domain.name)
                    continue
                moved.append(domain)
            Domain.objects.filter(pk__in=[d.pk for d in moved]).update(project=target, updated_at=timezone.now())
        if moved:
            AuditLog.record(AuditLog.Kind.CONFIG, target, actor=request.user, action="domains_moved",
                            domains=[d.name for d in moved][:500], count=len(moved),
                            sources=sorted({d.project.name for d in moved if d.project}))  # fmt: skip
        return Response({"moved": len(moved), "refused": refused})

    @action(detail=False, methods=["post"])
    def approve_purchase(self, request):
        """Buying domains spends the platform's money: admins only. Operators work with domains already owned."""
        if not is_admin(request.user):
            return Response({"detail": "Only admins approve domain purchases"}, status=status.HTTP_403_FORBIDDEN)
        max_price = Decimal(str(request.data.get("max_price", "15")))
        qs = domains_for(request.user).filter(pk__in=_ids(request),
                                              status__in=[Domain.Status.CANDIDATE, Domain.Status.CHECKED])  # fmt: skip
        n = 0
        for domain in qs:
            approve_purchase(domain, request.user, domain.purchase_price or max_price)
            n += 1
        return Response({"approved": n})


class TagViewSet(viewsets.ModelViewSet):
    """The tags, each with how many of the domains this user may see carry it. Anyone may make one (also by
    tagging, see DomainViewSet.tag); renaming, recolouring and deleting change it for everyone: admins."""

    serializer_class = s.TagSerializer
    pagination_class = None
    http_method_names = ["get", "post", "patch", "delete"]

    def get_permissions(self):
        if self.action in ("partial_update", "destroy"):
            return [AdminWrites()]
        return super().get_permissions()

    def get_queryset(self):
        return Tag.visible_to(self.request.user)

    def list(self, request, *args, **kwargs):
        """With "count": how many of the domains this user may see carry each."""
        counts = dict(Domain.tags.through.objects.filter(domain__in=domains_for(request.user).values("pk"))
                      .values_list("tag_id").annotate(n=Count("domain_id")).order_by())  # fmt: skip
        return Response([{**s.TagSerializer(t).data, "count": counts.get(t.pk, 0)} for t in self.get_queryset()])

    def perform_create(self, serializer):
        serializer.save(created_by=self.request.user)

    def perform_update(self, serializer):
        before = {"name": serializer.instance.name, "color": serializer.instance.color}
        tag = serializer.save()
        AuditLog.record(AuditLog.Kind.CONFIG, tag, actor=self.request.user, action="tag_updated", before=before,
                        after={"name": tag.name, "color": tag.color})  # fmt: skip

    def perform_destroy(self, instance):
        AuditLog.record(AuditLog.Kind.CONFIG, None, actor=self.request.user, action="tag_deleted",
                        tag=instance.name, domains=instance.domains.count())  # fmt: skip
        instance.delete()


# --- sites ------------------------------------------------------------------------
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

        sites = list(sites_for(request.user).filter(pk__in=_ids(request)).select_related("domain"))
        blocked = [f"{site.domain.name}: {reason}" for site in sites if (reason := launch_blocker(site))]
        if blocked:
            return Response({"detail": "; ".join(blocked)}, status=status.HTTP_400_BAD_REQUEST)
        jobs = launch_sites(sites, user=request.user)
        return Response(s.JobListSerializer(jobs, many=True).data)

    @action(detail=False, methods=["post"])
    def redeploy(self, request):
        from apps.pipeline.launch import build_blocker

        sites = list(sites_for(request.user).filter(pk__in=_ids(request)).exclude(server=None).select_related("domain"))
        blocked = [f"{site.domain.name}: {reason}" for site in sites if (reason := build_blocker(site))]
        if blocked:
            return Response({"detail": "; ".join(blocked)}, status=status.HTTP_400_BAD_REQUEST)
        jobs = [_enqueue("redeploy_site", site, request.user, "deploy") for site in sites]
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
            s.JobListSerializer(_enqueue("wayback_analyze", self.get_object(), request.user, "wayback")).data
        )

    @action(detail=True, methods=["post"], url_path="wayback/restore")
    def wayback_restore(self, request, pk=None):
        site = self.get_object()
        ensure_plan(site)
        return Response(s.JobListSerializer(_enqueue("wayback_restore", site, request.user, "wayback")).data)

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
            return _enqueue("wayback_analyze", site, request.user, "wayback")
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
        for site in sites_for(request.user).filter(pk__in=_ids(request)).select_related("domain"):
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


# --- jobs / servers ---------------------------------------------------------------------
class JobViewSet(viewsets.ReadOnlyModelViewSet):
    def get_serializer_class(self):
        return s.JobDetailSerializer if self.action == "retrieve" else s.JobListSerializer

    def _visible(self):
        """The jobs this user may see, in the chosen project if one is."""
        qs = jobs_for(self.request.user)
        project = self.request.query_params.get("project", "")
        if project.isdigit():
            qs = qs.filter(pk__in=jobs_in_project(self.request.user, int(project)).values("pk"))
        return qs

    def get_queryset(self):
        qs = self._visible().select_related("content_type").order_by("-created_at")
        p = self.request.query_params
        if p.get("status"):
            qs = qs.filter(status__in=p["status"].split(","))
        if p.get("job_type"):
            qs = qs.filter(job_type=p["job_type"])
        if p.get("q"):
            qs = qs.filter(object_repr__icontains=p["q"])
        if self.action == "retrieve":
            qs = qs.prefetch_related("steps")
        return qs

    @action(detail=False, methods=["get"], throttle_classes=[Heavy])
    def export(self, request):
        """The Jobs list as CSV, with the current filters."""
        return csv_response("jobs", [
            ("Job", lambda j: j.pk), ("Type", lambda j: j.job_type), ("Object", lambda j: j.object_repr),
            ("Status", lambda j: j.status), ("Started by", lambda j: j.started_by.username if j.started_by else None),
            ("Created", lambda j: j.created_at), ("Finished", lambda j: j.finished_at),
            ("Error", lambda j: (j.error or "")[:1000]),
        ], self.get_queryset().select_related("started_by").iterator(chunk_size=500))  # fmt: skip

    @action(detail=False, methods=["get"])
    def summary(self, request):
        """Counts for the Jobs page tiles: by status now, finished in the last 24 h, and by job type."""
        from django.db.models import Count

        qs = self._visible()
        since = timezone.now() - timedelta(hours=24)
        by_status = dict(qs.order_by().values_list("status").annotate(n=Count("id")))
        recent = dict(qs.filter(finished_at__gte=since).order_by().values_list("status").annotate(n=Count("id")))
        types = qs.order_by().values("job_type").annotate(n=Count("id")).order_by("-n", "job_type")
        return Response({
            "running": by_status.get(Job.Status.RUNNING, 0) + by_status.get(Job.Status.PENDING, 0),
            "waiting": by_status.get(Job.Status.WAITING, 0),
            "failed_24h": recent.get(Job.Status.FAILED, 0),
            "succeeded_24h": recent.get(Job.Status.SUCCEEDED, 0),
            "total": sum(by_status.values()),
            "types": [{"value": t["job_type"], "count": t["n"]} for t in types],
        })  # fmt: skip

    @action(detail=True, methods=["post"])
    def retry(self, request, pk=None):
        job = self.get_object()
        if job.status not in (Job.Status.FAILED, Job.Status.WAITING):
            return Response(
                {"detail": "Only failed or waiting jobs can be retried"}, status=status.HTTP_400_BAD_REQUEST
            )
        reset_step(job, request.data.get("step"))
        if job.dismissed_at:  # failing again shows again
            Job.objects.filter(pk=job.pk).update(dismissed_at=None)
        queue = "wayback" if job.job_type.startswith("wayback") else "provisioning"
        enqueue_job(job, queue=queue)
        job.refresh_from_db()
        return Response(s.JobDetailSerializer(job).data)

    @action(detail=True, methods=["post"])
    def dismiss(self, request, pk=None):
        """A failure seen and dealt with: off the Dashboard's failed jobs (still in the Jobs list)."""
        from .dashboard import forget_cached

        job = self.get_object()
        if job.status != Job.Status.FAILED:
            return Response({"detail": "Only failed jobs can be dismissed"}, status=status.HTTP_400_BAD_REQUEST)
        if job.dismissed_at is None:
            job.dismissed_at = timezone.now()
            job.save(update_fields=["dismissed_at", "updated_at"])
            forget_cached()
        return Response(s.JobListSerializer(job).data)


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
        _enqueue("prepare_server", server, self.request.user, "provisioning")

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
            s.JobListSerializer(_enqueue("prepare_server", self.get_object(), request.user, "provisioning")).data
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
