"""Jobs: the list, one job with its steps and log, retry, cancel and dismiss."""

from datetime import timedelta

from django.db.models import Count
from django.utils import timezone
from rest_framework import status, viewsets
from rest_framework.decorators import action
from rest_framework.response import Response

from apps.core.jobs import guess_queue, reset_step
from apps.core.models import Job
from apps.core.tasks import enqueue_job
from apps.projects.access import (
    jobs_for,
    jobs_in_project,
)

from . import serializers as s
from .export import csv_response
from .permissions import Heavy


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
        enqueue_job(job, queue=job.queue or guess_queue(job))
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
