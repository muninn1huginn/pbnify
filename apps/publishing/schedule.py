"""When posts are written and published, run every half hour by beat (tasks.tick):

1. every enabled plan keeps UPCOMING posts dated ahead. The dates vary around the plan's mean interval and fall
   at a random time of day, so no two sites publish to the same rhythm;
2. a planned post is written WRITE_AHEAD before its date (a few days more when it waits for review), a few at a
   time (the "publishing_write" job, queue "generation");
3. a written (and approved) post whose date has come is put in the site, and the site is redeployed, as any
   other change of a live site is: only when nothing else is changing it;
4. a published post is looked for on the live site.
"""

import logging
import random
from datetime import timedelta

from django.db import transaction
from django.db.models import Q
from django.utils import timezone

from apps.core.jobs import create_job
from apps.core.models import Job
from apps.core.tasks import enqueue_job
from apps.linkplacement import donors
from apps.linkplacement.pages import Pages
from apps.notifications.events import emit, resolve

from .models import Post, PublishingPlan
from .site import free_hub, live_build

log = logging.getLogger(__name__)
S = Post.Status
UPCOMING = 2
WRITE_AHEAD = timedelta(days=2)
REVIEW_AHEAD = timedelta(days=5)
MAX_WRITING = 3  # posts written at once, across sites
LIVE_GRACE = timedelta(hours=6)  # a published post not on the live site by then is a failure
SPREAD = (0.6, 1.4)  # of the mean interval
DAY_HOURS = (8, 21)  # local hours a post may go out
WRITE_JOB = "publishing_write"


def interval(plan: PublishingPlan) -> timedelta:
    return timedelta(days=30.4 / max(1, plan.posts_per_month))


def at_random_hour(when, rng: random.Random):
    when = timezone.localtime(when)
    return when.replace(hour=rng.randint(DAY_HOURS[0], DAY_HOURS[1] - 1), minute=rng.randint(0, 59), second=0,
                        microsecond=0)  # fmt: skip


def next_date(plan: PublishingPlan, after, rng: random.Random | None = None):
    """A date about one interval after `after` (the first post of a plan: within days), at a random time of the
    day (local)."""
    rng = rng or random.Random()
    step = interval(plan) * rng.uniform(*SPREAD) if after is not None else timedelta(days=rng.uniform(1, 3))
    return at_random_hour((after or timezone.now()) + step, rng)


def ensure_upcoming(plan: PublishingPlan, now=None) -> int:
    """Planned posts so that UPCOMING are dated ahead; returns how many were added."""
    now = now or timezone.now()
    ahead = Post.objects.filter(plan=plan, publish_at__gt=now).exclude(status__in=[S.SKIPPED, S.FAILED])
    last = (Post.objects.filter(plan=plan).exclude(status=S.SKIPPED).order_by("-publish_at")
            .values_list("publish_at", flat=True).first())  # fmt: skip
    added = 0
    for _ in range(UPCOMING - ahead.count()):
        when = next_date(plan, max(last, now) if last else None)
        Post.objects.create(plan=plan, site=plan.site, publish_at=when)
        last, added = when, added + 1
    return added


def writing_jobs():
    return Job.objects.filter(job_type=WRITE_JOB, status__in=Job.ACTIVE)


def start_writing(now=None) -> int:
    """Write the planned posts whose date is near, a few at a time."""
    now = now or timezone.now()
    room = MAX_WRITING - writing_jobs().count()
    due = (Post.objects.filter(status=S.PLANNED, plan__enabled=True)
           .filter(Q(plan__review=False, publish_at__lte=now + WRITE_AHEAD)
                   | Q(plan__review=True, publish_at__lte=now + REVIEW_AHEAD))
           .order_by("publish_at"))  # fmt: skip
    started = 0
    for post in due[: max(0, room)]:
        write(post)
        started += 1
    return started


def write(post: Post, user=None, notes: str = "") -> Job:
    job = create_job(WRITE_JOB, post, user=user, params={"notes": notes} if notes else {})
    enqueue_job(job, queue="generation")
    return job


