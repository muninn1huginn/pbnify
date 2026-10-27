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
    GET  sites/<id>/visual-editor/components/       the site's reusable components, each with its master and uses
    POST sites/<id>/visual-editor/components/?path= {block, name, description, base} → the saved block as a new
                                                    component
    PATCH/DELETE sites/<id>/visual-editor/components/<ref>/   {name, description, properties} / an unused one
    POST sites/<id>/visual-editor/components/<ref>/variants/?path=  {block, name, base} → the instance as a new
                                                    variant (the next version), and that instance of it
    POST sites/<id>/visual-editor/components/<ref>/push/?path=  {block, base, dry_run} → the instance as the next
                                                    version, on every page; dry_run: what it would do, nothing saved
    POST sites/<id>/visual-editor/components/<ref>/revert/      {version, dry_run} → an earlier version back
    POST sites/<id>/visual-editor/components/<ref>/sync/        older instances to the current version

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


def _base(request):
    base = request.data.get("base")
    return base if isinstance(base, int) else None


@api_view(["GET", "POST"])
def components(request, site_id: int):
    site = _site(request, site_id)
    if request.method == "GET":
        return _call(lambda: Response(services.component_list(site)))
    path = _path(request)
    return _call(lambda: Response(services.component_create(
        site, path, str(request.data.get("block") or ""), request.data.get("name"), request.user,
        base=_base(request), description=request.data.get("description") or "")))  # fmt: skip


@api_view(["PATCH", "DELETE"])
def component(request, site_id: int, ref: str):
    site = _site(request, site_id)
    if request.method == "DELETE":
        return _call(lambda: (services.component_delete(site, ref, request.user), Response(status=204))[1])
    fields = {k: request.data[k] for k in ("name", "description", "properties") if k in request.data}
    return _call(lambda: Response(services.component_edit(site, ref, request.user, **fields)))


@api_view(["POST"])
def component_variant(request, site_id: int, ref: str):
    site, path = _site(request, site_id), _path(request)
    return _call(lambda: Response(services.component_variant(site, ref, path, str(request.data.get("block") or ""),
                                                             request.data.get("name"), request.user,
                                                             base=_base(request))))  # fmt: skip


@api_view(["POST"])
def component_push(request, site_id: int, ref: str):
    site, path = _site(request, site_id), _path(request)
    return _call(lambda: Response(services.component_push(site, ref, path, str(request.data.get("block") or ""),
                                                          request.user, base=_base(request),
                                                          dry_run=request.data.get("dry_run") is True)))  # fmt: skip


@api_view(["POST"])
def component_revert(request, site_id: int, ref: str):
    site, version = _site(request, site_id), request.data.get("version")
    version = version if isinstance(version, int) else -1
    return _call(lambda: Response(services.component_revert(site, ref, version, request.user,
                                                            dry_run=request.data.get("dry_run") is True)))  # fmt: skip


@api_view(["POST"])
def component_sync(request, site_id: int, ref: str):
    site = _site(request, site_id)
    return _call(lambda: Response(services.component_sync(site, ref, request.user)))


@api_view(["POST"])
def canvas(request, site_id: int):
    site = _site(request, site_id)
    return _call(lambda: Response({"url": services.canvas_url(site)}))
