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
from apps.wayback.sanitize import CSS_URL, css_url

SANDBOX_CSP = (
    "sandbox allow-scripts allow-popups allow-forms; default-src 'self' data: 'unsafe-inline'; img-src * data:"
)
# The Visual Editor's canvas (an AI site in editor mode, apps.visualeditor): the console reaches into it, so it is
# the platform's own origin, and therefore runs nothing: no script of any kind, no handler, no form submits.
CANVAS_CSP = (
    "sandbox allow-same-origin; default-src 'self' data: 'unsafe-inline'; script-src 'none'; img-src * data:; "
    "form-action 'none'"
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


STYLESHEET = re.compile(r"""<link\b[^>]*\brel\s*=\s*["']?stylesheet["']?[^>]*>""", re.I)
HREF = re.compile(r"""\bhref\s*=\s*["']([^"']+)["']""", re.I)


def _inline_stylesheets(root: Path, page_dir: str, html: str) -> str:
    """The site's own stylesheets go into the page as <style>: some browsers (Zen) left the sandboxed preview
    without its stylesheet while the same file loaded fine on its own. Our builds only; url()s are rebased."""

    def inline(m):
        href = HREF.search(m.group(0))
        if not href or re.match(r"[a-z][a-z0-9+.-]*:|//", href.group(1), re.I):
            return m.group(0)  # another site's stylesheet: left as it is
        css_path = posixpath.normpath(posixpath.join(page_dir, href.group(1).split("?")[0].split("#")[0]))
        try:
            css = _resolve(root, css_path).read_text(encoding="utf-8", errors="replace")
        except Http404:
            return m.group(0)
        css_dir = posixpath.dirname(css_path)

        def rebase(u):
            url = css_url(u)[1].strip()
            if not url or re.match(r"[a-z][a-z0-9+.-]*:|//|#|%23", url, re.I):
                return u.group(0)
            target = url[1:] if url.startswith("/") else posixpath.normpath(posixpath.join(css_dir, url))
            return f'url("{_relative(target, page_dir)}")'

        css = CSS_URL.sub(rebase, css).replace("</style", "<\\/style")
        return f"<style>\n{css}\n</style>"

    return STYLESHEET.sub(inline, html)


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


def _serve(request, root: Path, path: str, rewrite_root: bool = False, transform=None, csp: str = SANDBOX_CSP,
           extra=None):  # fmt: skip
    """`transform(rel, text)`: a page as something else shows it (the Content editor's drafts), or None. `extra(rel)`:
    a file the site does not have that the transformed pages show (a library image), or None."""
    try:
        target = _resolve(root, path)
    except Http404:
        if extra is None or (target := extra(path)) is None or not target.is_file():
            raise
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
        if ctype == "text/html":
            text = _inline_stylesheets(root, page_dir, text)
        response = HttpResponse(text, content_type=f"{ctype}; charset=utf-8")
    elif transform is not None and ctype == "text/html":
        text = target.read_text(encoding="utf-8", errors="replace")
        response = HttpResponse(transform(target.relative_to(root.resolve()).as_posix(), text),
                                content_type=f"{ctype}; charset=utf-8")  # fmt: skip
    else:
        response = FileResponse(target.open("rb"), content_type=ctype)
    response["Content-Security-Policy"] = csp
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


def link_preview_url(placement_id: int, *, before: bool = False) -> str:
    """A preview of one link placement: the donor built with its current revision, or (before) without it."""
    token = signing.dumps({"s": placement_id, "k": "linkbase" if before else "link"}, salt=SALT, compress=True)
    return f"/preview/{token}/"


def _link_root(placement_id: int, which: str = "root") -> Path:
    from apps.linkplacement.models import Placement

    placement = Placement.objects.filter(pk=placement_id).first()
    root = Path((placement.preview or {}).get(which) or "") if placement else None
    allowed = Path(settings.LINK_PREVIEW_ROOT).resolve()
    if root is None or not root.is_dir() or allowed not in root.resolve().parents:
        raise Http404
    return root


def content_preview_url(site_id: int) -> str:
    """A restored site as the Content editor's drafts would make it (each page with its draft, else as published)."""
    token = signing.dumps({"s": site_id, "k": "content"}, salt=SALT, compress=True)
    return f"/preview/{token}/"


def content_ai_preview_url(site_id: int, build: str) -> str:
    """An AI site's next release as the Content editor built it (apps.cms.ai.AiSource.preview_url)."""
    token = signing.dumps({"s": site_id, "k": "content_ai", "b": build}, salt=SALT, compress=True)
    return f"/preview/{token}/"


def canvas_url(site_id: int, build: str) -> str:
    """An AI site built in editor mode for the Visual Editor's canvas (apps.cms.ai.AiSource.editor_canvas)."""
    token = signing.dumps({"s": site_id, "k": "canvas", "b": build}, salt=SALT, compress=True)
    return f"/preview/{token}/"


def content_edit_preview_url(site_id: int, edit: int) -> str:
    """The Content preview with one page as an AI Editor proposal (apps.aieditor.EditRun), read when served."""
    token = signing.dumps({"s": site_id, "k": "content_edit", "e": edit}, salt=SALT, compress=True)
    return f"/preview/{token}/"


def content_link_preview_url(site_id: int, suggestion: int) -> str:
    """The Content preview with one page as an Internal Linking proposal would make it, read when served."""
    token = signing.dumps({"s": site_id, "k": "content_link", "l": suggestion}, salt=SALT, compress=True)
    return f"/preview/{token}/"


def _content_transform(site_id: int, edit: int | None = None, link: int | None = None):
    from apps.cms import images, restored, sitecss
    from apps.cms.overlay import apply_page, draft_of
    from apps.cms.placements import with_placements

    site = Site.objects.get(pk=site_id)
    proposal = None
    if edit is not None:
        from apps.aieditor.models import EditRun

        run = EditRun.objects.filter(pk=edit, site=site).exclude(proposed={}).first()
        if run is None:
            raise Http404
        proposal = (restored.file_of(run.path), run.proposed)
    if link is not None:
        from django.core.exceptions import ValidationError

        from apps.interlinking.engine import proposed_document
        from apps.interlinking.models import LinkSuggestion

        s = LinkSuggestion.objects.filter(pk=link, site=site).first()
        if s is None:
            raise Http404
        try:
            proposal = (restored.file_of(s.source_path), proposed_document(s))
        except ValidationError as exc:
            raise Http404 from exc

    def transform(rel: str, text: str) -> str:
        if proposal is not None and rel == proposal[0]:
            result = restored.apply(text, proposal[1], restored.read(text)[1])
            text = text if result.problems else result.text
        elif (revision := draft_of(site, rel)) is not None:
            result = apply_page(text, revision)
            text = text if result.problems else result.text
        text = images.localized(site, rel, text)[0]  # the library's images at the site's copies, as a build
        text = sitecss.inline(site, text)  # the draft CSS, after the page's own styles
        return with_placements(site, rel, text)  # the order of a deploy's build: content, then placements

    return transform


def _content_images(site_id: int):
    from apps.cms.images import file_for

    site = Site.objects.get(pk=site_id)
    return lambda rel: file_for(site, rel)


def _content_root(site_id: int) -> Path:
    """What a restored or migrated site's edits are made on: the restored archive, or the approved migration."""
    site = Site.objects.filter(pk=site_id).first()
    if site is not None and site.kind == Site.Kind.MIGRATED:
        from apps.migration.build import artifact_dir
        from apps.migration.models import MigrationJob

        job = MigrationJob.objects.filter(site_id=site_id).first()
        if job is None or not job.approved_hash or not artifact_dir(job, job.approved_hash).is_dir():
            raise Http404
        return artifact_dir(job, job.approved_hash)
    return _wayback_root(site_id)


def _content_ai_root(site_id: int, build: str) -> Path:
    from apps.cms.ai import preview_root

    site = Site.objects.filter(pk=site_id).first()
    if site is None or not re.fullmatch(r"[0-9a-f]{16}", build or ""):
        raise Http404
    root = preview_root(site) / build
    if not root.is_dir():
        raise Http404
    return root


def _wayback_root(site_id: int) -> Path:
    site = Site.objects.filter(pk=site_id).select_related("wayback_plan").first()
    plan = getattr(site, "wayback_plan", None) if site else None
    if not plan or not plan.output_dir:
        raise Http404
    return plan.output_path


def _migration_root(site_id: int) -> Path:
    """A migrated site's last build (the one to approve): what the deploy will copy once approved."""
    from apps.migration.build import artifact_dir
    from apps.migration.models import MigrationJob

    job = MigrationJob.objects.filter(site_id=site_id).first()
    if job is None or not job.artifact_hash or not artifact_dir(job, job.artifact_hash).is_dir():
        raise Http404
    return artifact_dir(job, job.artifact_hash)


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
    if data["k"] in ("content", "content_edit", "content_link"):
        transform = _content_transform(data["s"], data.get("e"), data.get("l"))
        return _serve(request, _content_root(data["s"]), path, transform=transform, extra=_content_images(data["s"]))
    if data["k"] == "content_ai":
        return _serve(request, _content_ai_root(data["s"], data.get("b", "")), path, rewrite_root=True)
    if data["k"] == "canvas":
        return _serve(request, _content_ai_root(data["s"], data.get("b", "")), path, rewrite_root=True, csp=CANVAS_CSP)
    if data["k"] == "migration":
        return _serve(request, _migration_root(data["s"]), path, rewrite_root=True)
    if data["k"] == "build":
        return _serve(request, _build_root(data["s"]), path, rewrite_root=True)
    if data["k"] == "aigen":
        return _serve(request, _aigen_root(data["s"]), path, rewrite_root=True)
    if data["k"] in ("link", "linkbase"):
        root = _link_root(data["s"], "base" if data["k"] == "linkbase" else "root")
        return _serve(request, root, path, rewrite_root=True)
    raise Http404
