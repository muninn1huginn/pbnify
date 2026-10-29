"""What the API modules share: the site a person may see, a service's refusal as an answer (never a 500), the ids
and the project a request names, and a job started from one."""

from django.core.exceptions import PermissionDenied, ValidationError
from django.shortcuts import get_object_or_404
from rest_framework import serializers, status
from rest_framework.response import Response

from apps.core.jobs import create_job
from apps.core.tasks import enqueue_job
from apps.projects.access import default_project, projects_for, sites_for
from apps.sites.models import Site


def visible_site(request, pk, *related: str) -> Site:
    """The site with its domain (and `related`), if the person may see it; 404 otherwise."""
    return get_object_or_404(sites_for(request.user).select_related("domain", *related), pk=pk)


def bad(errors, code: int = status.HTTP_400_BAD_REQUEST) -> Response:
    """{"detail": one readable line, "errors": the same, structured (per field when there are fields)}."""
    if isinstance(errors, ValidationError):
        errors = errors.message_dict if hasattr(errors, "error_dict") else errors.messages
    if isinstance(errors, dict):
        detail = "; ".join(f"{k}: {' '.join(map(str, v)) if isinstance(v, list) else v}" for k, v in errors.items())
    elif isinstance(errors, list):
        detail = " ".join(map(str, errors))
    else:
        detail = str(errors)
    return Response({"detail": detail, "errors": errors}, status=code)


def guarded(fn, *, refused: tuple = (), unavailable: tuple = (), unavailable_as: str = "Unavailable") -> Response:
    """fn()'s answer, or why the service would not: not allowed 403, refused 400 (a ValidationError, or one of
    `refused`), an outside service down 503 (one of `unavailable`, told as "<unavailable_as>: <why>")."""
    try:
        return fn()
    except PermissionDenied as exc:
        return bad(str(exc) or "Not allowed", status.HTTP_403_FORBIDDEN)
    except ValidationError as exc:
        return bad(exc)
    except refused as exc:
        return bad(str(exc))
    except unavailable as exc:
        return bad(f"{unavailable_as}: {exc}", status.HTTP_503_SERVICE_UNAVAILABLE)


class IdsSerializer(serializers.Serializer):
    ids = serializers.ListField(child=serializers.IntegerField(), min_length=1, max_length=5000)


MATCHING_MAX = 5000  # IdsSerializer's limit: what a bulk action takes at once


def request_ids(request) -> list[int]:
    ser = IdsSerializer(data=request.data)
    ser.is_valid(raise_exception=True)
    return ser.validated_data["ids"]


def request_project(request):
    """The project named in the request (one the user may see), or the user's default one."""
    pid = request.data.get("project")
    if pid in (None, ""):
        return default_project(request.user)
    project = projects_for(request.user).filter(pk=pid).first()
    if project is None:
        raise serializers.ValidationError({"project": "No such project"})
    return project


def start_job(job_type, target, user, queue):
    job = create_job(job_type, target, user=user)
    enqueue_job(job, queue=queue)
    job.refresh_from_db()
    return job
