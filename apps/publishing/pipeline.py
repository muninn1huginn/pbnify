"""The "publishing_write" job of a post: its topic, then its article, checked and tried on the site's own page
before it is scheduled (or held for review). Nothing here changes the site: publishing is schedule.publish_due's.

A step that fails for good marks the post failed (its plan plans another in its place); Claude being busy or a
rate limit waits and tries again.
"""

from decimal import Decimal

from django.db.models import F, Sum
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
from .schedule import WRITE_JOB, ensure_hub, fail
from .site import link_targets, live_build, pages, taken_slugs

S = Post.Status
MIN_IDEAS = 2  # a research runs when fewer are left


def _post(ctx: StepContext) -> Post:
    return Post.objects.select_related("plan", "site__domain").get(pk=ctx.job.object_id)


def month_spent(plan: PublishingPlan) -> Decimal:
    """What the plan's posts written (or changed) this month cost: research, briefs and articles."""
    since = charges.month_start()
    return Post.objects.filter(plan=plan, updated_at__gte=since).aggregate(s=Sum("cost_usd"))["s"] or Decimal(0)


def add_cost(post: Post, amount: Decimal) -> None:
    if amount:
        Post.objects.filter(pk=post.pk).update(cost_usd=F("cost_usd") + amount)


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
        except Exception as exc:
            if isinstance(exc, writing.ArticleRejected):
                add_cost(post, exc.cost)
            _failed(post, f"{fn.__name__}: {exc}")
            raise

    wrapped.__name__ = fn.__name__
    return wrapped


def _failed(post: Post, error: str) -> None:
    Post.objects.filter(pk=post.pk).update(status=S.FAILED, error=error[:2000])
    fail(post, error)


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
    Post.objects.filter(pk=post.pk).update(idea=idea, keyword=idea.phrase)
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
        template = overlay.template_file(root)
        if template is None:
            raise ValueError("The site has no inner page with a main text to make an article from")
        template_text = (root / template).read_text(encoding="utf-8", errors="replace")
        taken = taken_slugs(root, plan.hub_path)
    others_on_site = Post.objects.filter(site=post.site).exclude(pk=post.pk).exclude(path="")  # its own: rewritten
    taken |= {p.path.rstrip("/").rsplit("/", 1)[-1] for p in others_on_site}
    others = Post.objects.filter(plan=plan).exclude(pk=post.pk).exclude(title="")
    brief, cost = _brief(plan, post)
    add_cost(post, cost)
    brief |= {
        "keyword": post.keyword,
        "pages": link_targets(found, exclude={plan.hub_path}),
        "existing": [p["title"] for p in found if p["title"]] + list(others.values_list("title", flat=True)),
    }
    brief["pages"] = dict(list(brief["pages"].items())[:60])
    answer = writing.ask_article(plan, brief, key=f"pub{post.pk}:j{ctx.job.pk}", notes=ctx.job.params.get("notes", ""))
    add_cost(post, answer["cost"])
    data = answer["data"]
    path = f"{plan.hub_path}{clean_slug(answer['slug'], data['title'], taken)}/"
    draft = Post(pk=post.pk, plan=plan, site=post.site, path=path, title=data["title"],
                 meta_description=data["meta_description"], blocks=data["blocks"], links=data["links"],
                 publish_at=post.publish_at)  # fmt: skip
    render.post_page(
        template_text,
        draft,
        base_url=post.site.base_url,
        locale=research.context(plan)["locale"],
        related=[],
        related_heading=plan.latest_heading,
    )  # raises ValueError if the page cannot be made
    status = S.REVIEW if plan.review else S.SCHEDULED
    Post.objects.filter(pk=post.pk).update(
        status=status, path=path, title=data["title"], meta_description=data["meta_description"],
        summary=data["summary"], blocks=data["blocks"], links=data["links"], words=word_count(data["blocks"]),
        model=answer["model"], prompt_version=answer["prompt_version"], error="", approved_by=None, approved_at=None,
    )  # fmt: skip
    if status == S.REVIEW:
        emit("publishing.review_needed", obj=post.site, title=f"{post.site}: a post waits for review",
             message=data["title"], dedup_key=f"publishing.review:post:{post.pk}",
             target_url="/publishing")  # fmt: skip
    ctx.log(f"{path}: {data['title']} ({word_count(data['blocks'])} words, {len(data['links'])} links), {status}")
    return {"path": path, "status": status, "at": timezone.now().isoformat()}


@register_pipeline(WRITE_JOB)
def write_steps():
    return [("pick_topic", pick_topic), ("write_article", write_article)]
