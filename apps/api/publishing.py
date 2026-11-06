"""The Publishing page: each live site's plan of new articles and its posts (apps.publishing).

Every site is reached through the sites the user may see; plans and posts are changed by admins (a change costs
Claude calls or redeploys a live site).
"""

from datetime import timedelta
from decimal import Decimal

from django.core.exceptions import ValidationError
from django.db.models import Count, Q
from django.shortcuts import get_object_or_404
from django.utils import timezone
from rest_framework import serializers
from rest_framework.decorators import api_view, permission_classes, throttle_classes
from rest_framework.response import Response

from apps.costs import charges
from apps.projects.access import is_admin, sites_for
from apps.publishing import research, services
from apps.publishing.models import Post, PublishingPlan
from apps.publishing.schedule import at_risk, next_posts
from apps.seo.dataforseo import SeoProviderError
from apps.sites.models import Site

from .common import visible_site
from .permissions import Heavy, IsAdmin

PAGE_SIZE = 50
S = Post.Status
PLAN_FIELDS = ("enabled", "posts_per_month", "words", "review", "research", "seeds", "country", "model",
               "monthly_budget_usd", "hub_title", "latest_heading", "home_latest", "home_style", "home_heading",
               "home_hub_link", "nav")  # fmt: skip


def post_json(p: Post, *, full: bool = False) -> dict:
    out = {"id": p.pk, "status": p.status, "publish_at": p.publish_at, "keyword": p.keyword, "title": p.title,
           "path": p.path, "url": p.url(), "words": p.words, "cost_usd": str(p.cost_usd), "error": p.error,
           "published_at": p.published_at, "live_at": p.live_at, "approved_at": p.approved_at,
           "approved": p.approved}  # fmt: skip
    if full:
        out |= {"meta_description": p.meta_description, "summary": p.summary, "blocks": p.blocks, "links": p.links,
                "model": p.model}  # fmt: skip
    return out


def plan_json(plan: PublishingPlan | None) -> dict | None:
    if plan is None:
        return None
    return {f: getattr(plan, f) for f in PLAN_FIELDS} | {
        "monthly_budget_usd": str(plan.monthly_budget_usd),
        "hub_path": plan.hub_path,
        "stalled": plan.stalled,
        "risk": at_risk(plan),
        "spent_usd": str(_spent(plan, charges.month_start())),
        "ideas_left": plan.ideas.filter(rejected="")
        .exclude(pk__in=plan.posts.filter(idea__isnull=False).values("idea"))
        .count(),  # fmt: skip
    }


@api_view(["GET"])
def publishing_sites(request):
    """Live sites with their plan and its numbers, filtered and paged in the database: ?q= (domain), ?project=,
    ?state= (on, off, attention), ?page=."""
    month = charges.month_start()
    now = timezone.now()
    # an hreflang copy shows its main site's posts: they are published there
    sites = sites_for(request.user).filter(status=Site.Status.LIVE).exclude(kind=Site.Kind.HREFLANG).annotate(
        published=Count("posts", filter=Q(posts__status=S.PUBLISHED)),
        this_month=Count("posts", filter=Q(posts__status=S.PUBLISHED, posts__published_at__gte=month)),
        waiting=Count("posts", filter=Q(posts__status=S.REVIEW)),
        failing=Count("posts", filter=Q(posts__status=S.FAILED, posts__publish_at__gte=now - timedelta(days=30))),
    )  # fmt: skip
    attention = Q(waiting__gt=0) | Q(failing__gt=0) | Q(publishing_plan__enabled=True, publishing_plan__stalled__gt="")
    if (project := request.query_params.get("project", "")).isdigit():
        sites = sites.filter(domain__project_id=int(project))
    if q := request.query_params.get("q", "").strip().lower():
        sites = sites.filter(domain__name__icontains=q)
    counts = {
        "total": sites.count(),
        "on": sites.filter(publishing_plan__enabled=True).count(),
        "attention": sites.filter(attention).count(),
    }
    state = request.query_params.get("state", "")
    if state == "on":
        sites = sites.filter(publishing_plan__enabled=True)
    elif state == "off":
        sites = sites.exclude(publishing_plan__enabled=True)
    elif state == "attention":
        sites = sites.filter(attention)
    try:
        page = max(1, int(request.query_params.get("page", "1")))
    except ValueError:
        page = 1
    total = sites.count()
    rows = list(sites.select_related("domain", "publishing_plan").order_by("domain__name")
                [(page - 1) * PAGE_SIZE : page * PAGE_SIZE])  # fmt: skip
    by_pk = {s.pk: s for s in rows}
    upcoming = {}
    for p in (Post.objects.filter(site__in=rows, publish_at__gt=now)
              .exclude(status__in=[S.SKIPPED, S.FAILED, S.PUBLISHED]).order_by("publish_at")):  # fmt: skip
        p.site = by_pk[p.site_id]  # its url() without the site and its domain fetched again
        upcoming.setdefault(p.site_id, p)
    nexts = next_posts([s.publishing_plan for s in rows if getattr(s, "publishing_plan", None)])
    return Response({
        "counts": counts,
        "count": total,
        "can_edit": is_admin(request.user),
        "results": [
            {
                "site": s.pk, "domain": s.domain.name, "kind": s.kind,
                "plan": _summary(getattr(s, "publishing_plan", None)),
                "published": s.published, "this_month": s.this_month, "waiting": s.waiting, "failing": s.failing,
                "spent_usd": str(_spent(getattr(s, "publishing_plan", None), month)),
                "risk": at_risk(s.publishing_plan, now, nexts) if getattr(s, "publishing_plan", None) else "",
                "next": post_json(upcoming[s.pk]) if s.pk in upcoming else None,
            }
            for s in rows
        ],
    })  # fmt: skip


