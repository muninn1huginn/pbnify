"""What the operator does with the AI Site Editor: ask, look, apply or not. Everything about the page itself (its
revisions, the check that nobody saved it meanwhile, publishing) is its content source's (apps.cms.sources): a run
only asks it.

    start(site, path, prompt, user, key)   a run, planned on Claude's worker (the same run again for the same key)
    apply(run, user)                       the proposal saved as the page's next revision (not published)
    discard / cancel / regenerate
    preview_url(run)                       the site with the proposal in the page, nothing saved
"""

from decimal import Decimal

from django.core.exceptions import ValidationError
from django.db import IntegrityError, transaction
from django.utils import timezone

from apps.aigen.runtime import cost
from apps.cms.models import document_hash
from apps.cms.sources import NoContent, source_for
from apps.core.jobs import create_job
from apps.core.models import AuditLog, Job
from apps.core.tasks import enqueue_job

from .models import EditRun
from .planner import MAX_PAGE_CHARS, BudgetExceeded, check_budget, model

JOB = "site_edit"
QUEUE = "generation"  # Claude's worker
MAX_PROMPT = 2000

# What the editor can change on each kind of site: said
# plainly, so nothing is offered that the site's format cannot take.
MODES = {
    "content": "Texts, headings, lists, FAQ, calls to action of the page",
    "structure": "Blocks of the page added, removed or put in another order",
    "seo": "Title and meta description (the address stays)",
}
NOT_YET = {
    "design": "Colours, fonts and layout are the site's, not a page's: a restored site's in Site CSS (where AI "
    "proposes them too), an AI site's in its design",
    "media": "Replacing images is not supported yet: images already on the page can be kept or moved",
    "pages": "One page at a time: other pages, addresses and redirects are not changed",
}


def capabilities(site) -> dict:
    try:
        source = source_for(site)
    except NoContent as exc:
        return {"available": False, "reason": exc.messages[0], "modes": {}, "not_supported": NOT_YET}
    modes = dict(MODES)
    if "summary" in source.capabilities.fields:
        modes["content"] += " and its summary"
    return {"available": True, "kind": source.capabilities.kind, "modes": modes, "not_supported": NOT_YET}


def _page(source, path: str) -> tuple[dict, int | None]:
    page = source.open(path)
    return page["document"], (page["revision"] or {}).get("id")


def estimate(site, path: str) -> dict:
    """What a run on this page may cost: the page in and out once, twice if the first plan is refused."""
    source = source_for(site)
    doc, _ = _page(source, path)
    chars = sum(len(str(v)) for v in doc.values())
    tokens_in, tokens_out = chars // 3 + 2500, min(chars // 3 // 2 + 500, 16_000)
    usd = cost(model(), tokens_in, tokens_out)
    return {"chars": chars, "too_large": chars > MAX_PAGE_CHARS, "usd": str(usd.quantize(Decimal("0.001"))),
            "usd_max": str((usd * 2).quantize(Decimal("0.001")))}  # fmt: skip


def checked_prompt(prompt: str) -> str:
    prompt = (prompt or "").strip()
    if not prompt:
        raise ValidationError({"prompt": "Say what to change"})
    if len(prompt) > MAX_PROMPT:
        raise ValidationError({"prompt": f"At most {MAX_PROMPT} characters"})
    return prompt


def repeated(site, user, key: str) -> EditRun | None:
    """The run a request with this key made already (a repeat is that run, never a second one)."""
    return EditRun.objects.filter(site=site, created_by=user, key=key).first() if key else None


def create_run(site, path: str, prompt: str, user, *, key: str, base: dict, base_revision, source_kind: str,
               engine: str = "content", scope: dict | None = None, regenerated_from: EditRun | None = None,
               batch=None) -> EditRun:  # fmt: skip
    """A run of either engine, planned on Claude's worker: under the budget, once per key, audited."""
    try:
        check_budget()
    except BudgetExceeded as exc:
        raise ValidationError(str(exc)) from exc
    try:
        with transaction.atomic():
            run = EditRun.objects.create(site=site, path=path, prompt=prompt, key=key, created_by=user,
                                         source_kind=source_kind, base_revision=base_revision,
                                         base_hash=document_hash(base), base=base, engine=engine,
                                         scope=scope or {}, regenerated_from=regenerated_from,
                                         batch=batch)  # fmt: skip
    except IntegrityError:  # the same key at the same moment: the other request's run
        return EditRun.objects.get(site=site, created_by=user, key=key)
    AuditLog.record(AuditLog.Kind.CONFIG, site, actor=user, action="ai_edit_requested", path=path, run=run.pk,
                    engine=engine)  # fmt: skip
    task = create_job(JOB, run, user=user, params={"edit": run.pk})
    EditRun.objects.filter(pk=run.pk).update(task=task)
    enqueue_job(task, queue=QUEUE)
    run.refresh_from_db()
    return run


