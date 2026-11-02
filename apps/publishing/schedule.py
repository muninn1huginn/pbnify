"""When posts are written and published, run every half hour by beat (tasks.tick):

1. every enabled plan keeps UPCOMING posts dated ahead. The dates vary around the plan's mean interval and fall
   at a random time of day, so no two sites publish to the same rhythm;
2. a planned post is written WRITE_AHEAD before its date (a few days more when it waits for review), a few at a
   time (the "publishing_write" job, queue "generation");
3. a written (and approved, as it is now) post whose date has come is put in the site ("publishing") and the
   site redeployed, as any other change of a live site is: only when nothing else is changing it;
4. after its deploy a post is checked on the live site (its page, title, canonical URL and links) on every
   round until it is right ("published") or VERIFY_WINDOW has passed; a failed deploy puts it back.

The tick runs every 5 minutes; everything it does but start jobs is a few queries.
"""

import logging
import random
from datetime import timedelta

from django.conf import settings
from django.db import transaction
from django.db.models import Count, Q
from django.utils import timezone

from apps.builder.dom import parse
from apps.core.jobs import create_job
from apps.core.models import Job
from apps.core.tasks import enqueue_job
from apps.domains.models import domain_dir
from apps.linkplacement import donors
from apps.linkplacement.verify import SiteFetcher
from apps.notifications.events import emit, resolve

from .models import Post, PublishingPlan
from .overlay import registry
from .site import free_hub, live_build, url_style

