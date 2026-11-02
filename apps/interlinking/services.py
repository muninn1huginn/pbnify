"""What the API and the schedule ask of the engine: runs (one at a time per site), decisions on proposals.

A run is a job ("internal_linking", queue "generation": no keys to any server) on its LinkRun, so the site's own
jobs (a redeploy that publishing starts) are not mistaken for it, and a second run on the same site is refused
while one is going.
"""

from django.core.exceptions import ValidationError
from django.db import transaction
from django.utils import timezone

from apps.core.jobs import create_job
from apps.core.models import AuditLog, Job
from apps.core.tasks import enqueue_job

from .models import InterlinkSettings, LinkRun, LinkSuggestion

JOB = "internal_linking"
QUEUE = "generation"
K = LinkRun.Kind
S = LinkSuggestion.Status
DELETING = "deleting"  # in a link's `change`: the run that takes it out and deletes it (hidden from the lists)
MODES = {K.ANALYZE: ("analyze", "suggest", "auto"), K.SUGGEST: ("suggest", "auto"), K.AUTO: ("auto",)}


def active_run(site) -> LinkRun | None:
    return (LinkRun.objects.filter(site=site, status=LinkRun.Status.RUNNING, job__status__in=Job.ACTIVE)
            .order_by("pk").first())  # fmt: skip


def start(site, kind: str, user, *, dry_run: bool = False, full: bool = False, ids: list[int] | None = None,
          undo: LinkRun | None = None, delete: bool = False) -> LinkRun:  # fmt: skip
    """A run of the engine on the site, queued. `ids`: the approved proposals an apply puts in (all approved when
    empty), or the applied links a rollback takes out; `undo`: the run a rollback takes back (instead of ids);
    `delete`: a rollback deletes the links it took out (they are hidden from the lists meanwhile).

    Taking links out is allowed whatever the site's settings say."""
    cfg = InterlinkSettings.of(site)
    if not cfg.enabled and kind != K.ROLLBACK:
        raise ValidationError("Internal linking is switched off for this site (its settings)")
    if kind in MODES and cfg.mode not in MODES[kind]:
        raise ValidationError(f"The site's mode is {cfg.mode}: a {kind} run is not allowed (its settings)")
    if kind == K.ROLLBACK and undo is not None:
        if undo.site_id != site.pk or undo.kind not in (K.APPLY, K.AUTO):
            raise ValidationError("Only an apply or auto run of this site can be rolled back")
        if undo.dry_run or not undo.applied.filter(status=S.APPLIED).exists():
            raise ValidationError("That run has no applied links left to take back")
    elif kind == K.ROLLBACK:
        if not ids or not LinkSuggestion.objects.filter(site=site, status=S.APPLIED, pk__in=ids).exists():
            raise ValidationError("Say which run to roll back, or which applied links to take out")
    if kind == K.APPLY:
        chosen = LinkSuggestion.objects.filter(site=site, status=S.APPROVED)
        if ids:
            chosen = chosen.filter(pk__in=ids)
        if not chosen.exists():
            raise ValidationError("No approved proposal to apply")
    with transaction.atomic():
        from apps.sites.models import Site

        Site.objects.select_for_update().get(pk=site.pk)  # two requests at once: one run
        if busy := active_run(site):
            raise ValidationError(f"Run #{busy.pk} ({busy.kind}) is going on this site: wait for it")
        run = LinkRun.objects.create(site=site, kind=kind, dry_run=dry_run, started_by=user if getattr(
            user, "pk", None) else None, rolled_back=undo)  # fmt: skip
        job = create_job(JOB, run, user=user, params={"full": full, "ids": ids or [], "delete": delete})
        run.job = job
        run.save(update_fields=["job", "updated_at"])
        if delete and kind == K.ROLLBACK:
            for s in LinkSuggestion.objects.filter(site=site, status=S.APPLIED, pk__in=ids or []):
                s.change = {**s.change, DELETING: run.pk}
                s.save(update_fields=["change", "updated_at"])
    AuditLog.record(AuditLog.Kind.CONFIG, site, actor=user, action="internal_linking_run", run_kind=kind, run=run.pk,
                    dry_run=dry_run)  # fmt: skip
    enqueue_job(job, queue=QUEUE)
    run.refresh_from_db()
    return run