def start(site, path: str, prompt: str, user, *, key: str = "", regenerated_from: EditRun | None = None) -> EditRun:
    prompt, key = checked_prompt(prompt), (key or "")[:64]
    if same := repeated(site, user, key):
        return same
    source = source_for(site)
    doc, revision = _page(source, path)
    return create_run(site, path, prompt, user, key=key, base=doc, base_revision=revision,
                      source_kind=source.capabilities.kind, regenerated_from=regenerated_from)  # fmt: skip


def is_current(run: EditRun, source=None) -> bool:
    """Is the page still what the plan was made on (no save since, by anyone)."""
    source = source or source_for(run.site)
    doc, revision = _page(source, run.path)
    return revision == run.base_revision and document_hash(doc) == run.base_hash


def _stale(run: EditRun) -> None:
    EditRun.objects.filter(pk=run.pk).update(status=EditRun.Status.STALE, updated_at=timezone.now(),
                                             error="The page was changed after this proposal was made")  # fmt: skip
    run.refresh_from_db()


def apply(run: EditRun, user) -> dict:
    """The proposal saved as the page's next revision (a draft: Publish in Content puts it live). -> the page."""
    stale = "The page was changed after this proposal was made: regenerate it"
    try:
        with transaction.atomic():
            run = EditRun.objects.select_for_update().get(pk=run.pk)
            if run.status == EditRun.Status.APPLIED:
                raise ValidationError("This proposal is applied already")
            if run.engine != "content":
                raise ValidationError("This proposal is the Visual Editor's: it is applied there, to its draft")
            if run.status != EditRun.Status.PROPOSED:
                raise ValidationError(f"Only a proposal is applied (this run is {run.get_status_display().lower()})")
            if run.blockers:
                raise ValidationError(["The proposal has problems that keep it from being applied:", *run.blockers])
            source = source_for(run.site)
            if not is_current(run, source):
                raise ValidationError(stale)
            summary = run.plan.get("summary") or run.prompt
            try:
                page = source.save(run.path, run.proposed, user, base=run.base_revision,
                                   note=f"AI edit #{run.pk}: {summary}"[:255])  # fmt: skip
            except ValidationError as exc:
                if "reload" in " ".join(exc.messages):  # saved by someone between the check and the save
                    raise ValidationError(stale) from exc
                raise
            run.status, run.applied_by, run.applied_at = EditRun.Status.APPLIED, user, timezone.now()
            run.applied_revision = (page.get("revision") or {}).get("id")
            run.save(update_fields=["status", "applied_by", "applied_at", "applied_revision", "updated_at"])
    except ValidationError as exc:
        if exc.messages == [stale]:  # marked after the transaction, which the refusal rolls back
            _stale(run)
        raise
    AuditLog.record(AuditLog.Kind.CONFIG, run.site, actor=user, action="ai_edit_applied", path=run.path, run=run.pk,
                    revision=run.applied_revision)  # fmt: skip
    return page


def discard(run: EditRun, user) -> EditRun:
    if run.status not in EditRun.OPEN:
        raise ValidationError(f"A {run.get_status_display().lower()} run is not discarded")
    EditRun.objects.filter(pk=run.pk).update(status=EditRun.Status.DISCARDED, updated_at=timezone.now())
    AuditLog.record(AuditLog.Kind.CONFIG, run.site, actor=user, action="ai_edit_discarded", path=run.path, run=run.pk)
    run.refresh_from_db()
    return run


def cancel(run: EditRun, user) -> EditRun:
    if run.status not in EditRun.ACTIVE:
        raise ValidationError("Only a run that is still being planned is cancelled")
    EditRun.objects.filter(pk=run.pk).update(status=EditRun.Status.CANCELLED, updated_at=timezone.now())
    if run.task_id:
        Job.objects.filter(pk=run.task_id, status__in=Job.ACTIVE).update(status=Job.Status.CANCELLED,
                                                                         finished_at=timezone.now())  # fmt: skip
    AuditLog.record(AuditLog.Kind.CONFIG, run.site, actor=user, action="ai_edit_cancelled", path=run.path, run=run.pk)
    run.refresh_from_db()
    return run


def regenerate(run: EditRun, user, *, key: str = "", prompt: str = "") -> EditRun:
    """The same request (or a corrected one) again, on the page as it is now."""
    if run.status in EditRun.ACTIVE:
        raise ValidationError("This run is still being planned")
    if run.engine != "content":
        raise ValidationError("This run is the Visual Editor's: ask again there")
    if run.status in EditRun.OPEN:
        EditRun.objects.filter(pk=run.pk).update(status=EditRun.Status.DISCARDED, updated_at=timezone.now())
    return start(run.site, run.path, prompt or run.prompt, user, key=key, regenerated_from=run)


def preview_url(run: EditRun) -> str | None:
    if run.status != EditRun.Status.PROPOSED or not run.proposed:
        raise ValidationError("Only a proposal has a preview")
    try:
        return source_for(run.site).preview_document(run.path, run.proposed, edit=run.pk)
    except ValidationError:
        raise
    except Exception as exc:  # a build that failed is said, never shown as a preview
        raise ValidationError(f"The preview could not be built: {exc}"[:500]) from exc
