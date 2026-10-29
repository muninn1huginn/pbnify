"""The AI Site Editor's API (apps.aieditor): ask for a change of one page, follow the run, look at the proposal and
its preview, apply it as the page's next revision or not. Publishing stays the Content editor's (content/publish/).

    GET  sites/<id>/ai-editor/?path=/a/           what the editor can change on this site, the page's runs, an estimate
    POST sites/<id>/ai-editor/runs/                {path, prompt, key} → the run (202); the same key: the same run
    GET  sites/<id>/ai-editor/runs/<run>/          the run: status, plan, changes, checks, cost, is its base current
    POST sites/<id>/ai-editor/runs/<run>/apply/    → {run, page}: saved as a draft revision of the page
    POST sites/<id>/ai-editor/runs/<run>/discard/
    POST sites/<id>/ai-editor/runs/<run>/cancel/
    POST sites/<id>/ai-editor/runs/<run>/regenerate/  {key, prompt?} → a new run on the page as it is now
    POST sites/<id>/ai-editor/runs/<run>/preview/  → {url} of the site with the proposal in the page
    POST sites/<id>/ai-editor/batches/estimate/    {paths} → what asking about these pages may cost
    POST sites/<id>/ai-editor/batches/             {prompt, paths, key} → a batch: a run per page (202)
    GET  sites/<id>/ai-editor/batches/<batch>/     the batch and each page's run
    POST sites/<id>/ai-editor/batches/<batch>/apply/    {runs?} → each proposal saved as its page's draft, or why not
    POST sites/<id>/ai-editor/batches/<batch>/discard/

Who may see a site may edit its content (as in Content); a run is someone else's to look at, never to apply, unless
they may see the site too.
"""

from django.shortcuts import get_object_or_404
from rest_framework import status
from rest_framework.decorators import api_view
from rest_framework.response import Response

from apps.aieditor import services
from apps.aieditor.models import EditRun
from apps.cms.sources import NoContent

from .aigen import _guarded
from .common import bad, visible_site
from .content import _path

RUNS_SHOWN = 20


def run_json(run: EditRun, *, current: bool | None = None) -> dict:
    return {
        "id": run.pk, "path": run.path, "prompt": run.prompt, "status": run.status,
        "status_label": run.get_status_display(), "summary": run.plan.get("summary", ""),
        "clarification": run.plan.get("clarification", ""), "operations": run.plan.get("operations", []),
        "changes": run.changes, "checks": run.checks, "blockers": run.blockers, "proposed": run.proposed or None,
        "base_revision": run.base_revision, "applied_revision": run.applied_revision, "error": run.error,
        "usd": str(run.usd), "model": run.model,
        "prompt_version": run.prompt_version.number if run.prompt_version_id else None,
        "created_by": run.created_by.username if run.created_by_id else None, "created_at": run.created_at,
        "applied_by": run.applied_by.username if run.applied_by_id else None, "applied_at": run.applied_at,
        "regenerated_from": run.regenerated_from_id, "job": run.task_id,
        "current": current,  # the page is still what the plan was made on (asked for one run only)
    }  # fmt: skip


def _run(request, site_id, run_id) -> EditRun:
    site = visible_site(request, site_id)
    qs = EditRun.objects.select_related("site__domain", "created_by", "applied_by", "prompt_version")
    return get_object_or_404(qs, pk=run_id, site=site)


def _key(request) -> str:
    return str(request.data.get("key") or "")[:64]


@api_view(["GET"])
def editor(request, site_id: int):
    site = visible_site(request, site_id)
    path = request.query_params.get("path")
    runs = EditRun.objects.filter(site=site, engine="content").select_related("created_by", "applied_by",
                                                                             "prompt_version")  # fmt: skip
    if path:
        runs = runs.filter(path=_path(request))
    out = {"capabilities": services.capabilities(site), "runs": [run_json(r) for r in runs[:RUNS_SHOWN]],
           "estimate": None}  # fmt: skip
    if path and out["capabilities"]["available"]:
        out["estimate"] = _guarded(lambda: services.estimate(site, _path(request)))
        if isinstance(out["estimate"], Response):  # a page that is not one of the site's
            return out["estimate"]
    return Response(out)