def cancel(run: LinkRun, user) -> LinkRun:
    """The run stops at its next page (what it saved so far stays, and can be rolled back)."""
    if run.status != LinkRun.Status.RUNNING or run.job is None:
        raise ValidationError("The run is not going")
    Job.objects.filter(pk=run.job_id, status__in=Job.ACTIVE).update(status=Job.Status.CANCELLED,
                                                                     updated_at=timezone.now())  # fmt: skip
    AuditLog.record(AuditLog.Kind.CONFIG, run.site, actor=user, action="internal_linking_cancel", run=run.pk)
    return run


def decide(suggestions, action: str, user) -> int:
    """approve | reject | reopen the proposals (only open ones: an applied link is rolled back, not rejected)."""
    allowed = {"approve": ([S.PROPOSED, S.REJECTED, S.FAILED], S.APPROVED),
               "reject": ([S.PROPOSED, S.APPROVED, S.FAILED], S.REJECTED),
               "reopen": ([S.REJECTED, S.FAILED, S.ROLLED_BACK], S.PROPOSED)}  # fmt: skip
    if action not in allowed:
        raise ValidationError("action: approve, reject or reopen")
    states, new = allowed[action]
    n = 0
    for s in suggestions:
        if s.status not in states:
            continue
        if new in (S.APPROVED, S.PROPOSED) and LinkSuggestion.objects.filter(
                site=s.site_id, source_path=s.source_path, target_path=s.target_path,
                status__in=[S.PROPOSED, S.APPROVED, S.APPLIED]).exclude(pk=s.pk).exists():  # fmt: skip
            continue  # another one for the same two pages is open
        s.status, s.decided_by, s.decided_at, s.error = new, user, timezone.now(), ""
        s.save(update_fields=["status", "decided_by", "decided_at", "error", "updated_at"])
        n += 1
    return n


def unmark(run: LinkRun) -> None:
    """The links the run was to delete and did not (it failed, or a page could not be changed): shown again."""
    for s in LinkSuggestion.objects.filter(site=run.site_id, **{f"change__{DELETING}": run.pk}):
        s.change = {k: v for k, v in s.change.items() if k != DELETING}
        s.save(update_fields=["change", "updated_at"])


def remove(suggestions, user, *, delete: bool) -> dict:
    """Links out of their pages and, with `delete`, gone: an applied one is taken out by a rollback run (one a
    site) and then deleted; any other is deleted now. Without `delete` only applied ones are taken out (and
    kept, rolled back). {"deleted": n, "runs": [run ids], "skipped": [{"id", "reason"}]}"""
    out = {"deleted": 0, "runs": [], "skipped": []}
    applied: dict[int, list[LinkSuggestion]] = {}
    for s in suggestions:
        if s.status == S.APPLIED:
            applied.setdefault(s.site_id, []).append(s)
        elif delete:
            s.delete()
            out["deleted"] += 1
        else:
            out["skipped"].append({"id": s.pk, "reason": "It is not in its page"})
    for items in applied.values():
        try:
            run = start(items[0].site, K.ROLLBACK, user, ids=[s.pk for s in items], delete=delete)
        except ValidationError as exc:
            out["skipped"] += [{"id": s.pk, "reason": " ".join(exc.messages)} for s in items]
            continue
        out["runs"].append(run.pk)
    if out["deleted"]:
        AuditLog.record(AuditLog.Kind.CONFIG, None, actor=user, action="internal_links_deleted", links=out["deleted"])
    return out