def publish_due(now=None) -> dict[int, int]:
    """Put the posts whose date has come in their sites and redeploy them: {site id: deploy job id}."""
    now = now or timezone.now()
    due = (Post.objects.filter(status=S.SCHEDULED, publish_at__lte=now, plan__enabled=True)
           .select_related("plan", "site__domain"))  # fmt: skip
    by_site: dict[int, list[Post]] = {}
    for post in due:
        by_site.setdefault(post.site_id, []).append(post)
    started = {}
    for posts in by_site.values():
        site = posts[0].site
        if found := donors.problems(site):
            Post.objects.filter(pk__in=[p.pk for p in posts]).update(error="Waiting: " + "; ".join(found))
            continue
        try:
            ensure_hub(posts[0].plan)
        except ValueError as exc:
            Post.objects.filter(pk__in=[p.pk for p in posts]).update(error=f"Waiting: {exc}")
            continue
        with transaction.atomic():
            Post.objects.filter(pk__in=[p.pk for p in posts], status=S.SCHEDULED).update(
                status=S.PUBLISHED, published_at=now, error=""
            )
        job = create_job("redeploy_site", site)
        enqueue_job(job, queue="deploy")
        started[site.pk] = job.pk
        log.info("publishing: %s post(s) into %s, job %s", len(posts), site, job.pk)
    return started


def ensure_hub(plan: PublishingPlan) -> None:
    """The articles section's address, chosen once (free on the site) and kept: the posts' URLs start with it."""
    if plan.hub_path:
        return
    with live_build(plan.site) as root:
        hub = free_hub(root, plan.site.domain.name)
    PublishingPlan.objects.filter(pk=plan.pk, hub_path="").update(hub_path=hub)
    plan.refresh_from_db()


def verify_live(now=None) -> int:
    """Published posts looked for on the live site; the ones there are recorded."""
    now = now or timezone.now()
    waiting = (Post.objects.filter(status=S.PUBLISHED, live_at__isnull=True)
               .select_related("plan", "site__domain", "site__server__provider"))  # fmt: skip
    by_site: dict[int, list[Post]] = {}
    for post in waiting:
        by_site.setdefault(post.site_id, []).append(post)
    seen = 0
    for posts in by_site.values():
        site = posts[0].site
        if donors.busy_job(site) is not None:
            continue  # the deploy that carries them is still running
        with Pages(site) as pages:
            live = [p for p in posts if pages.get(p.path).exists]
        for post in live:
            Post.objects.filter(pk=post.pk).update(live_at=now, error="")
            resolve("publishing.failed", obj=site, dedup_key=failure_key(post))
        seen += len(live)
        for post in posts:
            if post not in live and post.published_at and now - post.published_at > LIVE_GRACE and not post.error:
                error = f"Not on the live site {LIVE_GRACE.total_seconds() / 3600:.0f} h after it was published"
                Post.objects.filter(pk=post.pk).update(error=error)
                fail(post, error)
        if live:
            emit("publishing.published", obj=site, title=f"{site}: {len(live)} new post(s) live",
                 message="\n".join(p.url() for p in live), target_url="/publishing")  # fmt: skip
    return seen


def failure_key(post: Post) -> str:
    return f"publishing.failed:post:{post.pk}"


def fail(post: Post, error: str) -> None:
    """A post that went wrong: an incident on its site (the project's people hear of it) until it is fixed."""
    emit("publishing.failed", obj=post.site, title=f"{post.site}: a post went wrong", message=error[:1000],
         dedup_key=failure_key(post), target_url="/publishing")  # fmt: skip


def tick(now=None) -> dict:
    now = now or timezone.now()
    added = sum(ensure_upcoming(plan, now) for plan in PublishingPlan.objects.filter(enabled=True))
    return {"planned": added, "writing": start_writing(now), "deploys": len(publish_due(now)),
            "live": verify_live(now)}  # fmt: skip