def _spent(plan: PublishingPlan | None, month) -> Decimal:
    return plan.spent_usd if plan is not None and plan.spent_month == timezone.localdate(month) else Decimal(0)


def _summary(plan: PublishingPlan | None) -> dict | None:
    if plan is None:
        return None
    return {"enabled": plan.enabled, "posts_per_month": plan.posts_per_month, "review": plan.review,
            "research": plan.research}  # fmt: skip


@api_view(["GET"])
def publishing_site(request, pk):
    """A site's plan and its posts (newest first; the skipped ones of the last three months)."""
    site = visible_site(request, pk)
    plan = PublishingPlan.objects.filter(site=site).first()
    since = timezone.now() - timedelta(days=90)
    posts = Post.objects.filter(site=site).exclude(status=S.SKIPPED, updated_at__lt=since).order_by("-publish_at")
    return Response({"site": site.pk, "domain": site.domain.name, "base_url": site.base_url, "plan": plan_json(plan),
                     "posts": [post_json(p, full=True) for p in posts[:200]]})  # fmt: skip


class PlanSerializer(serializers.ModelSerializer):
    posts_per_month = serializers.IntegerField(min_value=1, max_value=30)
    words = serializers.IntegerField(min_value=300, max_value=3000)
    seeds = serializers.ListField(child=serializers.CharField(max_length=200, allow_blank=True), max_length=30)
    country = serializers.RegexField(r"^([A-Za-z]{2})?$", allow_blank=True)
    monthly_budget_usd = serializers.DecimalField(max_digits=8, decimal_places=2, min_value=0, max_value=1000)
    home_latest = serializers.IntegerField(min_value=0, max_value=10)

    class Meta:
        model = PublishingPlan
        fields = PLAN_FIELDS

    def validate_seeds(self, value):
        return [s.strip() for s in value if s.strip()]

    def validate_country(self, value):
        return value.upper()

    def validate(self, attrs):
        """A plan that reads Google needs a country Google has (the locale's when the plan names none)."""
        plan = self.instance
        enabled, mode = attrs.get("enabled", plan.enabled), attrs.get("research", plan.research)
        if enabled and mode != PublishingPlan.Research.NONE:
            try:
                research.location(plan, attrs.get("country", plan.country))
            except research.NotConfigured as exc:
                raise serializers.ValidationError({"country": str(exc)}) from exc
            except SeoProviderError:
                pass  # DataForSEO cannot be asked now: the run falls back to Claude's topics
        return attrs


def _invalid(errors) -> Response:
    detail = "; ".join(f"{k}: {' '.join(map(str, v))}" for k, v in errors.items()) if isinstance(errors, dict) else (
        "; ".join(map(str, errors)))  # fmt: skip
    return Response({"detail": detail, "errors": errors}, status=400)


@api_view(["PUT"])
@permission_classes([IsAdmin])
def publishing_plan(request, pk):
    site = visible_site(request, pk)
    if site.kind == Site.Kind.HREFLANG:
        return _invalid(["An hreflang copy shows its main site's posts: plan them on the main site"])
    plan = services.plan_for(site)
    form = PlanSerializer(plan, data=request.data or {}, partial=True)
    if not form.is_valid():
        return _invalid(form.errors)
    services.save_plan(plan, form.validated_data, request.user)
    return Response(plan_json(plan))


def _post(pk) -> Post:
    return get_object_or_404(Post.objects.select_related("site__domain", "plan"), pk=pk)


class PostEditSerializer(serializers.Serializer):
    title = serializers.CharField(max_length=200, required=False)
    meta_description = serializers.CharField(max_length=300, required=False)
    summary = serializers.CharField(required=False)
    blocks = serializers.ListField(child=serializers.DictField(), required=False)
    links = serializers.ListField(child=serializers.DictField(), required=False)
    publish_at = serializers.DateTimeField(required=False)


@api_view(["PATCH"])
@permission_classes([IsAdmin])
def publishing_post(request, pk):
    post = _post(pk)
    form = PostEditSerializer(data=request.data or {})
    if not form.is_valid():
        return _invalid(form.errors)
    try:
        post = services.edit(post, form.validated_data, request.user)
    except ValidationError as exc:
        return _invalid(exc.messages)
    return Response(post_json(post, full=True))


def _action(*, heavy: bool = False):
    """An admin's POST on a post: its answer is the post as it is now (and what the action started)."""

    def deco(fn):
        def view(request, pk):
            post = _post(pk)
            try:
                out = fn(request, post)
            except (ValidationError, SeoProviderError) as exc:
                return _invalid(getattr(exc, "messages", [str(exc)]))
            post.refresh_from_db()
            return Response({"post": post_json(post, full=True), **(out or {})})

        view.__name__, view.__doc__ = fn.__name__, fn.__doc__
        view = permission_classes([IsAdmin])(view)
        if heavy:
            view = throttle_classes([Heavy])(view)
        return api_view(["POST"])(view)

    return deco


@_action()
def publishing_approve(request, post):
    """The post goes out on its date."""
    services.approve(post, request.user)


@_action()
def publishing_publish_now(request, post):
    """The post goes out at the next round instead of on its date."""
    services.publish_now(post, request.user)


@_action()
def publishing_skip(request, post):
    """Out of the plan (and out of the site if it is in it)."""
    job = services.skip(post, request.user)
    return {"job": job.pk if job else None}


@_action(heavy=True)
def publishing_write(request, post):
    """Write the post now (again), with the admin's notes."""
    job = services.regenerate(post, request.user, (request.data or {}).get("notes", "")[:2000])
    return {"job": job.pk}
