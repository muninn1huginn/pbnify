"""What an admin does with a plan and its posts. Each change is audited; one that touches a live site
redeploys it like any other change (only when nothing else is changing the site)."""

from django.core.exceptions import ValidationError
from django.utils import timezone

from apps.core.jobs import create_job
from apps.core.models import AuditLog
from apps.core.tasks import enqueue_job
from apps.linkplacement import donors
from apps.notifications.events import resolve

from . import answers
from .linking import varied
from .models import Post, PublishingPlan
from .schedule import ensure_upcoming, failure_key, stall_key, write, writing_jobs

S = Post.Status
EDITABLE = (S.REVIEW, S.SCHEDULED, S.PUBLISHED)  # not while publishing: its deploy carries the text as it was


def audit(action: str, obj, user, **details) -> None:
    AuditLog.record(AuditLog.Kind.CONFIG, obj, actor=user, action=f"publishing_{action}", **details)


def plan_for(site) -> PublishingPlan:
    """The site's plan; a new one links its posts in the site's own way (linking.varied)."""
    return PublishingPlan.objects.get_or_create(site=site, defaults=varied(site.domain.name))[0]


def save_plan(plan: PublishingPlan, fields: dict, user) -> PublishingPlan:
    """The plan's settings; switched on, its first posts are planned at once. Saving a stopped plan starts it
    again: the admin has looked."""
    for k, v in fields.items():
        setattr(plan, k, v)
    was_stalled = plan.stalled
    plan.failures, plan.stalled = 0, ""
    plan.save()
    if was_stalled:
        resolve("publishing.failed", obj=plan.site, dedup_key=stall_key(plan), message=f"Started again by {user}")
    audit("plan", plan.site, user, fields=sorted(fields))
    if plan.enabled:
        ensure_upcoming(plan)
    return plan


def _not_busy(site) -> None:
    if busy := donors.busy_job(site):
        raise ValidationError(f"Job #{busy.pk} ({busy.job_type}) is changing the site: try again when it is done")


def _redeploy(site, user):
    job = create_job("redeploy_site", site, user=user)
    enqueue_job(job, queue="deploy")
    return job


def approve(post: Post, user) -> Post:
    if post.status != S.REVIEW:
        raise ValidationError(f"The post is {post.get_status_display().lower()}, not waiting for review")
    Post.objects.filter(pk=post.pk).update(status=S.SCHEDULED, approved_by=user, approved_at=timezone.now(),
                                           approved_hash=post.content_hash())  # fmt: skip
    audit("approved", post.site, user, post=post.pk, title=post.title)
    post.refresh_from_db()
    return post


def publish_now(post: Post, user) -> Post:
    """Goes out at the next round (within half an hour) instead of on its date."""
    if post.status not in (S.REVIEW, S.SCHEDULED):
        raise ValidationError("Only a written post can be published")
    now = timezone.now()
    extra = {"approved_by": user, "approved_at": now, "approved_hash": post.content_hash()}
    Post.objects.filter(pk=post.pk).update(status=S.SCHEDULED, publish_at=now, **extra)
    audit("publish_now", post.site, user, post=post.pk)
    post.refresh_from_db()
    return post


def regenerate(post: Post, user, notes: str = ""):
    """The article written again (the same topic unless it never got one), with the admin's notes. A post on
    the site stays as it is until the new text is published."""
    if post.in_site:
        raise ValidationError("A published post is edited, not written again")
    if post.status == S.WRITING or writing_jobs().filter(object_id=str(post.pk)).exists():
        raise ValidationError("The post is being written")
    Post.objects.filter(pk=post.pk).update(status=S.PLANNED, error="")
    audit("regenerate", post.site, user, post=post.pk)
    return write(post, user=user, notes=notes)


def edit(post: Post, fields: dict, user) -> Post:
    """An admin's change of the text or the date, checked like Claude's answer. A published post's change goes
    live with a redeploy."""
    if post.status not in EDITABLE:
        raise ValidationError("Only a written post can be edited")
    if post.status == S.PUBLISHED:
        _not_busy(post.site)
    current = {"title": post.title, "meta_description": post.meta_description, "summary": post.summary,
               "blocks": post.blocks, "links": post.links}  # fmt: skip
    data = current | {k: v for k, v in fields.items() if k != "publish_at"}
    if set(fields) - {"publish_at"}:
        pages = {link["path"]: "" for link in current["links"]}  # the pages it links to stay the ones it may
        problems = answers.check_article(data, {"keyword": "", "words": 0, "pages": pages}, edited=True)
        if problems:
            raise ValidationError(problems)
        data = answers.clean(data)
    update = {k: v for k, v in data.items() if k in fields}
    if "publish_at" in fields:
        if post.status == S.PUBLISHED:
            raise ValidationError("A published post keeps its date")
        update["publish_at"] = fields["publish_at"]
    if "blocks" in update:
        update["words"] = answers.word_count(update["blocks"])
    Post.objects.filter(pk=post.pk).update(**update)
    audit("edited", post.site, user, post=post.pk, fields=sorted(fields))
    post.refresh_from_db()
    if post.status == S.SCHEDULED and post.plan.review and not post.approved:
        Post.objects.filter(pk=post.pk).update(status=S.REVIEW)  # changed after it was approved: approved again
        post.refresh_from_db()
    if post.status == S.PUBLISHED:
        _redeploy(post.site, user)
    return post


def skip(post: Post, user):
    """Out of the plan; a post on the site is taken out of it (redeploy). Another is planned in its place."""
    if post.status in (S.WRITING, S.PUBLISHING):
        raise ValidationError(f"The post is {post.get_status_display().lower()}: wait for it")
    was_live = post.status == S.PUBLISHED
    if was_live:
        _not_busy(post.site)
    Post.objects.filter(pk=post.pk).update(status=S.SKIPPED)
    if post.status == S.FAILED:  # out of the plan: nothing left to fix
        resolve("publishing.failed", obj=post.site, dedup_key=failure_key(post), message=f"Skipped by {user}")
    audit("skipped", post.site, user, post=post.pk, was_live=was_live)
    job = _redeploy(post.site, user) if was_live else None
    if post.plan.enabled:
        ensure_upcoming(post.plan)
    return job
