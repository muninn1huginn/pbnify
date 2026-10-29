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
    POST sites/<id>/visual-editor/design/ai/        {prompt, key} → the assistant on the design system: a run (202)
    GET  sites/<id>/visual-editor/design/ai/<run>/  the run: its summary, the tokens it changes (before → after)
    POST sites/<id>/visual-editor/design/ai/<run>/<action>/  apply (the design's next revision) | discard | cancel
    GET  sites/<id>/visual-editor/components/       the site's reusable components, each with its master and uses
    POST sites/<id>/visual-editor/components/?path= {block, name, description, base} → the saved block as a new
                                                    component
    PATCH/DELETE sites/<id>/visual-editor/components/<ref>/   {name, description, properties} / an unused one
    POST sites/<id>/visual-editor/components/<ref>/variants/?path=  {block, name, base} → the instance as a new
                                                    variant (the next version), and that instance of it
    DELETE sites/<id>/visual-editor/components/<ref>/variants/<name>/   a variant no page shows (the next version)
    POST sites/<id>/visual-editor/components/<ref>/push/?path=  {block, base, dry_run} → the instance as the next
                                                    version, on every page; dry_run: what it would do, nothing saved
    POST sites/<id>/visual-editor/components/<ref>/revert/      {version, dry_run} → an earlier version back
    POST sites/<id>/visual-editor/components/<ref>/sync/        older instances to the current version
    GET  sites/<id>/visual-editor/assets/           the site's image library, each image with the pages that show it
                                                    (uploads and rights: ai-generator/sites/<id>/media/)
    GET  sites/<id>/visual-editor/pages/            the Page Manager: every page, its address, menu, links, archive
    POST sites/<id>/visual-editor/pages/            {title, page_type, category_id, slug, in_menu, template,
                                                    locales} → {path}; with a template, made of its blocks; with
                                                    locales, translated into those of the site's languages at once
    POST sites/<id>/visual-editor/pages/<action>/?path=  duplicate | slug {slug} (links to it follow) | menu {on} |
                                                    archive {redirect_to: where links and a redirect lead} | restore |
                                                    translate {locales, dry_run}: into the site's languages it lacks
                                                    (dry_run: the estimate and what stops it)
    GET  sites/<id>/visual-editor/templates/        the site's page templates
    POST sites/<id>/visual-editor/templates/?path=  {name, description, base} → the saved page as a new template
    DELETE sites/<id>/visual-editor/templates/<template>/
    POST sites/<id>/visual-editor/templates/<template>/apply/?path=  {base, dry_run} → the template's blocks in
                                                    place of the page's (its next revision); dry_run: what changes
    POST sites/<id>/visual-editor/assistant/variants/?path=  {prompt, scope, document, base, key} → three runs of
                                                    the request on a block or a section, each in its direction
    GET  sites/<id>/visual-editor/assistant/?path=  the page's assistant runs
    POST sites/<id>/visual-editor/assistant/?path=  {prompt, scope: {level, target}, document, base, key} → a run
                                                    (202) planned on the editor's document; the same key: that run
    GET  sites/<id>/visual-editor/assistant/<run>/  the run: status, plan, changes, checks, the proposed document
    POST sites/<id>/visual-editor/assistant/<run>/keep/      the proposal kept in the editor's draft
    POST sites/<id>/visual-editor/assistant/<run>/discard/ | cancel/
    POST sites/<id>/visual-editor/assistant/<run>/regenerate/  {document, base, key, prompt?, scope?} → a new run
    POST sites/<id>/visual-editor/assistant/batches/estimate/  {paths} → what asking about these pages may cost
    POST sites/<id>/visual-editor/assistant/batches/           {prompt, paths, key} → a batch: a run per page (202)
    GET  sites/<id>/visual-editor/assistant/batches/<batch>/   the batch and each page's run
    POST sites/<id>/visual-editor/assistant/batches/<batch>/apply/    {runs?} → each proposal saved, or why not
    POST sites/<id>/visual-editor/assistant/batches/<batch>/discard/

Who may see a site may edit its content, as in Content.
"""

from django.http import Http404
from django.shortcuts import get_object_or_404
from rest_framework import status
from rest_framework.decorators import api_view
from rest_framework.response import Response

from apps.aieditor.models import EditRun
from apps.cms.sources import NoContent
from apps.visualeditor import services
from apps.visualeditor.assistant import services as assistant

from .aieditor import run_json
from .aigen import _guarded
from .common import bad, visible_site
from .content import _path

PAGE_SIZE = 500


def _call(fn):
    """A site the editor cannot edit: 409 with the reason; other refusals: 400/403 (_guarded)."""

    def run():
        try:
            return fn()
        except NoContent as exc:
            return bad(exc, 409)

    return _guarded(run)


@api_view(["GET"])
def editor(request, site_id: int):
    site = visible_site(request, site_id)
    out = {"support": services.support(site), "schema": services.schema(), "pages": [], "can_publish": False}
    if out["support"]["level"] == "native":
        src = services.source(site)
        out["pages"] = src.pages(limit=PAGE_SIZE)[0]
        out["can_publish"] = src.can_publish(request.user)
    return Response(out)


@api_view(["GET", "PUT"])
def page(request, site_id: int):
    site, path = visible_site(request, site_id), _path(request)
    if request.method == "GET":
        return _call(lambda: Response(services.open_page(site, path)))
    base = request.data.get("base")
    return _call(lambda: Response(services.save(site, path, request.data.get("document") or {}, request.user,
                                                base=base if isinstance(base, int) else None)))  # fmt: skip


@api_view(["POST"])
def render(request, site_id: int):
    site = visible_site(request, site_id)
    return _call(lambda: Response(services.render(site, request.data.get("blocks"))))


@api_view(["GET", "PUT"])
def design(request, site_id: int):
    """The site's design tokens; PUT {changes: {token: value | null}, base: revision} for the whole site."""
    site = visible_site(request, site_id)
    if request.method == "GET":
        return _call(lambda: Response(services.design(site)))
    base = request.data.get("base")
    return _call(lambda: Response(services.set_design(site, request.data.get("changes"), request.user,
                                                      base=base if isinstance(base, int) else -1)))  # fmt: skip


@api_view(["POST"])
def design_restore(request, site_id: int):
    """{revision, base}: an earlier design back, as the next revision."""
    site = visible_site(request, site_id)
    revision, base = request.data.get("revision"), request.data.get("base")
    revision = revision if isinstance(revision, int) else -1
    base = base if isinstance(base, int) else -1
    return _call(lambda: Response(services.restore_design(site, revision, request.user, base=base)))


@api_view(["POST"])
def design_ai(request, site_id: int):
    """{prompt, key}: the assistant on the design system, an AI Editor run proposing token changes (202)."""
    from apps.visualeditor import design_ai as ai

    site = visible_site(request, site_id)
    return _call(lambda: Response(run_json(ai.start(site, str(request.data.get("prompt") or ""), request.user,
                                                    key=str(request.data.get("key") or ""))), status=202))  # fmt: skip


@api_view(["GET"])
def design_ai_run(request, site_id: int, run_id: int):
    return Response(run_json(_design_run(request, site_id, run_id)))


@api_view(["POST"])
def design_ai_action(request, site_id: int, run_id: int, action: str):
    """apply (the design's next revision) | discard | cancel."""
    from apps.aieditor import services as runs
    from apps.visualeditor import design_ai as ai

    run = _design_run(request, site_id, run_id)
    if action == "apply":
        return _call(lambda: Response(ai.apply(run, request.user)))
    act = {"discard": runs.discard, "cancel": runs.cancel}.get(action)
    if act is None:
        raise Http404("No such action")
    return _call(lambda: Response(run_json(act(run, request.user))))


def _design_run(request, site_id: int, run_id: int):
    from apps.visualeditor.design_ai import ENGINE

    qs = EditRun.objects.select_related("site__domain", "created_by", "applied_by", "prompt_version")
    return get_object_or_404(qs, pk=run_id, site=visible_site(request, site_id), engine=ENGINE)


def _base(request):
    base = request.data.get("base")
    return base if isinstance(base, int) else None


@api_view(["GET", "POST"])
def components(request, site_id: int):
    site = visible_site(request, site_id)
    if request.method == "GET":
        return _call(lambda: Response(services.component_list(site)))
    path = _path(request)
    return _call(lambda: Response(services.component_create(
        site, path, str(request.data.get("block") or ""), request.data.get("name"), request.user,
        base=_base(request), description=request.data.get("description") or "")))  # fmt: skip


@api_view(["PATCH", "DELETE"])
def component(request, site_id: int, ref: str):
    site = visible_site(request, site_id)
    if request.method == "DELETE":
        return _call(lambda: (services.component_delete(site, ref, request.user), Response(status=204))[1])
    fields = {k: request.data[k] for k in ("name", "description", "properties") if k in request.data}
    return _call(lambda: Response(services.component_edit(site, ref, request.user, **fields)))


@api_view(["POST"])
def component_variant(request, site_id: int, ref: str):
    site, path = visible_site(request, site_id), _path(request)
    return _call(lambda: Response(services.component_variant(site, ref, path, str(request.data.get("block") or ""),
                                                             request.data.get("name"), request.user,
                                                             base=_base(request))))  # fmt: skip


@api_view(["DELETE"])
def component_variant_remove(request, site_id: int, ref: str, name: str):
    site = visible_site(request, site_id)
    return _call(lambda: Response(services.component_variant_remove(site, ref, name, request.user)))


@api_view(["POST"])
def component_push(request, site_id: int, ref: str):
    site, path = visible_site(request, site_id), _path(request)
    return _call(lambda: Response(services.component_push(site, ref, path, str(request.data.get("block") or ""),
                                                          request.user, base=_base(request),
                                                          dry_run=request.data.get("dry_run") is True)))  # fmt: skip


@api_view(["POST"])
def component_revert(request, site_id: int, ref: str):
    site, version = visible_site(request, site_id), request.data.get("version")
    version = version if isinstance(version, int) else -1
    return _call(lambda: Response(services.component_revert(site, ref, version, request.user,
                                                            dry_run=request.data.get("dry_run") is True)))  # fmt: skip


@api_view(["POST"])
def component_sync(request, site_id: int, ref: str):
    site = visible_site(request, site_id)
    return _call(lambda: Response(services.component_sync(site, ref, request.user)))


@api_view(["POST"])
def canvas(request, site_id: int):
    site = visible_site(request, site_id)
    return _call(lambda: Response({"url": services.canvas_url(site)}))


# --- the assistant (apps.visualeditor.assistant): AI Editor runs of the "visual" engine ---------------------------
RUNS_SHOWN = 20


def _assistant_json(run: EditRun) -> dict:
    return {**run_json(run), "scope": run.scope}


def _assistant_run(request, site_id: int, run_id: int) -> EditRun:
    site = visible_site(request, site_id)
    qs = EditRun.objects.select_related("site__domain", "created_by", "applied_by", "prompt_version")
    return get_object_or_404(qs, pk=run_id, site=site, engine=assistant.ENGINE)


def _key(request) -> str:
    return str(request.data.get("key") or "")[:64]


@api_view(["GET", "POST"])
def assistant_runs(request, site_id: int):
    site, path = visible_site(request, site_id), _path(request)
    if request.method == "GET":
        runs = EditRun.objects.filter(site=site, path=path, engine=assistant.ENGINE).select_related(
            "created_by", "applied_by", "prompt_version")  # fmt: skip
        return Response({"runs": [_assistant_json(r) for r in runs[:RUNS_SHOWN]]})
    return _call(lambda: Response(_assistant_json(assistant.start(
        site, path, request.data.get("document") or {}, _base(request), request.data.get("scope"),
        str(request.data.get("prompt") or ""), request.user, key=_key(request))),
        status=status.HTTP_202_ACCEPTED))  # fmt: skip


@api_view(["POST"])
def assistant_variants(request, site_id: int):
    site, path = visible_site(request, site_id), _path(request)
    return _call(lambda: Response({"runs": [_assistant_json(r) for r in assistant.variants(
        site, path, request.data.get("document") or {}, _base(request), request.data.get("scope"),
        str(request.data.get("prompt") or ""), request.user, key=_key(request))]},
        status=status.HTTP_202_ACCEPTED))  # fmt: skip


@api_view(["GET"])
def assistant_run(request, site_id: int, run_id: int):
    return Response(_assistant_json(_assistant_run(request, site_id, run_id)))


@api_view(["POST"])
def assistant_action(request, site_id: int, run_id: int, action: str):
    run = _assistant_run(request, site_id, run_id)
    if action == "regenerate":
        return _call(lambda: Response(_assistant_json(assistant.regenerate(
            run, request.user, request.data.get("document") or {}, _base(request), key=_key(request),
            prompt=str(request.data.get("prompt") or ""), scope=request.data.get("scope"))),
            status=status.HTTP_202_ACCEPTED))  # fmt: skip
    act = {"keep": assistant.keep, "discard": assistant.discard, "cancel": assistant.cancel}.get(action)
    if act is None:
        raise Http404("No such action")
    return _call(lambda: Response(_assistant_json(act(run, request.user))))


# --- the Page Manager ------------------------------------------------------------------------------------------
PAGE_ACTIONS = ("duplicate", "slug", "menu", "archive", "restore", "translate")


@api_view(["GET", "POST"])
def pages(request, site_id: int):
    site = visible_site(request, site_id)
    if request.method == "GET":
        return _call(lambda: Response(services.page_list(site)))
    return _call(lambda: Response(services.page_create(site, request.user, request.data),
                                  status=status.HTTP_201_CREATED))  # fmt: skip


@api_view(["POST"])
def page_action(request, site_id: int, action: str):
    if action not in PAGE_ACTIONS:
        raise Http404("No such action")
    site, path = visible_site(request, site_id), _path(request)
    return _call(lambda: Response(services.page_action(site, path, action, request.user, request.data)))


@api_view(["GET", "POST"])
def page_templates(request, site_id: int):
    from apps.visualeditor import templates

    site = visible_site(request, site_id)
    if request.method == "GET":
        return _call(lambda: Response(templates.listing(site)))
    return _call(lambda: Response(templates.save(site, _path(request), request.data.get("name"), request.user,
                                                 base=_base(request),
                                                 description=request.data.get("description") or ""),
                                  status=status.HTTP_201_CREATED))  # fmt: skip


@api_view(["DELETE"])
def page_template(request, site_id: int, template_id: int):
    from apps.visualeditor import templates

    site = visible_site(request, site_id)
    return _call(lambda: (templates.delete(site, template_id, request.user), Response(status=204))[1])


@api_view(["POST"])
def page_template_apply(request, site_id: int, template_id: int):
    from apps.visualeditor import templates

    site, path = visible_site(request, site_id), _path(request)
    return _call(lambda: Response(templates.apply(site, path, template_id, request.user, base=_base(request),
                                                  dry_run=request.data.get("dry_run") is True)))  # fmt: skip


@api_view(["GET"])
def assets(request, site_id: int):
    site = visible_site(request, site_id)
    return _call(lambda: Response(services.assets(site)))


# --- a request for several pages (apps.aieditor.batch, engine "visual") ------------------------------------------
def _batch(request, site_id: int, batch_id: int):
    from apps.aieditor.models import EditBatch

    return get_object_or_404(EditBatch, pk=batch_id, site=visible_site(request, site_id), engine=assistant.ENGINE)


@api_view(["POST"])
def batch_estimate(request, site_id: int):
    from apps.aieditor import batch

    site = visible_site(request, site_id)
    return _call(lambda: Response(batch.estimate(site, request.data.get("paths"), assistant.ENGINE)))


@api_view(["POST"])
def batches(request, site_id: int):
    from apps.aieditor import batch

    site = visible_site(request, site_id)
    return _call(lambda: Response(batch.as_json(batch.start(site, request.data.get("paths"),
                                                            str(request.data.get("prompt") or ""), request.user,
                                                            engine=assistant.ENGINE, key=_key(request)),
                                                _assistant_json),
                                  status=status.HTTP_202_ACCEPTED))  # fmt: skip


@api_view(["GET"])
def batch_detail(request, site_id: int, batch_id: int):
    from apps.aieditor import batch

    return Response(batch.as_json(_batch(request, site_id, batch_id), _assistant_json))


@api_view(["POST"])
def batch_action(request, site_id: int, batch_id: int, action: str):
    from apps.aieditor import batch

    b = _batch(request, site_id, batch_id)
    if action == "apply":
        ids = request.data.get("runs")
        ids = [i for i in ids if isinstance(i, int)] if isinstance(ids, list) else None
        return _call(lambda: Response({"results": batch.apply(b, request.user, ids),
                                       "batch": batch.as_json(b, _assistant_json)}))  # fmt: skip
    if action == "discard":
        return _call(lambda: (batch.discard(b, request.user), Response(batch.as_json(b, _assistant_json)))[1])
    raise Http404("No such action")
