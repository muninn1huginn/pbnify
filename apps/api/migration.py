"""A site's Migration tab (apps.migration): start with the declaration, scan, pick pages, import, preview,
approve. Everything on a site the user may see; approving for deploy is an admin's, as an AI release's is."""

from django.core.exceptions import ValidationError
from django.db.models import Q
from django.shortcuts import get_object_or_404
from rest_framework import status
from rest_framework.decorators import api_view, permission_classes
from rest_framework.response import Response

from apps.core.models import Job
from apps.migration import services
from apps.migration.models import ATTESTATION_TEXT, MigrationJob, MigrationPage
from apps.projects.access import sites_for

from .permissions import IsAdmin
from .preview import preview_url

PAGE_SIZE = 100


def _site(request, pk):
    return get_object_or_404(sites_for(request.user).select_related("domain"), pk=pk)


def _job(request, pk) -> MigrationJob:
    return get_object_or_404(MigrationJob.objects.select_related("site__domain"), site=_site(request, pk))


def _bad(exc: ValidationError) -> Response:
    detail = exc.message_dict if hasattr(exc, "error_dict") else {"detail": exc.messages}
    return Response(detail, status=status.HTTP_400_BAD_REQUEST)


def job_json(job: MigrationJob) -> dict:
    pages = job.pages.values("status", "selected")
    task = (Job.objects.filter(job_type__in=[services.SCAN, services.IMPORT], object_id=str(job.site_id),
                               content_type__model="site").order_by("-created_at").first())  # fmt: skip
    return {
        "site": job.site_id, "source_url": job.source_url, "source_host": job.source_host, "mode": job.mode,
        "max_pages": job.max_pages, "status": job.status, "error": job.error, "analysis": job.analysis,
        "attested_by": job.attested_by.username if job.attested_by else None, "attested_at": job.attested_at,
        "pages": {"found": len(pages), "saved": sum(p["status"] == "saved" for p in pages),
                  "failed": sum(p["status"] == "failed" for p in pages),
                  "selected": sum(p["selected"] and p["status"] == "saved" for p in pages)},
        "assets": {"saved": job.assets.filter(ok=True).count(), "failed": job.assets.filter(ok=False).count()},
        "bytes_downloaded": job.bytes_downloaded, "snapshot_hash": job.snapshot_hash,
        "artifact_hash": job.artifact_hash, "approved_hash": job.approved_hash, "report": job.report,
        "approved_by": job.approved_by.username if job.approved_by else None, "approved_at": job.approved_at,
        "preview": preview_url(job.site_id, "migration") if job.artifact_hash else None,
        "task": {"id": task.pk, "type": task.job_type, "status": task.status, "error": task.error} if task else None,
    }  # fmt: skip


@api_view(["GET"])
def migration(request, pk: int):
    """The site's migration, or {"migration": null, "attestation": the text to confirm} before one starts."""
    site = _site(request, pk)
    job = MigrationJob.objects.filter(site=site).select_related("site__domain", "attested_by", "approved_by").first()
    return Response({"migration": job_json(job) if job else None, "attestation": ATTESTATION_TEXT})


@api_view(["POST"])
def migration_start(request, pk: int):
    """{"source_url", "attested": true, "mode": "full"|"selected", "max_pages"}: a new migration of this site."""
    site = _site(request, pk)
    d = request.data
    try:
        job = services.start(site, request.user, source_url=str(d.get("source_url") or ""),
                             attested=d.get("attested") is True, mode=d.get("mode") or "full",
                             max_pages=d.get("max_pages") or 200)  # fmt: skip
    except ValidationError as exc:
        return _bad(exc)
    return Response(job_json(job), status=status.HTTP_201_CREATED)


@api_view(["GET"])
def migration_pages(request, pk: int):
    """?q=&status=&page=: the pages found, 100 a page."""
    job = _job(request, pk)
    rows = job.pages.all()
    if q := request.query_params.get("q", "").strip():
        rows = rows.filter(Q(url__icontains=q) | Q(path__icontains=q))
    if st := request.query_params.get("status"):
        rows = rows.filter(status=st)
    page = max(1, int(request.query_params["page"])) if request.query_params.get("page", "").isdigit() else 1
    return Response({"count": rows.count(), "results": list(
        rows.values("id", "url", "path", "status", "selected", "http_status", "size", "error")
        [(page - 1) * PAGE_SIZE : page * PAGE_SIZE])})  # fmt: skip


@api_view(["POST"])
def migration_select(request, pk: int):
    """{"ids": [...], "selected": bool} or {"all": true, "selected": bool}: which pages the site gets."""
    job = _job(request, pk)
    on = bool(request.data.get("selected"))
    if request.data.get("all") is True:
        n = job.pages.filter(status=MigrationPage.Status.SAVED).update(selected=on)
    else:
        ids = [int(i) for i in request.data.get("ids") or [] if str(i).isdigit()]
        n = services.select(job, ids, on)
    return Response({"changed": n})


@api_view(["POST"])
def migration_import(request, pk: int):
    """Import the selected pages up to a build (steps already done are not redone)."""
    job = _job(request, pk)
    try:
        task = services.run(job, request.user, services.IMPORT)
    except ValidationError as exc:
        return _bad(exc)
    return Response({"job": task.pk, "status": task.status}, status=status.HTTP_202_ACCEPTED)


@api_view(["POST"])
@permission_classes([IsAdmin])
def migration_approve(request, pk: int):
    """{"accept_incomplete": bool}: the last build is the one the site deploys (Launch or Redeploy after)."""
    job = _job(request, pk)
    try:
        job = services.approve(job, request.user, accept_incomplete=request.data.get("accept_incomplete") is True)
    except ValidationError as exc:
        return _bad(exc)
    return Response(job_json(job))