@api_view(["POST"])
def start(request, site_id: int):
    site = visible_site(request, site_id)

    def run():
        try:
            r = services.start(site, _path(request), str(request.data.get("prompt") or ""), request.user,
                               key=_key(request))  # fmt: skip
        except NoContent as exc:
            return bad(exc, 409)
        return Response(run_json(r), status=status.HTTP_202_ACCEPTED)

    return _guarded(run)


@api_view(["GET"])
def run_detail(request, site_id: int, run_id: int):
    r = _run(request, site_id, run_id)
    current = None
    if r.status == EditRun.Status.PROPOSED:
        try:
            current = services.is_current(r)
        except Exception:  # the page is gone from the site: not current
            current = False
    return Response(run_json(r, current=current))


@api_view(["POST"])
def apply(request, site_id: int, run_id: int):
    r = _run(request, site_id, run_id)

    def go():
        page = services.apply(r, request.user)
        r.refresh_from_db()
        return Response({"run": run_json(r), "page": page})

    response = _guarded(go)
    if response.status_code == 400:  # a stale proposal says so in the run as well
        r.refresh_from_db()
        response.data["run"] = run_json(r)
    return response


@api_view(["POST"])
def discard(request, site_id: int, run_id: int):
    r = _run(request, site_id, run_id)
    return _guarded(lambda: Response(run_json(services.discard(r, request.user))))


@api_view(["POST"])
def cancel(request, site_id: int, run_id: int):
    r = _run(request, site_id, run_id)
    return _guarded(lambda: Response(run_json(services.cancel(r, request.user))))


@api_view(["POST"])
def regenerate(request, site_id: int, run_id: int):
    r = _run(request, site_id, run_id)
    prompt = str(request.data.get("prompt") or "")
    return _guarded(lambda: Response(run_json(services.regenerate(r, request.user, key=_key(request), prompt=prompt)),
                                     status=status.HTTP_202_ACCEPTED))  # fmt: skip


@api_view(["POST"])
def preview(request, site_id: int, run_id: int):
    r = _run(request, site_id, run_id)
    return _guarded(lambda: Response({"url": services.preview_url(r)}))


# --- a request for several pages (apps.aieditor.batch, engine "content") -----------------------------------------
def _batch(request, site_id: int, batch_id: int):
    from apps.aieditor.models import EditBatch

    return get_object_or_404(EditBatch, pk=batch_id, site=visible_site(request, site_id), engine="content")


def _content(fn):
    """A site with no content to edit: 409 with the reason; other refusals: 400/403."""

    def run():
        try:
            return fn()
        except NoContent as exc:
            return bad(exc, 409)

    return _guarded(run)


@api_view(["POST"])
def batch_estimate(request, site_id: int):
    from apps.aieditor import batch

    site = visible_site(request, site_id)
    return _content(lambda: Response(batch.estimate(site, request.data.get("paths"), "content")))


@api_view(["POST"])
def batches(request, site_id: int):
    from apps.aieditor import batch

    site = visible_site(request, site_id)
    return _content(lambda: Response(batch.as_json(batch.start(site, request.data.get("paths"),
                                                               str(request.data.get("prompt") or ""), request.user,
                                                               engine="content", key=_key(request)), run_json),
                                     status=status.HTTP_202_ACCEPTED))  # fmt: skip


@api_view(["GET"])
def batch_detail(request, site_id: int, batch_id: int):
    from apps.aieditor import batch

    return Response(batch.as_json(_batch(request, site_id, batch_id), run_json))


@api_view(["POST"])
def batch_action(request, site_id: int, batch_id: int, action: str):
    from django.http import Http404

    from apps.aieditor import batch

    b = _batch(request, site_id, batch_id)
    if action == "apply":
        ids = request.data.get("runs")
        ids = [i for i in ids if isinstance(i, int)] if isinstance(ids, list) else None
        return _content(lambda: Response({"results": batch.apply(b, request.user, ids),
                                          "batch": batch.as_json(b, run_json)}))  # fmt: skip
    if action == "discard":
        return _content(lambda: (batch.discard(b, request.user), Response(batch.as_json(b, run_json)))[1])
    raise Http404("No such action")
