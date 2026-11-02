"""What people do with placements, and who may.

Operators plan placements on the sites they can see, with the acceptors they are allowed to use, start the
preparation, edit the result and send it for approval. Approvers (admins, or users with the
linkplacement.approve_placement permission) approve the exact revision they saw. Only admins deploy, roll back
and take a placement out of a site. Every one of these leaves an audit record.
"""

import difflib
from pathlib import Path

from django.contrib.contenttypes.models import ContentType
from django.core.exceptions import PermissionDenied, ValidationError
from django.db import transaction
from django.db.models import CharField, Q
from django.db.models.functions import Cast
from django.utils import timezone

from apps.builder.files import read
from apps.core import remote
from apps.core.jobs import create_job
from apps.core.models import AuditLog, Job
from apps.core.tasks import enqueue_job
from apps.projects.access import is_admin, sites_for

from . import donors, markup
from .models import Acceptor, AnchorPlan, Placement, PlacementRevision
from .pages import PATH as PAGE_PATH
from .pages import Pages, duplicates, page_check
from .pipeline import PREPARE, PUBLISH, VERIFY
from .safety import UnsafeUrl, donor_path

S = Placement.Status
T = Placement.Type
DIFF_FILES = 4  # files shown in a diff; the rest are counted
DIFF_LINES = 400


def audit(action: str, target, *, actor=None, kind=AuditLog.Kind.CONFIG, **details) -> None:
    AuditLog.record(kind, target, actor=actor, action=f"link_placement_{action}", **details)


# --- who sees what ---------------------------------------------------------------------------------------


def can_approve(user) -> bool:
    return is_admin(user) or bool(user and user.is_authenticated and user.has_perm("linkplacement.approve_placement"))


def acceptors_for(user):
    """Admins: every acceptor. Operators: the active ones open to everybody or to them."""
    qs = Acceptor.objects.all()
    if is_admin(user):
        return qs
    return (
        qs.filter(status=Acceptor.Status.ACTIVE)
        .filter(Q(allowed_users__isnull=True) | Q(allowed_users=user))
        .distinct()
    )


def plans_for(user):
    qs = AnchorPlan.objects.all()
    return qs if is_admin(user) else qs.filter(created_by=user)


def placements_for(user):
    """The placements of the user's plans on sites the user can see (admins: all)."""
    qs = Placement.objects.all()
    if is_admin(user):
        return qs
    return qs.filter(plan__in=plans_for(user), donor_site__in=sites_for(user))


def jobs_for_placements(placements):
    ct = ContentType.objects.get_for_model(Placement)
    # a subquery: the ids as a list were 20 000 literals in the query
    ids = placements.annotate(sid=Cast("pk", CharField())).values("sid")
    return Job.objects.filter(content_type=ct, object_id__in=ids)


# --- checks of what an operator asks for -----------------------------------------------------------------


def placement_errors(placement: Placement, *, user=None) -> dict[str, str]:
    """Field → why the placement cannot be prepared as it is (empty = it can)."""
    errors = {}
    anchor = placement.anchor_text.strip()
    if not anchor or len(anchor) > 200 or any(c in anchor for c in "<>\n"):
        errors["anchor_text"] = "1–200 characters of plain text"
    if placement.acceptor.status != Acceptor.Status.ACTIVE:
        errors["acceptor"] = "The acceptor is inactive"
    elif user is not None and not acceptors_for(user).filter(pk=placement.acceptor_id).exists():
        errors["acceptor"] = "You may not use this acceptor"
    if user is not None and not sites_for(user).filter(pk=placement.donor_site_id).exists():
        errors["donor_site"] = "Not a site of yours"
    if placement.placement_type == T.EXISTING_PAGE:
        try:
            path = donor_path(placement.donor_site.domain.name, placement.source_page_url)
        except UnsafeUrl as exc:
            errors["source_page_url"] = str(exc)
        else:
            if path == "/":
                errors["source_page_url"] = "That is the home page: choose Homepage"
    elif placement.placement_type == T.NEW_PAGE:
        if not placement.new_page_topic.strip():
            errors["new_page_topic"] = "The new page's topic is required"
        if placement.nav_placement not in Placement.Nav.values:
            errors["nav_placement"] = "Footer, header or none"
        if placement.new_page_path:
            try:
                path = donor_path(placement.donor_site.domain.name, placement.new_page_path)
            except UnsafeUrl as exc:
                errors["new_page_path"] = str(exc)
            else:
                if not PAGE_PATH.match(path if path.endswith("/") else f"{path}/"):
                    errors["new_page_path"] = "Lowercase letters, digits and hyphens, like /tea-guide/"
                else:
                    placement.new_page_path = path if path.endswith("/") else f"{path}/"
    if placement.link_kind not in Placement.LinkKind.values:
        errors["link_kind"] = "Paid, affiliate or editorial"
    return errors


