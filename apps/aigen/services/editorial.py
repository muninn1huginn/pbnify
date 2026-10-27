"""What operators do to a draft: edit or regenerate a page, approve or reject it, edit the plan, continue,
pause, resume or cancel the run.
"""

from decimal import Decimal

from django.conf import settings
from django.core.exceptions import PermissionDenied, ValidationError
from django.db import transaction

from apps.core.jobs import StepContext, StepRetry, create_job, register_pipeline
from apps.core.models import AuditLog
from apps.core.tasks import enqueue_job
from apps.seo.services import approve_structures, site_words

from ..models import (
    EditorialApproval,
    GeneratedPage,
    GenerationRun,
    PageRevision,
    SiteBlueprint,
)
from ..providers import ProviderError
from ..runtime import Halt, P, R, call, cancel_now, cost, ensure_editable, guard, void_release
from ..validation import (
    BlueprintInvalid,
    check_blueprint,
    check_content,
)
from .pipeline import accept, materialize_pages, next_blueprint_version, reserve_locales
from .prompting import output_tokens, page_key, page_request
from .revisions import new_revision, qa_context, qa_page
from .runs import can_approve, launch


def edit_page(page: GeneratedPage, data: dict, user, *, base_revision: int | None) -> PageRevision:
    """An operator's edit = a new revision. `base_revision` must be the current one (optimistic lock)."""
    run = page.run
    ensure_editable(run)
    if page.archived_at:
        raise ValidationError("The page is archived: restore it first")
    if base_revision != page.current_revision_id:
        raise ValidationError("The page changed since you opened it: reload and edit the latest revision")
    problems = check_content(data)
    if problems:
        raise ValidationError(problems)
    rev = new_revision(page, data, author_kind=PageRevision.Author.OPERATOR, author=user, note="edited")
    AuditLog.record(AuditLog.Kind.CONFIG, page, actor=user, action="aigen_page_edited", revision=rev.pk)
    void_release(run, f"page {page} edited", user)
    page.refresh_from_db()
    qa_page(page, qa_context(run))
    return rev


def regenerate(page: GeneratedPage, user, notes: str = ""):
    """Write the page again (a job, one at a time per page); the result is a new revision for review."""
    run = page.run
    ensure_editable(run)
    with transaction.atomic():
        locked = GeneratedPage.objects.select_for_update().get(pk=page.pk)
        if locked.status == P.GENERATING:
            raise ValidationError("This page is being written already")
        locked.status = P.GENERATING
        locked.save(update_fields=["status", "updated_at"])
    job = create_job("aigen_regenerate", page, user=user, params={"notes": notes[:2000]})
    AuditLog.record(AuditLog.Kind.CONFIG, page, actor=user, action="aigen_page_regenerate", notes=notes[:500])
    enqueue_job(job, queue="generation")
    job.refresh_from_db()
    return job


def regenerate_step(ctx: StepContext):
    page = GeneratedPage.objects.select_related("run__site__domain").get(pk=ctx.job.object_id)
    run = page.run
    try:
        guard(run, next_cost=cost(run.snapshot["model"], 4000, output_tokens(site_words(run.site))))
    except (StepRetry, Halt) as exc:
        GeneratedPage.objects.filter(pk=page.pk).update(status=P.DRAFT if page.current_revision_id else P.PLANNED)
        raise ValueError(f"Not regenerated: {exc}") from exc
    req = page_request(
        run,
        page,
        notes=f"Editor's notes for this version: {ctx.job.params.get('notes')}" if ctx.job.params.get("notes") else "",
    )
    if req is None:
        raise ValueError("The source page has no content to translate")
    try:
        data = call(run, req, key=f"{page_key(run, page)}:regen{ctx.job.pk}", step="regenerate", page=page)
    except ProviderError as exc:
        GeneratedPage.objects.filter(pk=page.pk).update(status=P.DRAFT if page.current_revision_id else P.PLANNED)
        if exc.transient:
            raise StepRetry(str(exc), countdown=max(exc.retry_after, 30)) from exc
        raise
    ok = accept(run, page, data, model=run.snapshot["model"], author=ctx.job.started_by, note="regenerated")
    if not ok:
        GeneratedPage.objects.filter(pk=page.pk).update(status=P.DRAFT if page.current_revision_id else P.PLANNED)
        raise ValueError("Claude's answer failed validation; the page keeps its previous revision")
    void_release(run, f"page {page} regenerated", ctx.job.started_by)
    page.refresh_from_db()
    qa_page(page, qa_context(run))
    return {"revision": page.current_revision_id}


@register_pipeline("aigen_regenerate")
def aigen_regenerate_steps():
    return [("regenerate", regenerate_step)]


def approve_pages(pages_revisions: list[tuple[GeneratedPage, int]], user, notes: str = "") -> int:
    """Approve exactly these revisions. Each must still be the page's current one and have no blockers."""
    if not can_approve(user):
        raise PermissionDenied("You may not approve content")
    with transaction.atomic():
        for page, revision_id in pages_revisions:
            page = GeneratedPage.objects.select_for_update().select_related("run").get(pk=page.pk)
            ensure_editable(page.run)
            if page.current_revision_id != revision_id:
                raise ValidationError(f"{page}: revision {revision_id} is not the current one")
            if page.qa.get("revision") != revision_id:
                raise ValidationError(f"{page}: QA has not checked this revision yet")
            if any(i["severity"] == "blocker" for i in page.qa.get("issues", [])):
                raise ValidationError(f"{page}: fix the blockers first")
            page.approved_revision_id = revision_id
            page.status = P.APPROVED
            page.save(update_fields=["approved_revision", "status", "updated_at"])
            EditorialApproval.objects.create(
                page=page,
                revision_id=revision_id,
                decision="approve",
                approver=user,
                notes=notes,
                content_hash=page.current_revision.content_hash,
            )
            AuditLog.record(
                AuditLog.Kind.APPROVAL, page, actor=user, action="aigen_page_approved", revision=revision_id
            )
    return len(pages_revisions)


