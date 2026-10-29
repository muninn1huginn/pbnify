"""What the console's forms choose from (statuses, niches, registrars, templates), and the Dashboard."""

from django.conf import settings
from rest_framework.decorators import api_view
from rest_framework.response import Response

from apps.core.models import Job
from apps.domains.models import Domain, Registrar
from apps.projects.access import (
    is_admin,
)
from apps.sites.models import CosmeticNiche, Site, Template
from apps.wayback.models import WaybackSnapshotPlan

from . import serializers as s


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