def check_new(placement: Placement, user, pages: Pages | None = None) -> tuple[dict[str, str], list[dict]]:
    """Everything that decides whether a placement can be made as asked: (errors, possible duplicates).

    Besides the fields: the donor can take a placement now, an existing page exists (else: make it a new page,
    which the operator confirms), a new page's address is free (else: place on that page) and nothing like it
    is there already (the records and the live HTML). The form and the CSV import both come through here."""
    errors = placement_errors(placement, user=user)
    if errors:
        return errors, []
    site = placement.donor_site
    if found := donors.problems(site, check_busy=False):
        return {"donor_site": "Not available: " + "; ".join(found)}, []
    own = pages is None
    pages = pages or Pages(site)
    try:
        if placement.placement_type == T.EXISTING_PAGE:
            check = page_check(site, placement.source_page_url, pages)
            if not check["exists"]:
                errors["source_page_url"] = (f"There is no page at {check['path']} (HTTP {check.get('status')}): "
                                             "create it as a new page instead")  # fmt: skip
        elif placement.placement_type == T.NEW_PAGE and placement.new_page_path:
            if pages.get(placement.new_page_path).exists:
                errors["new_page_path"] = f"{placement.new_page_path} is already a page: place the link on it instead"
        return errors, ([] if errors else duplicates(placement, pages))
    finally:
        if own:
            pages.close()


def refresh_plan(plan: AnchorPlan) -> None:
    statuses = set(plan.placements.values_list("status", flat=True))
    if not statuses or statuses <= {S.DRAFT}:
        status = AnchorPlan.Status.DRAFT
    elif statuses & {S.QUEUED, S.ANALYZING, S.GENERATING, S.READY_FOR_REVIEW, S.APPROVED, S.DEPLOYING, S.DRAFT}:
        status = AnchorPlan.Status.RUNNING
    else:
        status = AnchorPlan.Status.DONE
    if plan.status != status:
        AnchorPlan.objects.filter(pk=plan.pk).update(status=status, updated_at=timezone.now())


# --- preparing -------------------------------------------------------------------------------------------


def _start(placement: Placement, user, job_type: str, queue: str, params: dict, status: str | None) -> Job:
    with transaction.atomic():
        row = Placement.locked(placement.pk)
        if row.status in Placement.WORKING:
            raise ValidationError(f"The placement is {row.get_status_display().lower()}: wait for it to finish")
        job = create_job(job_type, row, user=user, params=params)
        row.job = job
        row.save(update_fields=["job", "updated_at"])
        if status:
            row.set_status(status)
    enqueue_job(job, queue=queue)
    job.refresh_from_db()
    placement.refresh_from_db()
    return job


def prepare(placement: Placement, user, *, notes: str = "") -> Job:
    """Claude writes (or rewrites) the placement: a new revision and its preview."""
    errors = placement_errors(placement, user=user)
    if errors:
        raise ValidationError(errors)
    job = _start(placement, user, PREPARE, "generation", {"mode": "generate", "notes": notes[:2000]}, S.QUEUED)
    audit("prepare", placement, actor=user, job=job.pk)
    refresh_plan(placement.plan)
    return job


def run_plan(plan: AnchorPlan, user) -> list[Job]:
    """Prepare every placement of the plan that has not been prepared yet (or failed): queued, at most
    LinkPlacementSettings.max_parallel written at once."""
    jobs = []
    for placement in plan.placements.filter(status__in=[S.DRAFT, S.FAILED]).select_related(
        "acceptor", "donor_site__domain"
    ):
        if not placement_errors(placement, user=user):
            jobs.append(prepare(placement, user))
    return jobs