def reject_page(page: GeneratedPage, user, notes: str = "") -> None:
    if not can_approve(user):
        raise PermissionDenied("You may not approve content")
    ensure_editable(page.run)
    EditorialApproval.objects.create(
        page=page,
        revision=page.current_revision,
        decision="reject",
        approver=user,
        notes=notes,
        content_hash=page.current_revision.content_hash if page.current_revision else "",
    )
    page.approved_revision = None
    page.status = P.NEEDS_REVIEW
    page.save(update_fields=["approved_revision", "status", "updated_at"])
    AuditLog.record(AuditLog.Kind.APPROVAL, page, actor=user, action="aigen_page_rejected", notes=notes[:500])
    void_release(page.run, f"page {page} rejected", user)


def save_blueprint(run: GenerationRun, data: dict, user) -> SiteBlueprint:
    """The operator's edit of the plan, while the run waits for the blueprint review."""
    if run.status != R.AWAITING_BLUEPRINT:
        raise ValidationError("The plan can be edited only while the run waits for its review")
    data = {k: v for k, v in data.items() if not k.startswith("_")}
    try:
        data = check_blueprint(
            data,
            pages=run.snapshot["spec"]["page_target"],
            mix=run.snapshot["spec"]["page_mix"],
            keywords=run.snapshot["spec"].get("keywords"),
        )
    except BlueprintInvalid as exc:
        raise ValidationError(exc.problems) from exc
    reserve_locales(data, run.locales)
    bp = SiteBlueprint.objects.create(
        run=run, version=next_blueprint_version(run), data=data, author_kind="operator", author=user
    )
    AuditLog.record(AuditLog.Kind.CONFIG, run, actor=user, action="aigen_blueprint_edited", version=bp.version)
    return bp


def continue_run(run: GenerationRun, user) -> GenerationRun:
    """After the blueprint review: research and write the pages. After the structure review: the structures are
    approved as they stand and the pages are written."""
    if run.status == R.AWAITING_STRUCTURE:
        n = approve_structures(run, user)
        run.transition(R.GENERATING)
        AuditLog.record(AuditLog.Kind.CONFIG, run, actor=user, action="aigen_structures_approved", pages=n)
        launch(run, user)
        return run
    if run.status != R.AWAITING_BLUEPRINT:
        raise ValidationError("The run is not waiting for a review")
    if run.blueprint() is None or run.blueprint().data.get("_problems"):
        raise ValidationError("Save a valid plan first")
    materialize_pages(run)
    run.transition(R.GENERATING)
    AuditLog.record(AuditLog.Kind.CONFIG, run, actor=user, action="aigen_blueprint_approved")
    launch(run, user)
    return run


def pause(run: GenerationRun, user) -> None:
    if run.status not in GenerationRun.ACTIVE:
        raise ValidationError("Only a running generation can be paused")
    GenerationRun.objects.filter(pk=run.pk).update(pause_requested=True)
    AuditLog.record(AuditLog.Kind.CONFIG, run, actor=user, action="aigen_run_paused")


def resume(run: GenerationRun, user, *, budget_cap: Decimal | None = None) -> None:
    run.refresh_from_db()
    if run.status not in (R.PAUSED, R.PAUSED_BUDGET, R.FAILED) and not run.pause_requested:
        raise ValidationError("The run is not paused")
    if budget_cap is not None:
        if budget_cap <= run.cost_usd:
            raise ValidationError(f"The new cap must be above what is spent (${run.cost_usd:.2f})")
        snap = run.snapshot
        snap["spec"]["budget_cap_usd"] = str(budget_cap)
        GenerationRun.objects.filter(pk=run.pk).update(snapshot=snap)
    GenerationRun.objects.filter(pk=run.pk).update(pause_requested=False, retry_count=0)
    if run.status in (R.PAUSED, R.PAUSED_BUDGET, R.FAILED):
        run.transition(R.QUEUED)
    AuditLog.record(
        AuditLog.Kind.CONFIG,
        run,
        actor=user,
        action="aigen_run_resumed",
        budget_cap=str(budget_cap) if budget_cap else None,
    )
    from apps.core.jobs import reset_step
    from apps.core.models import Job

    job = run.job
    if job is None or job.status in (Job.Status.SUCCEEDED, Job.Status.CANCELLED):
        launch(run, user)
    elif job.status == Job.Status.FAILED:
        reset_step(job)
        enqueue_job(job, queue="generation")
    elif settings.CELERY_TASK_ALWAYS_EAGER:  # WAITING: under Celery the scheduled retry picks it up
        enqueue_job(job, queue="generation")


def cancel(run: GenerationRun, user) -> None:
    if run.status in GenerationRun.FINAL:
        raise ValidationError("The run has finished already")
    GenerationRun.objects.filter(pk=run.pk).update(cancel_requested=True)
    run.refresh_from_db()
    if run.status not in GenerationRun.ACTIVE:  # nothing in flight will see the flag: cancel now
        cancel_now(run)
    AuditLog.record(AuditLog.Kind.CONFIG, run, actor=user, action="aigen_run_cancelled")
