"""The Visual Editor's API (apps.visualeditor). History, restore and publishing are the Content editor's endpoints
(content/revisions, content/restore, content/publish): the same revisions.

    GET  sites/<id>/visual-editor/                  support (native | limited | unsupported), schema, pages
    GET  sites/<id>/visual-editor/page/?path=/a/    the page's document (schema_version 1) and its revision
    PUT  sites/<id>/visual-editor/page/?path=/a/    {document, base} → the page saved as its next revision
    POST sites/<id>/visual-editor/render/           {blocks} → {blocks: {id: html}, css}: the canvas's live update
    POST sites/<id>/visual-editor/canvas/           → {url}: the site in editor mode, as saved
    GET  sites/<id>/visual-editor/design/           the site's design tokens: set, shown, allowed, history
    PUT  sites/<id>/visual-editor/design/           {changes, base} → the design's next revision (every page)
    POST sites/<id>/visual-editor/design/restore/   {revision, base} → an earlier design back

Who may see a site may edit its content, as in Content.
"""

from rest_framework.decorators import api_view
from rest_framework.response import Response

from apps.cms.sources import NoContent
from apps.visualeditor import services

from .aigen import _bad, _guarded, _site
from .content import _path

PAGE_SIZE = 500


def _call(fn):
    """A site the editor cannot edit: 409 with the reason; other refusals: 400/403 (_guarded)."""

    def run():
        try:
            return fn()
        except NoContent as exc:
            return _bad(exc, 409)

    return _guarded(run)


@api_view(["GET"])
def editor(request, site_id: int):
    site = _site(request, site_id)
    out = {"support": services.support(site), "schema": services.schema(), "pages": [], "can_publish": False}
    if out["support"]["level"] == "native":
        src = services.source(site)
        out["pages"] = src.pages(limit=PAGE_SIZE)[0]
        out["can_publish"] = src.can_publish(request.user)
    return Response(out)


@api_view(["GET", "PUT"])
def page(request, site_id: int):
    site, path = _site(request, site_id), _path(request)
    if request.method == "GET":
        return _call(lambda: Response(services.open_page(site, path)))
    base = request.data.get("base")
    return _call(lambda: Response(services.save(site, path, request.data.get("document") or {}, request.user,
                                                base=base if isinstance(base, int) else None)))  # fmt: skip


@api_view(["POST"])
def render(request, site_id: int):
    site = _site(request, site_id)
    return _call(lambda: Response(services.render(site, request.data.get("blocks"))))


@api_view(["GET", "PUT"])
def design(request, site_id: int):
    """The site's design tokens; PUT {changes: {token: value | null}, base: revision} for the whole site."""
    site = _site(request, site_id)
    if request.method == "GET":
        return _call(lambda: Response(services.design(site)))
    base = request.data.get("base")
    return _call(lambda: Response(services.set_design(site, request.data.get("changes"), request.user,
                                                      base=base if isinstance(base, int) else -1)))  # fmt: skip


@api_view(["POST"])
def design_restore(request, site_id: int):
    """{revision, base}: an earlier design back, as the next revision."""
    site = _site(request, site_id)
    revision, base = request.data.get("revision"), request.data.get("base")
    revision = revision if isinstance(revision, int) else -1
    base = base if isinstance(base, int) else -1
    return _call(lambda: Response(services.restore_design(site, revision, request.user, base=base)))


@api_view(["POST"])
def canvas(request, site_id: int):
    site = _site(request, site_id)
    return _call(lambda: Response({"url": services.canvas_url(site)}))