def edit(placement: Placement, user, fields: dict, note: str = "") -> Job:
    """An operator's change of the current revision: a new revision, its preview built by a job."""
    from .writing import edited_change

    if placement.current_revision is None:
        raise ValidationError("Nothing to edit yet: prepare the placement first")
    fields = dict(fields)
    if placement.placement_type != T.NEW_PAGE:
        sections = _sections(placement)
        fields["section_ids"] = [s["id"] for s in sections]
        if isinstance(fields.get("section"), dict):  # the place is the page's (its heading too), not the client's
            wanted = str(fields["section"].get("id", "end"))
            after = fields["section"].get("after")
            fields["section"] = markup.place_of(sections, f"{wanted}:{after}" if isinstance(after, int) else wanted)
    try:
        change = edited_change(placement, placement.current_revision.change, fields)
    except ValueError as exc:
        raise ValidationError(str(exc)) from exc
    if change == placement.current_revision.change:
        raise ValidationError("Nothing changed")
    job = _start(placement, user, PREPARE, "generation", {"mode": "edit", "change": change, "note": note or "Edited"},
                 S.QUEUED)  # fmt: skip
    audit("edited", placement, actor=user, job=job.pk)
    return job


def use_suggestion(placement: Placement, user, use: str) -> Job:
    """A page that did not fit: prepare again on the page Claude suggested, or as a new page on its topic."""
    suggestion = placement.suggestion or {}
    if placement.status != S.FAILED or placement.in_site or not suggestion:
        raise ValidationError("There is no suggestion to follow")
    if use == "page" and suggestion.get("alternative_page"):
        fields = {"placement_type": T.EXISTING_PAGE, "source_page_url": suggestion["alternative_page"]}
    elif use == "new_page" and suggestion.get("new_page_topic"):
        fields = {"placement_type": T.NEW_PAGE, "new_page_topic": suggestion["new_page_topic"][:300]}
    else:
        raise ValidationError("Use “page” or “new_page”, as suggested")
    for name, value in fields.items():
        setattr(placement, name, value)
    if errors := placement_errors(placement, user=user):
        raise ValidationError(errors)
    placement.set_status(S.DRAFT, suggestion={}, **fields)
    audit("suggestion_used", placement, actor=user, **fields)
    return prepare(placement, user)


def restore(placement: Placement, user, number) -> Job:
    """Bring back an earlier revision: it becomes the next revision, with its preview, to review and approve."""
    if not str(number).isdigit():
        raise ValidationError("revision: the number of the revision to bring back")
    revision = placement.revisions.filter(number=int(number)).first()
    if revision is None:
        raise ValidationError(f"No revision {number}")
    if placement.current_revision and revision.change == placement.current_revision.change:
        raise ValidationError(f"Revision {number} is what the placement is now")
    job = _start(placement, user, PREPARE, "generation",
                 {"mode": "edit", "change": revision.change, "note": f"Restored r{number}"}, S.QUEUED)  # fmt: skip
    audit("restored", placement, actor=user, revision=number, job=job.pk)
    return job


def confirm_duplicate(placement: Placement, user, found: list[dict]) -> None:
    """The operator made the placement although it looks like a duplicate: who, when and why it looked so."""
    placement.duplicate_confirmed_by, placement.duplicate_confirmed_at = user, timezone.now()
    placement.save(update_fields=["duplicate_confirmed_by", "duplicate_confirmed_at", "updated_at"])
    audit("duplicate_confirmed", placement, actor=user, reasons=[d["reason"] for d in found])


def rebuild_preview(placement: Placement, user) -> Job:
    if placement.current_revision is None:
        raise ValidationError("Nothing to preview yet")
    restore = placement.status if placement.status not in Placement.WORKING else S.READY_FOR_REVIEW
    return _start(placement, user, PREPARE, "generation", {"mode": "preview", "restore_status": restore}, None)


def _sections(placement: Placement) -> list[dict]:
    """The sections of the placement's page when its current revision was written: where the block may go."""
    return (placement.current_revision.analysis or {}).get("sections") or []


# --- review, approval, deploy ----------------------------------------------------------------------------


def submit(placement: Placement, user) -> None:
    if placement.status != S.READY_FOR_REVIEW or placement.current_revision is None:
        raise ValidationError("Only a prepared placement can be sent for approval")
    if placement.current_revision.blockers:
        raise ValidationError("The preview has problems: fix them (edit or regenerate) first")
    placement.set_status(S.READY_FOR_REVIEW, submitted_at=timezone.now())
    audit("submitted", placement, actor=user, revision=placement.current_revision.number)


def send_back(placement: Placement, user, notes: str) -> None:
    if not can_approve(user):
        raise PermissionDenied("You may not review placements")
    if placement.status != S.READY_FOR_REVIEW:
        raise ValidationError("Only a placement waiting for approval can be sent back")
    if not notes:
        raise ValidationError("Say what to change")
    placement.set_status(S.READY_FOR_REVIEW, error=f"Sent back: {notes}"[:4000], submitted_at=None)
    audit("sent_back", placement, actor=user, kind=AuditLog.Kind.APPROVAL, notes=notes)


