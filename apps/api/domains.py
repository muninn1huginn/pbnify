"""Domains and their tags."""

from datetime import timedelta
from decimal import Decimal

from django.core.exceptions import ValidationError as DjangoValidationError
from django.db import transaction
from django.db.models import Count, Q
from django.utils import timezone
from rest_framework import serializers, status, viewsets
from rest_framework.decorators import action
from rest_framework.response import Response

from apps.core.jobs import create_job
from apps.core.models import AuditLog
from apps.core.tasks import enqueue_job
from apps.domains.models import Domain, Registrar, Tag
from apps.pipeline.launch import approve_purchase
from apps.projects.access import (
    can_manage,
    default_project,
    domains_for,
    is_admin,
    projects_for,
)

from . import serializers as s
from .common import MATCHING_MAX, request_ids, request_project
from .export import csv_response
from .permissions import AdminWrites, Heavy


def _site(domain):
    return getattr(domain, "site", None)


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
        project = request_project(request)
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
        domains = list(domains_for(request.user).filter(pk__in=request_ids(request)).select_related("site"))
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
    def in_registrar(self, request):
        """?registrar=<id>[&q=][&fresh=1]: the domains in that registrar account a new site can go on (no site on
        the platform; tracked ones only in the person's projects), from its API, cached a few minutes."""
        from apps.domains.account import free_domains

        registrar = Registrar.objects.filter(pk=request.query_params.get("registrar") or 0, is_active=True).first()
        if registrar is None:
            return Response({"detail": "No such registrar"}, status=status.HTTP_404_NOT_FOUND)
        return Response(free_domains(registrar, request.user, q=request.query_params.get("q", ""),
                                     fresh=request.query_params.get("fresh") == "1"))  # fmt: skip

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
        domains = list(domains_for(request.user).filter(pk__in=request_ids(request)).values_list("pk", flat=True))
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
            for domain in domains_for(request.user).filter(pk__in=request_ids(request)).select_related("project"):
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
        qs = domains_for(request.user).filter(pk__in=request_ids(request),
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
