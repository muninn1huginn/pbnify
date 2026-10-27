"""What the operator does with the Visual Editor's assistant. A run is an AI Editor run (apps.aieditor) of the
"visual" engine: asked on the editor's document as it is (saved or not), within a scope, planned on Claude's worker.

    start(site, path, document, revision, scope, prompt, user, key)   the run (the same one again for the same key)
    keep(run, user)            the operator kept the proposal in the editor's draft (it is saved with the draft)
    discard / cancel           the AI Editor's
    regenerate(run, …)         the request again on the document as it is now
    variants(site, path, …)    three runs of one request on a block or a section, each in its own direction
                               (VARIANTS); the one kept, the others are discarded

The proposal never reaches the page on its own: the editor puts it in its draft as one step (undone as one), and
the draft is saved as every manual change is (the AI Generator's edit: its lock, checks and QA).
"""

from django.core.exceptions import ValidationError
from django.db import transaction
from django.utils import timezone

from apps.aieditor import services as runs
from apps.aieditor.models import EditRun
from apps.builder import blockstyle
from apps.core.models import AuditLog

from .. import document, services
from .contract import LEVELS

ENGINE = "visual"
# Three versions of one request, side by side: what each is told besides the request (planner.scope_text)
VARIANTS = (
    "Do what is asked staying close to how the block is now.",
    "Do what is asked more concisely: fewer words, a plainer form.",
    "Do what is asked more boldly: a distinctly different wording and look, within the site's style.",
)


def checked_scope(scope, doc: dict) -> dict:
    """{level, target}: the page, a section of it, or one block of it."""
    if not isinstance(scope, dict) or scope.get("level") not in LEVELS:
        raise ValidationError({"scope": f"One of {', '.join(LEVELS)}"})
    level, target = scope["level"], scope.get("target")
    if level == "page":
        return {"level": "page"}
    block = next((b for b in blockstyle.walk(doc["blocks"]) if b.get("id") == target), None)
    if block is None:
        raise ValidationError({"scope": f"No block {target} on the page"})
    if level == "section" and (block.get("type") != blockstyle.CONTAINER or block not in doc["blocks"]):
        raise ValidationError({"scope": f"{target} is not a section"})
    return {"level": level, "target": target}


def start(site, path: str, doc: dict, revision, scope, prompt: str, user, *, key: str = "",
          regenerated_from: EditRun | None = None, variant: tuple[str, int] | None = None) -> EditRun:  # fmt: skip
    """A run on the editor's document as it is now: the page's revision it was opened on must be the current one
    (the plan is applied to the editor's draft, which is saved on that revision)."""
    prompt, key = runs.checked_prompt(prompt), (key or "")[:64]
    if same := runs.repeated(site, user, key):
        return same
    page = services.source(site)._find(path)
    if revision != page.current_revision_id:
        raise ValidationError("The page changed since you opened it (another editor or tab): reload it")
    current = page.current_revision.content
    base = {k: v for k, v in document.of_content(document.content_of(current, doc), revision).items()}
    scope = checked_scope(scope, base)
    if variant:  # one of a group of versions (variants()): its group and which of them it is
        scope = {**scope, "group": variant[0], "variant": variant[1]}
    return runs.create_run(site, path, prompt, user, key=key, base=base, base_revision=revision,
                           source_kind="ai", engine=ENGINE, scope=scope, regenerated_from=regenerated_from)  # fmt: skip


def variants(site, path: str, doc: dict, revision, scope, prompt: str, user, *, key: str) -> list[EditRun]:
    """Three versions of one request on a block or a section (not the page: three pages are a batch's), each a run
    of its own (and its own cost), planned side by side; the same key: the same three."""
    if not isinstance(scope, dict) or scope.get("level") not in ("block", "section"):
        raise ValidationError({"scope": "Versions side by side are of a block or a section"})
    key = (key or "")[:56]
    if not key:
        raise ValidationError({"key": "A key for the request"})
    return [
        start(site, path, doc, revision, scope, prompt, user, key=f"{key}:v{n}", variant=(key, n))
        for n in range(1, len(VARIANTS) + 1)
    ]


def _own(run: EditRun) -> None:
    if run.engine != ENGINE:
        raise ValidationError("This run is the Content editor's AI Editor's")


def keep(run: EditRun, user) -> EditRun:
    """The proposal kept in the editor's draft (where the editor put it): the run is done; the draft is saved as any."""
    _own(run)
    if run.batch_id:
        raise ValidationError("This proposal is of a request for several pages: it is applied with it")
    with transaction.atomic():
        run = EditRun.objects.select_for_update().get(pk=run.pk)
        if run.status != EditRun.Status.PROPOSED:
            raise ValidationError(f"Only a proposal is kept (this run is {run.get_status_display().lower()})")
        if run.blockers:
            raise ValidationError(["The proposal has problems that keep it from the draft:", *run.blockers])
        run.status, run.applied_by, run.applied_at = EditRun.Status.APPLIED, user, timezone.now()
        run.save(update_fields=["status", "applied_by", "applied_at", "updated_at"])
        if group := run.scope.get("group"):  # the other versions of the request: not this one
            (EditRun.objects.filter(site=run.site, path=run.path, engine=ENGINE, scope__group=group,
                                    status__in=(*EditRun.OPEN, *EditRun.ACTIVE)).exclude(pk=run.pk)
             .update(status=EditRun.Status.DISCARDED, updated_at=timezone.now()))  # fmt: skip
    AuditLog.record(AuditLog.Kind.CONFIG, run.site, actor=user, action="visual_ai_kept", path=run.path, run=run.pk,
                    operations=len(run.plan.get("operations") or []))  # fmt: skip
    return run


def discard(run: EditRun, user) -> EditRun:
    _own(run)
    return runs.discard(run, user)


def cancel(run: EditRun, user) -> EditRun:
    _own(run)
    return runs.cancel(run, user)


def regenerate(run: EditRun, user, doc: dict, revision, *, key: str = "", prompt: str = "", scope=None) -> EditRun:
    """The same request (or a corrected one, or another scope) again, on the editor's document as it is now."""
    _own(run)
    if run.status in EditRun.ACTIVE:
        raise ValidationError("This run is still being planned")
    if run.status in EditRun.OPEN:
        EditRun.objects.filter(pk=run.pk).update(status=EditRun.Status.DISCARDED, updated_at=timezone.now())
    variant = (run.scope["group"], run.scope["variant"]) if run.scope.get("group") and not scope else None
    return start(run.site, run.path, doc, revision, scope or run.scope, prompt or run.prompt, user, key=key,
                 regenerated_from=run, variant=variant)  # fmt: skip