def approve(placement: Placement, user, content_hash_seen: str) -> None:
    """Approve exactly the revision the approver looked at."""
    if not can_approve(user):
        raise PermissionDenied("You may not approve placements")
    with transaction.atomic():
        row = Placement.locked(placement.pk)
        revision = row.current_revision
        if row.status != S.READY_FOR_REVIEW or revision is None:
            raise ValidationError(f"The placement is {row.get_status_display().lower()}: nothing to approve")
        if revision.content_hash != content_hash_seen:
            raise ValidationError("The placement changed since you looked at it: open it again")
        if revision.blockers:
            raise ValidationError("The preview has problems: it cannot be approved")
        if row.preview.get("revision") != revision.pk:
            raise ValidationError("The preview is not of this revision: rebuild it and look again")
        row.set_status(S.APPROVED, approved_revision=revision, approved_by=user, approved_at=timezone.now())
    audit("approved", placement, actor=user, kind=AuditLog.Kind.APPROVAL, revision=revision.number,
          content_hash=revision.content_hash)  # fmt: skip


def deploy(placement: Placement, user) -> Job:
    """Publish the approved revision: the site is rebuilt with it, deployed and checked live."""
    if not is_admin(user):
        raise PermissionDenied("Only admins deploy placements")
    if placement.status != S.APPROVED or placement.approved_revision is None:
        raise ValidationError("Approve the placement first")
    found = donors.problems(placement.donor_site, check_busy=False)
    if found:
        raise ValidationError("The donor cannot be deployed now: " + "; ".join(found))
    job = _start(placement, user, PUBLISH, "deploy", {"revision": placement.approved_revision_id}, None)
    audit("deploy", placement, actor=user, job=job.pk, revision=placement.approved_revision.number)
    return job


def verify_now(placement: Placement, user) -> Job:
    if not placement.in_site:
        raise ValidationError("The placement is not in the site")
    job = create_job(VERIFY, placement, user=user)
    enqueue_job(job, queue="monitoring")
    job.refresh_from_db()
    return job


def last_publish(placement: Placement) -> Job | None:
    return (Job.objects.filter(job_type=PUBLISH, content_type=ContentType.objects.get_for_model(Placement),
                               object_id=str(placement.pk)).order_by("-created_at").first())  # fmt: skip


def rollback(placement: Placement, user) -> str:
    """Undo the placement's last deploy: the site goes back to the release before it, and the placement to what
    that release contains. Only while nothing was deployed on the site since (else: take it out)."""
    from apps.deploy import tasks as deploy_tasks

    if not is_admin(user):
        raise PermissionDenied("Only admins roll back")
    site = placement.donor_site
    job = last_publish(placement)
    lock = job.steps.filter(name="lock_site", status="done").first() if job else None
    if not placement.deployed_release or lock is None or site.current_release != placement.deployed_release:
        raise ValidationError("The site has changed since this deploy: take the placement out of the site instead")
    previous = lock.output["previous"]
    if not previous.get("release"):
        raise ValidationError("There is no release before this deploy: take the placement out of the site instead")
    if busy := donors.busy_job(site):
        raise ValidationError(f"Job #{busy.pk} ({busy.job_type}) is changing the site: wait for it")
    release = remote.call(deploy_tasks.rollback_site, site.pk, previous["release"], queue="deploy")
    with transaction.atomic():
        row = Placement.locked(placement.pk)
        back = previous["published_revision"] if previous["in_site"] else row.published_revision_id
        row.set_status(
            S.PUBLISHED if previous["in_site"] else S.ROLLED_BACK,
            error=f"Rolled back to release {release}",
            published_revision_id=back,
            in_site=previous["in_site"],
            deployed_release=release if previous["in_site"] else "",
        )
    audit("rolled_back", placement, actor=user, release=release)
    refresh_plan(placement.plan)
    return release


def unpublish(placement: Placement, user) -> Job:
    """Take the placement out of the site: the site is rebuilt and redeployed without it."""
    if not placement.in_site:
        raise ValidationError("The placement is not in the site")
    done = take_out([placement], user)
    if done["skipped"]:
        reason = done["skipped"][0]["reason"]
        raise (PermissionDenied if reason == ADMINS_TAKE_OUT else ValidationError)(reason)
    return Job.objects.get(pk=done["redeploys"][0])


