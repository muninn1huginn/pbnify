"""Previews of restored archives and built releases.

Archived pages may carry arbitrary third-party JS, and previews are served from the platform's own
origin. Every response therefore carries `Content-Security-Policy: sandbox ...` without
allow-same-origin: the browser treats the page as an opaque origin, so its scripts cannot read the
operator's cookies or call the platform API.

Because a sandboxed document is cross-site for cookie purposes, its CSS/images would not get the
session cookie. Access is therefore granted by a short-lived signed token in the URL path, issued by
the authenticated API (preview_urls on the site detail), instead of by the session.
"""

import mimetypes
import posixpath
import re
from pathlib import Path

from django.conf import settings
from django.core import signing
from django.http import FileResponse, Http404, HttpResponse, HttpResponseRedirect
from django.views.decorators.clickjacking import xframe_options_sameorigin

from apps.domains.models import domain_dir
from apps.sites.models import Site

SANDBOX_CSP = (
    "sandbox allow-scripts allow-popups allow-forms; default-src 'self' data: 'unsafe-inline'; img-src * data:"
)
ROOT_REL = re.compile(r"""((?:href|src|action)\s*=\s*["'])/(?!/)([^"']*)""", re.I)
CSS_ROOT_REL = re.compile(r"""(url\(\s*["']?)/(?!/)([^"')]*)""", re.I)


def _relative(target: str, page_dir: str) -> str:
    """A site-root path ("css/a.css", "" for the home page) as seen from page_dir ("blog/post/", "" at the root)."""
    path, sep, rest = target.partition("?") if "?" in target else target.partition("#")
    rel = posixpath.relpath(path or ".", page_dir.rstrip("/") or ".")
    if path.endswith("/") or not path:
        rel = rel.rstrip("/") + "/" if rel != "." else "./"
    return rel + sep + rest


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


SALT = "pbnify.preview"
TOKEN_MAX_AGE = 12 * 3600


def preview_url(site_id: int, source: str) -> str:
    token = signing.dumps({"s": site_id, "k": source}, salt=SALT, compress=True)
    return f"/preview/{token}/"


def _serve(request, root: Path, path: str, rewrite_root: bool = False):
    target = _resolve(root, path)
    is_dir = target.name == "index.html" and not path.endswith(("/", "index.html"))
    if rewrite_root and path and is_dir:
        return HttpResponseRedirect(request.path + "/")  # a directory: its relative links start from the slash
    ctype = mimetypes.guess_type(target.name)[0] or "application/octet-stream"
    if rewrite_root and ctype in ("text/html", "text/css"):
        # Site-root links ("/styles.css") become relative to this file, as in a restored archive: the preview
        # lives under /preview/<token>/, and relative URLs load in the sandboxed page in every browser.
        page_dir = path if path.endswith("/") else posixpath.dirname(path)
        text = target.read_text(encoding="utf-8", errors="replace")
        text = ROOT_REL.sub(lambda m: m.group(1) + _relative(m.group(2), page_dir), text)
        text = CSS_ROOT_REL.sub(lambda m: m.group(1) + _relative(m.group(2), page_dir), text)
        response = HttpResponse(text, content_type=f"{ctype}; charset=utf-8")
    else:
        response = FileResponse(target.open("rb"), content_type=ctype)
    response["Content-Security-Policy"] = SANDBOX_CSP
    response["X-Content-Type-Options"] = "nosniff"
    response["X-Robots-Tag"] = "noindex, nofollow"
    response["Cache-Control"] = "no-store"
    return response


def aigen_preview_url(release_id: int) -> str:
    """A preview of one AI Generator release build: exactly the files an approver approves."""
    token = signing.dumps({"s": release_id, "k": "aigen"}, salt=SALT, compress=True)
    return f"/preview/{token}/"


def _aigen_root(release_id: int) -> Path:
    from apps.aigen.models import SiteRelease

    release = SiteRelease.objects.filter(pk=release_id).first()
    if release is None or not release.build_path or not Path(release.build_path).is_dir():
        raise Http404
    return Path(release.build_path)


def _wayback_root(site_id: int) -> Path:
    site = Site.objects.filter(pk=site_id).select_related("wayback_plan").first()
    plan = getattr(site, "wayback_plan", None) if site else None
    if not plan or not plan.output_dir:
        raise Http404
    return Path(plan.output_dir)


def _build_root(site_id: int) -> Path:
    """Latest built release of the site (generated or restored), as it would be deployed."""
    site = Site.objects.filter(pk=site_id).select_related("domain").first()
    if site is None:
        raise Http404
    builds = domain_dir(settings.BUILD_ROOT, site.domain.name)
    release = site.current_release or (max(p.name for p in builds.iterdir()) if builds.is_dir() else "")
    if not release or not (builds / release).is_dir():
        raise Http404
    return builds / release


@xframe_options_sameorigin
def preview(request, token: str, path: str = ""):
    try:
        data = signing.loads(token, salt=SALT, max_age=TOKEN_MAX_AGE)
    except signing.BadSignature as exc:  # includes SignatureExpired
        raise Http404 from exc
    if data["k"] == "wayback":
        return _serve(request, _wayback_root(data["s"]), path)
    if data["k"] == "build":
        return _serve(request, _build_root(data["s"]), path, rewrite_root=True)
    if data["k"] == "aigen":
        return _serve(request, _aigen_root(data["s"]), path, rewrite_root=True)
    raise Http404
