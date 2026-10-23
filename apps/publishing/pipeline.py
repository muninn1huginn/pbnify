"""The "publishing_write" job of a post: its topic, then its article, checked and tried on the site's own page
before it is scheduled (or held for review). Nothing here changes the site: publishing is schedule.publish_due's.

A step that fails for good marks the post failed (its plan plans another in its place); Claude being busy or a
rate limit waits and tries again.
"""

from decimal import Decimal

from django.core.exceptions import ValidationError
from django.db import transaction
from django.db.models import F
from django.utils import timezone

from apps.aigen.providers import ProviderError, backoff
from apps.core.jobs import StepContext, StepRetry, register_pipeline
from apps.core.ratelimit import RateLimited
from apps.costs import charges
from apps.notifications.events import emit
from apps.seo import services as seo
from apps.seo.dataforseo import SeoProviderError

from . import overlay, render, research, writing
from .answers import clean_slug, word_count
from .models import Post, PublishingPlan
from .schedule import WRITE_JOB, ensure_hub, fail, stall
from .site import link_targets, live_build, pages, taken_slugs

S = Post.Status
MIN_IDEAS = 2  # a research runs when fewer are left
MAX_FAILURES = 3  # posts failed to be written in a row: the plan stops writing until an admin looks


def slug_of(path: str) -> str:
    """The post's (or the section's) name in its address: /tips/oil/ and /oil.html are "oil"."""
    return path.rstrip("/").rsplit("/", 1)[-1].removesuffix(".html")


def _post(ctx: StepContext) -> Post:
    return Post.objects.select_related("plan", "site__domain").get(pk=ctx.job.object_id)


def this_month():
    return timezone.localdate(charges.month_start())


def month_spent(plan: PublishingPlan) -> Decimal:
    """What the plan's posts cost this month (research, briefs, articles): counted as it is spent."""
    plan.refresh_from_db(fields=["spent_month", "spent_usd"])
    return plan.spent_usd if plan.spent_month == this_month() else Decimal(0)


def add_cost(post: Post, amount: Decimal) -> None:
    """A sum spent on the post: on the post (all it ever cost) and on its plan's month (its budget)."""
    if not amount:
        return
    Post.objects.filter(pk=post.pk).update(cost_usd=F("cost_usd") + amount)
    month = this_month()
    with transaction.atomic():
        plan = PublishingPlan.objects.select_for_update().get(pk=post.plan_id)
        plan.spent_usd = (plan.spent_usd if plan.spent_month == month else Decimal(0)) + amount
        plan.spent_month = month
        plan.save(update_fields=["spent_usd", "spent_month", "updated_at"])


def step(fn):
    """A step of the job: transient failures wait and retry, the rest fail the post."""

    def wrapped(ctx: StepContext):
        post = _post(ctx)
        try:
            return fn(ctx, post) or {}
        except RateLimited as exc:
            raise StepRetry(str(exc), countdown=exc.retry_after) from exc
        except ProviderError as exc:
            if exc.transient:
                raise StepRetry(f"Claude: {exc}", countdown=exc.retry_after or backoff(ctx.step.attempts)) from exc
            _failed(post, f"{fn.__name__}: {exc}")
            raise
        except writing.BudgetExceeded as exc:
            Post.objects.filter(pk=post.pk).update(status=S.PLANNED, error=str(exc))
            raise
        except research.NotConfigured as exc:  # the plan, not the post: it waits, the plan stops until changed
            Post.objects.filter(pk=post.pk).update(status=S.PLANNED, error=f"Waiting: {exc}")
            _stop(post.plan_id, str(exc))
            raise
        except Exception as exc:
            if isinstance(exc, writing.ArticleRejected):
                add_cost(post, exc.cost)
            _failed(post, f"{fn.__name__}: {message(exc)}")
            raise

    wrapped.__name__ = fn.__name__
    return wrapped


def message(exc: Exception) -> str:
    return "; ".join(exc.messages) if isinstance(exc, ValidationError) else str(exc)


def _stop(plan_id: int, reason: str) -> None:
    with transaction.atomic():
        plan = PublishingPlan.objects.select_for_update().get(pk=plan_id)
        if not plan.stalled:
            plan.stalled = reason[:500]
            plan.save(update_fields=["stalled", "updated_at"])
            stall(plan)


def _failed(post: Post, error: str) -> None:
    """The post failed; MAX_FAILURES in a row stop the plan's writing (each attempt costs) until an admin looks."""
    Post.objects.filter(pk=post.pk).update(status=S.FAILED, error=error[:2000])
    fail(post, error)
    with transaction.atomic():
        plan = PublishingPlan.objects.select_for_update().get(pk=post.plan_id)
        plan.failures += 1
        if plan.failures >= MAX_FAILURES and not plan.stalled:
            plan.stalled = f"{plan.failures} posts in a row could not be written; the last: {error}"[:500]
            stall(plan)
        plan.save(update_fields=["failures", "stalled", "updated_at"])