ADMINS_TAKE_OUT = "Only admins take placements out of sites"


def why_not_removed(placement: Placement, user) -> str:
    """Why the placement cannot be taken out of its site (or deleted) now; "" when it can."""
    if placement.status in Placement.WORKING:
        return f"It is {placement.get_status_display().lower()}: wait for it to finish"
    if placement.in_site:
        if not is_admin(user):
            return ADMINS_TAKE_OUT
        if busy := donors.busy_job(placement.donor_site):
            return f"Job #{busy.pk} ({busy.job_type}) is changing {placement.donor_site}: wait for it"
    return ""


def take_out(placements, user, *, delete: bool = False) -> dict:
    """Take the placements out of their sites, and with `delete` delete them too (those not in a site are only
    deleted). Each site they were in is rebuilt and redeployed without them, once however many of its placements
    go. Those that cannot (why_not_removed) are skipped with the reason.
    {"done": [ids], "skipped": [{"id", "reason"}], "redeploys": [job ids]}"""
    out = {"done": [], "skipped": [], "redeploys": []}
    sites, plans = {}, {}
    for placement in placements:
        if not delete and not placement.in_site:
            out["skipped"].append({"id": placement.pk, "reason": "It is not in the site"})
            continue
        if reason := why_not_removed(placement, user):
            out["skipped"].append({"id": placement.pk, "reason": reason})
            continue
        with transaction.atomic():
            row = Placement.locked(placement.pk)
            if row.status in Placement.WORKING:  # started meanwhile
                out["skipped"].append({"id": row.pk, "reason": why_not_removed(row, user)})
                continue
            if row.in_site:
                sites[row.donor_site_id] = row.donor_site
            plans[row.plan_id] = row.plan
            if delete:
                audit("deleted", None, actor=user, placement=row.pk, anchor=row.anchor_text, in_site=row.in_site,
                      site=row.donor_site_id)  # fmt: skip
                row.delete()
            else:
                row.set_status(S.ROLLED_BACK, error="Taken out of the site", in_site=False, deployed_release="")
                audit("unpublished", row, actor=user)
        out["done"].append(placement.pk)
    for site in sites.values():
        job = create_job("redeploy_site", site, user=user)
        enqueue_job(job, queue="deploy")
        out["redeploys"].append(job.pk)
    for plan in plans.values():
        refresh_plan(plan)
    return out


def delete(placements, user) -> dict:
    """Delete the placements; one in a site is taken out of it first (take_out)."""
    return take_out(placements, user, delete=True)


# --- what the reviewer sees ------------------------------------------------------------------------------


def preview_files(placement: Placement) -> tuple[Path, Path] | None:
    """(preview, base) directories of the current preview, if it is still on disk."""
    preview = placement.preview or {}
    root, base = Path(preview.get("root") or "/nonexistent"), Path(preview.get("base") or "/nonexistent")
    return (root, base) if root.is_dir() and base.is_dir() else None


def diff(placement: Placement) -> dict:
    """The unified diff of the preview against the site without the placement, a few files at most."""
    dirs = preview_files(placement)
    if dirs is None:
        return {"files": [], "more": 0, "available": False}
    root, base = dirs
    changed = list(dict.fromkeys(placement.preview.get("changed") or []))
    main = [f for f in changed if not f.endswith(".xml")][:1]
    ordered = (
        main
        + [f for f in changed if f.endswith(".xml")]
        + [f for f in changed if f not in main and not f.endswith(".xml")]
    )
    out = []
    for rel in ordered[:DIFF_FILES]:
        before = read(base, rel).splitlines() if (base / rel).is_file() else []
        after = read(root, rel).splitlines()
        lines = list(difflib.unified_diff(before, after, f"a/{rel}", f"b/{rel}", n=2, lineterm=""))
        out.append({"file": rel, "new": not before, "lines": lines[:DIFF_LINES], "truncated": len(lines) > DIFF_LINES})
    return {"files": out, "more": max(0, len(ordered) - DIFF_FILES), "available": True}


def revision_json(revision: PlacementRevision | None) -> dict | None:
    if revision is None:
        return None
    return {
        "id": revision.pk,
        "number": revision.number,
        "change": revision.change,
        "content_hash": revision.content_hash,
        "author_kind": revision.author_kind,
        "author": getattr(revision.author, "username", None),
        "model": revision.model,
        "prompt_version": revision.prompt_version_id,
        "analysis": revision.analysis,
        "checks": revision.checks,
        "note": revision.note,
        "created_at": revision.created_at,
    }
