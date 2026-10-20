"""Authenticated previews of restored archives and built releases.

Archived pages may carry arbitrary third-party JS, and previews are served from the platform's own
origin. Every response therefore carries `Content-Security-Policy: sandbox allow-scripts allow-popups`
(no allow-same-origin): the browser treats the page as an opaque origin, so its scripts cannot read
the operator's cookies or call the platform API.
"""

import mimetypes
import re
from pathlib import Path

from django.conf import settings
from django.http import FileResponse, Http404, HttpResponse, HttpResponseForbidden
from django.views.decorators.clickjacking import xframe_options_sameorigin

from apps.sites.models import Site

SANDBOX_CSP = (
    "sandbox allow-scripts allow-popups allow-forms; default-src 'self' data: 'unsafe-inline'; img-src * data:"
)
ROOT_REL = re.compile(r"""((?:href|src|action)\s*=\s*["'])/(?!/)""", re.I)
CSS_ROOT_REL = re.compile(r"""(url\(\s*["']?)/(?!/)""", re.I)


def _resolve(root: Path, path: str) -> Path:
    root = root.resolve()
    target = (root / path).resolve()
    if target != root and root not in target.parents:
        raise Http404
    if target.is_dir():
        target = target / "index.html"
    if not target.is_file():
        raise Http404
    return target


def _serve(request, root: Path, path: str, rewrite_prefix: str | None = None):
    if not request.user.is_authenticated or not request.user.is_staff:
        return HttpResponseForbidden("Login required")
    target = _resolve(root, path)
    ctype = mimetypes.guess_type(target.name)[0] or "application/octet-stream"
    if rewrite_prefix and ctype in ("text/html", "text/css"):
        text = target.read_text(encoding="utf-8", errors="replace")
        text = ROOT_REL.sub(lambda m: m.group(1) + rewrite_prefix, text)
        text = CSS_ROOT_REL.sub(lambda m: m.group(1) + rewrite_prefix, text)
        response = HttpResponse(text, content_type=f"{ctype}; charset=utf-8")
    else:
        response = FileResponse(target.open("rb"), content_type=ctype)
    response["Content-Security-Policy"] = SANDBOX_CSP
    response["X-Content-Type-Options"] = "nosniff"
    response["Cache-Control"] = "no-store"
    return response


@xframe_options_sameorigin
def wayback_preview(request, site_id: int, path: str = ""):
    site = Site.objects.filter(pk=site_id).select_related("wayback_plan").first()
    plan = getattr(site, "wayback_plan", None) if site else None
    if not plan or not plan.output_dir:
        raise Http404
    return _serve(request, Path(plan.output_dir), path)


@xframe_options_sameorigin
def build_preview(request, site_id: int, path: str = ""):
    """Latest built release of the site (generated or restored), as it would be deployed."""
    site = Site.objects.filter(pk=site_id).select_related("domain").first()
    if site is None:
        raise Http404
    builds = settings.BUILD_ROOT / site.domain.name
    release = site.current_release or (max(p.name for p in builds.iterdir()) if builds.is_dir() else "")
    if not release:
        raise Http404
    return _serve(request, builds / release, path, rewrite_prefix=f"/preview/sites/{site_id}/build/")
