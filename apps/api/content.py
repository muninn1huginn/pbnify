"""The Content editor's API: the pages of one site, whatever made them (apps.cms.sources).

    GET  sites/<id>/content/                    the source (kind, what it can do, may I publish) and its pages
    GET  sites/<id>/content/page/?path=/a/      one page: the document, its status, notes, revisions
    PUT  sites/<id>/content/page/?path=/a/      save {document, base, note} → the page
    GET  sites/<id>/content/revisions/?path=    every revision with its document (history, compare)
    POST sites/<id>/content/restore/            {path, revision} → a new revision from an old one
    POST sites/<id>/content/discard/            {path}: drop the draft (restored sites)
    POST sites/<id>/content/revert/             {path}: back to the page as restored (a draft)
    POST sites/<id>/content/publish/            {paths: [] = every draft} → {published, job}
    POST sites/<id>/content/preview/            → {url} of the site with the drafts in it
    GET  sites/<id>/content/css/                a restored or migrated site's own CSS: its draft, status, history
    PUT  sites/<id>/content/css/                save {css, base, note} → the CSS (refused whole with its problems)
    POST sites/<id>/content/css/restore/        {revision} → a new draft from an old one
    POST sites/<id>/content/css/publish/        the draft becomes the site's (a site on line is rebuilt)
    POST sites/<id>/content/css/ai/             {prompt, key} → an AI Editor run proposing the CSS (202)
    GET  sites/<id>/content/css/ai/<run>/       the run: its summary, the CSS's diff, the proposed CSS
    POST sites/<id>/content/css/ai/<run>/<action>/  apply (the CSS's next draft) | discard | cancel

A page is named by its URL path, the same for both kinds. Who may see a site may edit its content; publishing
asks for more (the source says what).
"""

from django.core.exceptions import ValidationError
from django.http import Http404
from rest_framework.decorators import api_view
from rest_framework.response import Response

from apps.cms import sitecss
from apps.cms.sources import NoContent, source_for

from .aigen import _guarded
from .common import bad, visible_site

PAGE_SIZE = 50


def _source(request, site_id):
    return source_for(visible_site(request, site_id))


def _path(request) -> str:
    path = request.query_params.get("path") or request.data.get("path") or ""
    return path if path.startswith("/") else "/" + path


def _call(request, site_id, fn):
    """The site first (someone else's: 404 before anything is read from the request), then the source's work."""
    try:
        source = _source(request, site_id)
    except NoContent as exc:
        return bad(exc, 409)
    return _guarded(lambda: Response(fn(source)))


@api_view(["GET"])
def content(request, site_id: int):
    p = request.query_params
    page = max(1, int(p["page"])) if p.get("page", "").isdigit() else 1

    def listing(source):
        rows, total = source.pages(q=p.get("q", ""), status=p.get("status", ""), offset=(page - 1) * PAGE_SIZE,
                                   limit=PAGE_SIZE)  # fmt: skip
        return {"source": source.capabilities.as_dict(), "can_publish": source.can_publish(request.user),
                "pages": rows, "total": total, "page": page, "page_size": PAGE_SIZE}  # fmt: skip

    return _call(request, site_id, listing)


@api_view(["GET", "PUT"])
def page(request, site_id: int):
    path = _path(request)
    if request.method == "GET":
        return _call(request, site_id, lambda s: s.open(path))
    base = request.data.get("base")
    return _call(request, site_id, lambda s: s.save(path, request.data.get("document") or {}, request.user,
                                                    base=base if isinstance(base, int) else None,
                                                    note=str(request.data.get("note") or "")))  # fmt: skip


@api_view(["GET"])
def revisions(request, site_id: int):
    path = _path(request)
    return _call(request, site_id, lambda s: {"revisions": s.revisions(path)})


@api_view(["POST"])
def restore(request, site_id: int):
    path, revision = _path(request), request.data.get("revision")

    def run(source):
        if not isinstance(revision, int):
            raise ValidationError("revision is the id of a revision")
        return source.restore(path, revision, request.user)

    return _call(request, site_id, run)


@api_view(["POST"])
def discard(request, site_id: int):
    path = _path(request)
    return _call(request, site_id, lambda s: s.discard(path, request.user))


@api_view(["POST"])
def revert(request, site_id: int):
    path = _path(request)
    return _call(request, site_id, lambda s: s.revert(path, request.user))


@api_view(["POST"])
def publish(request, site_id: int):
    paths = request.data.get("paths") or []

    def run(source):
        if not isinstance(paths, list) or not all(isinstance(x, str) for x in paths):
            raise ValidationError("paths is a list of page paths (empty: every draft)")
        return source.publish(paths, request.user)

    return _call(request, site_id, run)


@api_view(["POST"])
def preview(request, site_id: int):
    return _call(request, site_id, lambda s: {"url": s.preview_url()})


def _restored(source):
    """The site's CSS is a restored or migrated site's: an AI site's look is its design (the Visual Editor's)."""
    if source.capabilities.kind != "wayback":
        raise ValidationError("An AI site's look is changed in its design, not here")
    return source


@api_view(["GET", "PUT"])
def css(request, site_id: int):
    if request.method == "GET":
        return _call(request, site_id, lambda s: sitecss.state(_restored(s).site))
    base = request.data.get("base")
    return _call(request, site_id, lambda s: sitecss.save(_restored(s).site, request.data.get("css") or "",
                                                          request.user, base=base if isinstance(base, int) else None,
                                                          note=str(request.data.get("note") or "")))  # fmt: skip


@api_view(["POST"])
def css_restore(request, site_id: int):
    revision = request.data.get("revision")

    def run(source):
        if not isinstance(revision, int):
            raise ValidationError("revision is the id of a revision")
        return sitecss.restore(_restored(source).site, revision, request.user)

    return _call(request, site_id, run)


@api_view(["POST"])
def css_publish(request, site_id: int):
    return _call(request, site_id, lambda s: sitecss.publish(_restored(s).site, request.user,
                                                             can_publish=s.can_publish(request.user)))  # fmt: skip


@api_view(["POST"])
def css_ai(request, site_id: int):
    from apps.cms import sitecss_ai

    from .aieditor import run_json

    site = visible_site(request, site_id)
    return _guarded(lambda: Response(run_json(sitecss_ai.start(site, str(request.data.get("prompt") or ""),
                                                               request.user, key=str(request.data.get("key") or ""))),
                                     status=202))  # fmt: skip


@api_view(["GET"])
def css_ai_run(request, site_id: int, run_id: int):
    from .aieditor import run_json

    return Response(run_json(_css_run(request, site_id, run_id)))


@api_view(["POST"])
def css_ai_action(request, site_id: int, run_id: int, action: str):
    from apps.aieditor import services as runs
    from apps.cms import sitecss_ai

    from .aieditor import run_json

    run = _css_run(request, site_id, run_id)
    if action == "apply":
        return _guarded(lambda: Response(sitecss_ai.apply(run, request.user)))
    act = {"discard": runs.discard, "cancel": runs.cancel}.get(action)
    if act is None:
        raise Http404("No such action")
    return _guarded(lambda: Response(run_json(act(run, request.user))))


def _css_run(request, site_id: int, run_id: int):
    from django.shortcuts import get_object_or_404

    from apps.aieditor.models import EditRun
    from apps.cms.sitecss_ai import ENGINE

    qs = EditRun.objects.select_related("site__domain", "created_by", "applied_by", "prompt_version")
    return get_object_or_404(qs, pk=run_id, site=visible_site(request, site_id), engine=ENGINE)