@step
def pick_topic(ctx, post):
    """The post's keyword: an idea the plan has, after a research when few are left."""
    plan = post.plan
    if plan.monthly_budget_usd and month_spent(plan) >= plan.monthly_budget_usd:
        raise writing.BudgetExceeded(f"The plan's monthly budget (${plan.monthly_budget_usd}) is used up")
    Post.objects.filter(pk=post.pk).update(status=S.WRITING, error="")
    if post.idea_id:
        return {"idea": post.idea_id, "keyword": post.keyword}
    with live_build(post.site) as root:
        titles = [p["title"] for p in pages(root) if p["title"]]
    titles += list(Post.objects.filter(plan=plan).exclude(title="").values_list("title", flat=True))
    spent = Decimal(0)
    if plan.ideas.filter(rejected="").count() - Post.objects.filter(plan=plan, idea__isnull=False).count() < MIN_IDEAS:
        try:
            spent = research.research(plan, titles, key=f"pub{post.pk}:j{ctx.job.pk}")
        except SeoProviderError as exc:  # DataForSEO refused (budget, account): Claude's ideas still do
            ctx.log(f"research without Google's suggestions: {exc}")
            plan.research = PublishingPlan.Research.NONE
            spent = research.research(plan, titles, key=f"pub{post.pk}:j{ctx.job.pk}:claude")
        add_cost(post, spent)
    idea = research.next_idea(plan)
    if idea is None:
        raise ValueError("No topic left to write about: add seeds to the plan")
    Post.objects.filter(pk=post.pk).update(idea=idea, keyword=idea.phrase, cluster=idea.cluster)
    ctx.log(
        f"topic: {idea.phrase} ({idea.get_source_display().lower()}{f', {idea.volume}/month' if idea.volume else ''})"
    )
    return {"idea": idea.pk, "keyword": idea.phrase, "research_cost": str(spent)}


def _brief(plan: PublishingPlan, post: Post) -> tuple[dict, Decimal]:
    """What Google ranks for the keyword (titles, questions), when the plan reads Google; else nothing."""
    questions = list(post.idea.questions) if post.idea else []
    if plan.research == PublishingPlan.Research.NONE:
        return {"serp_titles": [], "questions": questions}, Decimal(0)
    try:
        location_code, language = research.location(plan)
        row, cost = seo.serp_of(post.keyword, location_code, language, site=plan.site)
    except (SeoProviderError, ValueError):
        return {"serp_titles": [], "questions": questions}, Decimal(0)
    return {"serp_titles": [r["title"] for r in row.organic if r.get("title")],
            "questions": list(dict.fromkeys(row.questions + questions))}, cost  # fmt: skip


@step
def write_article(ctx, post):
    plan = post.plan
    ensure_hub(plan)
    with live_build(post.site) as root:
        found = pages(root)
        templates = overlay.template_pages(root)
        if not templates:
            raise research.NotConfigured("The site has no inner page with a main text to make an article from")
        taken = taken_slugs(root, plan) | {slug_of(plan.hub_path)}
    probe = Post(pk=0, plan=plan, site=post.site, path=plan.post_path("probe"), title="Probe",
                 publish_at=post.publish_at, blocks=[{"type": "paragraph", "level": 0, "text": "A probe.",
                                                      "items": []}])  # fmt: skip
    try:  # before Claude is paid: a site no article can be made on is the plan's problem, every post would fail
        render.post_page_any(templates, probe, base_url=post.site.base_url, locale="en", related=[],
                             related_heading="")  # fmt: skip
    except ValueError as exc:
        raise research.NotConfigured(f"No page of the site can carry an article ({exc}): publishing cannot run "
                                     "on this site as it is") from exc  # fmt: skip
    others_on_site = Post.objects.filter(site=post.site).exclude(pk=post.pk).exclude(path="")  # its own: rewritten
    taken |= {slug_of(p.path) for p in others_on_site}
    others = Post.objects.filter(plan=plan).exclude(pk=post.pk).exclude(title="")
    brief, cost = _brief(plan, post)
    add_cost(post, cost)
    # the posts of its cluster first: a series links within itself
    series = list(others.filter(cluster=post.cluster, status__in=Post.IN_SITE).values_list("path", flat=True))
    targets = link_targets(found, exclude={plan.hub_path})
    ordered = {p: targets[p] for p in series if p in targets} | targets
    brief |= {
        "keyword": post.keyword,
        "pages": dict(list(ordered.items())[:60]),
        "existing": [p["title"] for p in found if p["title"]] + list(others.values_list("title", flat=True)),
    }
    answer = writing.ask_article(plan, brief, key=f"pub{post.pk}:j{ctx.job.pk}", notes=ctx.job.params.get("notes", ""))
    add_cost(post, answer["cost"])
    data = answer["data"]
    path = plan.post_path(clean_slug(answer["slug"], data["title"], taken))
    draft = Post(pk=post.pk, plan=plan, site=post.site, path=path, title=data["title"],
                 meta_description=data["meta_description"], blocks=data["blocks"], links=data["links"],
                 publish_at=post.publish_at)  # fmt: skip
    render.post_page_any(
        templates,
        draft,
        base_url=post.site.base_url,
        locale=research.context(plan)["locale"],
        related=[],
        related_heading=plan.latest_heading,
    )  # ValueError: no page of the site can make it
    status = S.REVIEW if plan.review else S.SCHEDULED
    Post.objects.filter(pk=post.pk).update(
        status=status, path=path, title=data["title"], meta_description=data["meta_description"],
        summary=data["summary"], blocks=data["blocks"], links=data["links"], words=word_count(data["blocks"]),
        model=answer["model"], prompt_version=answer["prompt_version"], error="", approved_by=None, approved_at=None,
        approved_hash="",
    )  # fmt: skip
    PublishingPlan.objects.filter(pk=plan.pk).update(failures=0)
    if status == S.REVIEW:
        emit("publishing.review_needed", obj=post.site, title=f"{post.site}: a post waits for review",
             message=data["title"], dedup_key=f"publishing.review:post:{post.pk}",
             target_url="/publishing")  # fmt: skip
    ctx.log(f"{path}: {data['title']} ({word_count(data['blocks'])} words, {len(data['links'])} links), {status}")
    return {"path": path, "status": status, "at": timezone.now().isoformat()}


@register_pipeline(WRITE_JOB)
def write_steps():
    return [("pick_topic", pick_topic), ("write_article", write_article)]