log = logging.getLogger(__name__)
S = Post.Status
UPCOMING = 2
WRITE_AHEAD = timedelta(days=2)
REVIEW_AHEAD = timedelta(days=5)
MAX_WRITING = 3  # posts written at once, across sites
VERIFY_WINDOW = timedelta(minutes=30)  # after its deploy: a post still not right on the live site has failed
MAX_DEPLOYS = 3  # failed deploys of a post before it fails
RISK_AHEAD = timedelta(days=1)  # the next post not ready this close to its date: the plan is at risk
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
    due = (Post.objects.filter(status=S.PLANNED, plan__enabled=True, plan__stalled="")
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


def due_for_publishing(now):
    """Posts whose date has come and that may go out: written, and approved as they are when the plan wants it."""
    due = (Post.objects.filter(status=S.SCHEDULED, publish_at__lte=now, plan__enabled=True)
           .select_related("plan", "site__domain"))  # fmt: skip
    return [p for p in due if not p.plan.review or p.approved]


def publish_due(now=None) -> dict[int, int]:
    """Put the posts whose date has come in their sites and redeploy them: {site id: deploy job id}. They are
    "publishing" until confirm() has seen them on the live site."""
    now = now or timezone.now()
    by_site: dict[int, list[Post]] = {}
    for post in due_for_publishing(now):
        by_site.setdefault(post.site_id, []).append(post)
    started = {}
    for posts in by_site.values():
        site, ids = posts[0].site, [p.pk for p in posts]
        if found := donors.problems(site):
            Post.objects.filter(pk__in=ids).update(error="Waiting: " + "; ".join(found))
            continue
        try:
            ensure_hub(posts[0].plan)
        except ValueError as exc:
            Post.objects.filter(pk__in=ids).update(error=f"Waiting: {exc}")
            continue
        with transaction.atomic():
            job = create_job("redeploy_site", site)
            Post.objects.filter(pk__in=ids, status=S.SCHEDULED).update(status=S.PUBLISHING, published_at=now,
                                                                       deploy_job=job, error="")  # fmt: skip
        enqueue_job(job, queue="deploy")  # after the posts are in the site: its build reads them
        started[site.pk] = job.pk
        log.info("publishing: %s post(s) into %s, job %s", len(posts), site, job.pk)
    return started


def ensure_hub(plan: PublishingPlan) -> None:
    """The articles section's address and the posts' way of addresses (the site's own), chosen once and kept."""
    if plan.hub_path:
        return
    with live_build(plan.site) as root:
        style = url_style(root)
        hub = free_hub(root, plan.site.domain.name, style)
    PublishingPlan.objects.filter(pk=plan.pk, hub_path="").update(hub_path=hub, urls=style)
    plan.refresh_from_db()


def live_problems(site, post: Post, fetched) -> list[str]:
    """Why the live page is not the post as published (empty: it is): its title, its canonical URL, its links."""
    if fetched.status != 200:
        return [f"{post.path} answers {fetched.status or fetched.error or 'nothing'}"]
    root = parse(fetched.text)
    title = root.find("title")
    problems = []
    if title is None or title.text().strip() != post.title:
        problems.append("its title is not the post's")
    canonical = next((n.attrs.get("href") for n in root.find_all("link") if n.attrs.get("rel") == "canonical"), None)
    if canonical not in (None, post.url()):
        problems.append(f"its canonical URL is {canonical}")
    hrefs = {a.attrs.get("href") for a in root.find_all("a")}
    missing = [link["path"] for link in post.links if link["path"] not in hrefs]
    if missing:
        problems.append("its links to " + ", ".join(missing) + " are missing")
    return problems


def _left_out(site) -> dict:
    """Why the live build left posts out (overlay's registry), when the platform still has the build."""
    if not site.current_release:
        return {}
    root = domain_dir(settings.BUILD_ROOT, site.domain.name) / site.current_release
    return registry(root).get("failed", {}) if root.is_dir() else {}


def confirm(now=None) -> int:
    """The posts being published, after their deploy: a failed deploy puts them back (tried again at the next
    round, MAX_DEPLOYS times); a deployed one is checked on the live site at once and on each round until
    VERIFY_WINDOW has passed; one the build left out fails with the build's reason. Returns how many went live."""
    now = now or timezone.now()
    waiting = (Post.objects.filter(status=S.PUBLISHING)
               .select_related("plan", "deploy_job", "site__domain", "site__server__provider"))  # fmt: skip
    by_site: dict[int, list[Post]] = {}
    for post in waiting:
        by_site.setdefault(post.site_id, []).append(post)
    seen = 0
    for posts in by_site.values():
        site = posts[0].site
        job = posts[0].deploy_job
        if job is not None and job.status in Job.ACTIVE:
            continue
        if job is not None and job.status != Job.Status.SUCCEEDED:
            for post in posts:
                attempts = post.deploy_attempts + 1
                error = f"Deploy job #{job.pk} {job.status}: {job.error[:300]}"
                status = S.FAILED if attempts >= MAX_DEPLOYS else S.SCHEDULED
                Post.objects.filter(pk=post.pk).update(status=status, deploy_attempts=attempts, deploy_job=None,
                                                       error=error)  # fmt: skip
                fail(post, error + ("" if status == S.FAILED else ": tried again at the next round"))
            continue
        left_out = _left_out(site)
        since = (job.finished_at if job and job.finished_at else posts[0].published_at) or now
        live = []
        fetcher = SiteFetcher(site)
        try:
            for post in posts:
                if str(post.pk) in left_out:
                    _gone(post, f"The build left it out: {left_out[str(post.pk)]}")
                    continue
                problems = live_problems(site, post, fetcher.get(post.path))
                if not problems:
                    live.append(post)
                elif now - since > VERIFY_WINDOW:
                    _gone(post, "Not right on the live site: " + "; ".join(problems))
                else:
                    Post.objects.filter(pk=post.pk).update(error="Checking: " + "; ".join(problems))
        finally:
            fetcher.close()
        for post in live:
            Post.objects.filter(pk=post.pk).update(status=S.PUBLISHED, live_at=now, error="", deploy_attempts=0)
            resolve("publishing.failed", obj=site, dedup_key=failure_key(post))
        seen += len(live)
        if live:
            emit("publishing.published", obj=site, title=f"{site}: {len(live)} new post(s) live",
                 message="\n".join(p.url() for p in live), target_url="/publishing")  # fmt: skip
    return seen


def _gone(post: Post, error: str) -> None:
    """A post deployed but not right on the site: failed, so the next build leaves it out."""
    Post.objects.filter(pk=post.pk).update(status=S.FAILED, error=error[:2000], deploy_job=None)
    fail(post, error)


def stall_key(plan: PublishingPlan) -> str:
    return f"publishing.stalled:plan:{plan.pk}"


def stall(plan: PublishingPlan) -> None:
    emit("publishing.failed", obj=plan.site, title=f"{plan.site}: publishing stopped", message=plan.stalled,
         dedup_key=stall_key(plan), target_url="/publishing")  # fmt: skip


PENDING = [S.PLANNED, S.WRITING, S.REVIEW, S.SCHEDULED]


def next_posts(plans) -> dict[int, Post]:
    """Each plan's next post still to go out (what at_risk looks at), for a page of plans in one query."""
    nxt = {}
    for post in Post.objects.filter(plan__in=plans, status__in=PENDING).order_by("publish_at"):
        nxt.setdefault(post.plan_id, post)
    return nxt


def at_risk(plan: PublishingPlan, now=None, nexts: dict[int, Post] | None = None) -> str:
    """Why the plan may miss its next date (empty: on track): stopped, or the next post not ready in time.
    `nexts`: next_posts() of the plans on a page, so each one is not looked up on its own."""
    if not plan.enabled:
        return ""
    if plan.stalled:
        return f"Stopped: {plan.stalled}"
    now = now or timezone.now()
    if nexts is None:
        nxt = Post.objects.filter(plan=plan, status__in=PENDING).order_by("publish_at").first()
    else:
        nxt = nexts.get(plan.pk)
    if nxt is None:
        return "No post planned"
    ready = nxt.status == S.SCHEDULED and (not plan.review or nxt.approved)
    if not ready and nxt.publish_at - now < RISK_AHEAD:
        what = "not approved" if nxt.status in (S.REVIEW, S.SCHEDULED) else nxt.get_status_display().lower()
        return f"The post due {timezone.localtime(nxt.publish_at):%d.%m %H:%M} is {what}"
    return ""


def failure_key(post: Post) -> str:
    return f"publishing.failed:post:{post.pk}"


def fail(post: Post, error: str) -> None:
    """A post that went wrong: an incident on its site (the project's people hear of it) until it is fixed."""
    name = f"«{post.title[:80]}»" if post.title else f"#{post.pk}"
    emit("publishing.failed", obj=post.site, title=f"{post.site}: post {name} failed (retry or skip it)",
         message=error[:1000],
         dedup_key=failure_key(post), target_url="/publishing")  # fmt: skip


def tick(now=None) -> dict:
    now = now or timezone.now()
    # only the plans short of UPCOMING dated posts, counted in one query (two a plan: 26 s for 10 000 plans)
    ahead = Q(posts__publish_at__gt=now) & ~Q(posts__status__in=[S.SKIPPED, S.FAILED])
    short = (PublishingPlan.objects.filter(enabled=True).annotate(ahead=Count("posts", filter=ahead))
             .filter(ahead__lt=UPCOMING).select_related("site"))  # fmt: skip
    added = sum(ensure_upcoming(plan, now) for plan in short)
    return {"planned": added, "writing": start_writing(now), "deploys": len(publish_due(now)),
            "live": confirm(now)}  # fmt: skip
