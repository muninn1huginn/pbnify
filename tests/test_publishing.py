"""Publishing: plans, topics, articles written by (fake) Claude and checked, posts made from the site's own page,
linked from the home page, a hub and a menu, listed in the sitemap, published on their date by a redeploy and
found on the live site; the admin's actions and the API."""

import re
from datetime import timedelta
from decimal import Decimal
from pathlib import Path
from types import SimpleNamespace

import pytest
from django.contrib.auth.models import User
from django.utils import timezone
from rest_framework.test import APIClient

from apps.aigen.providers import FakeProvider
from apps.core.jobs import create_job, run_job
from apps.core.models import Job
from apps.deploy.deployers import get_deployer
from apps.notifications.models import NotificationEvent
from apps.publishing import answers, research, schedule, services
from apps.publishing.models import Post, PublishingPlan, TopicIdea
from apps.sites.models import Site

pytestmark = pytest.mark.django_db
S = Post.Status


@pytest.fixture(autouse=True)
def fake_claude(settings):
    settings.AIGEN_PROVIDER = "fake"
    FakeProvider.reset()
    yield
    FakeProvider.reset()


@pytest.fixture
def live(make_site):
    site = make_site()
    run_job(create_job("launch_site", site).pk)
    site.refresh_from_db()
    assert site.status == Site.Status.LIVE
    return site


@pytest.fixture
def plan(live):
    return PublishingPlan.objects.create(site=live, enabled=True, research=PublishingPlan.Research.NONE, words=400,
                                         seeds=["skin care"])  # fmt: skip


@pytest.fixture
def admin():
    return User.objects.create_superuser("boss", password="x")


def served(site) -> Path:
    return Path(get_deployer(site.server).site_root(site.domain.name)) / "current"


def written(plan, **fields) -> Post:
    """A post as the write job leaves it."""
    data = answers.fake_article({"keyword": "skin care routine", "words": plan.words,
                                 "pages": {"/ingredients/": "Ingredients", "/routine/": "Routine"}})  # fmt: skip
    clean = answers.clean(data)
    defaults = {"status": S.SCHEDULED, "publish_at": timezone.now(), "keyword": "skin care routine",
                "path": "/blog/skin-care-routine/", **clean}  # fmt: skip
    return Post.objects.create(plan=plan, site=plan.site, **(defaults | fields))


def test_a_published_post_is_made_from_the_sites_own_page_and_linked_everywhere(plan):
    site = plan.site
    PublishingPlan.objects.filter(pk=plan.pk).update(hub_path="/blog/", hub_title="Статті", latest_heading="Нове")
    post = written(plan, status=S.PUBLISHED, published_at=timezone.now())
    run_job(create_job("redeploy_site", site).pk)
    root = served(site)

    page = (root / "blog/skin-care-routine/index.html").read_text()
    template = (root / "ingredients/index.html").read_text()
    stylesheets = re.findall(r"<link[^>]*stylesheet[^>]*>", template)
    assert stylesheets and all(s in page for s in stylesheets), "the site's own head: same stylesheets"
    assert f"<title>{post.title}</title>" in page and post.title in page.split("<h1")[1]
    assert '<a href="/ingredients/">related guide 1</a>' in page, "the link where its anchor is in the text"
    assert '"@type": "Article"' in page and "<time datetime=" in page
    assert '<link rel="canonical" href="https://glow.test/blog/skin-care-routine/"' in page
    assert "" not in page and "" not in page

    hub = (root / "blog/index.html").read_text()
    assert '<a href="/blog/skin-care-routine/">' in hub and "<title>Статті</title>" in hub
    home = (root / "index.html").read_text()
    assert "Нове" in home and '<a href="/blog/skin-care-routine/">' in home and '<a href="/blog/">Статті</a>' in home
    assert '<a href="/blog/">Статті</a>' in (root / "routine/index.html").read_text(), "the hub in the menu"
    sitemap = next(root.glob("sitemap*.xml")).read_text()
    assert "https://glow.test/blog/skin-care-routine/" in sitemap and "https://glow.test/blog/" in sitemap

    # every deploy rebuilds the same: a post taken out is gone from the site, its hub and its sitemap
    services.skip(post, None)
    run_job(Job.objects.filter(job_type="redeploy_site").latest("created_at").pk)
    root = served(site)
    assert not (root / "blog/skin-care-routine/index.html").exists() and not (root / "blog").exists()
    assert "skin-care-routine" not in (root / "index.html").read_text()


def test_each_site_links_its_posts_its_own_way_and_every_post_stays_reachable(plan):
    from apps.publishing import linking

    choices = [linking.varied(f"site{i}.test") for i in range(60)]
    assert linking.varied("site1.test") == choices[1], "the same site, the same choice"
    for field in ("nav", "home_style", "home_heading", "home_hub_link"):
        assert len({c[field] for c in choices}) > 1, f"{field} differs between sites"
    assert all(c["home_hub_link"] for c in choices if c["nav"] == PublishingPlan.Nav.NONE), "the section reachable"
    assert all(c["home_latest"] == 1 for c in choices if c["home_style"] == PublishingPlan.Home.SINGLE)

    PublishingPlan.objects.filter(pk=plan.pk).update(hub_path="/blog/", hub_title="Статті", latest_heading="Нове",
                                                     nav="none", home_style="paragraphs", home_heading=False,
                                                     home_hub_link=False, home_latest=3)  # fmt: skip
    written(plan, status=S.PUBLISHED, published_at=timezone.now(), summary="Коротко про догляд.")
    run_job(create_job("redeploy_site", plan.site).pk)
    root = served(plan.site)
    home = (root / "index.html").read_text()
    assert '<a href="/blog/skin-care-routine/">' in home and "— Коротко про догляд.</p>" in home, "a paragraph"
    assert "Нове" not in home and '<a href="/blog/">Статті</a>' in home, "no heading; the section without a menu"
    assert '<a href="/blog/">' not in (root / "routine/index.html").read_text(), "not in the menu"

    PublishingPlan.objects.filter(pk=plan.pk).update(home_style="single", home_latest=1, nav="header")
    run_job(create_job("redeploy_site", plan.site).pk)
    home = (served(plan.site) / "index.html").read_text()
    assert 'Коротко про догляд. <a href="/blog/skin-care-routine/">' in home


def test_a_plan_writes_ahead_publishes_on_the_date_and_sees_the_post_live(plan):
    now = timezone.now()
    assert schedule.ensure_upcoming(plan, now) == schedule.UPCOMING
    first = Post.objects.filter(plan=plan).order_by("publish_at").first()
    assert now + timedelta(days=1) <= first.publish_at <= now + timedelta(days=3, hours=23), "the first one soon"
    second = Post.objects.filter(plan=plan).order_by("publish_at").last()
    gap = second.publish_at - first.publish_at
    assert schedule.interval(plan) * 0.5 < gap < schedule.interval(plan) * 1.5, "then about one interval apart"

    out = schedule.tick(first.publish_at - timedelta(days=1))  # within WRITE_AHEAD: written (eager job)
    assert out["writing"] == 1
    first.refresh_from_db()
    assert first.status == S.SCHEDULED, first.error
    assert first.path.startswith(plan.site.publishing_plan.hub_path) and first.title and first.keyword
    assert first.idea.source == TopicIdea.Source.CLAUDE and first.cost_usd > 0
    plan.refresh_from_db()
    assert plan.hub_title == "Articles" and plan.latest_heading == "Latest articles", "named on the first research"

    out = schedule.tick(first.publish_at + timedelta(minutes=1))
    assert out["deploys"] == 1 and out["live"] == 1, "deployed (eager) and seen on the site"
    first.refresh_from_db()
    assert first.status == S.PUBLISHED and first.live_at
    assert (served(plan.site) / first.path.strip("/") / "index.html").is_file()
    assert NotificationEvent.objects.filter(event_type="publishing.published").exists()
    assert Post.objects.filter(plan=plan, publish_at__gt=first.publish_at).count() == schedule.UPCOMING


def test_a_post_for_review_waits_for_an_admin(plan, admin):
    PublishingPlan.objects.filter(pk=plan.pk).update(review=True)
    plan.refresh_from_db()
    post = Post.objects.create(plan=plan, site=plan.site, publish_at=timezone.now() + timedelta(days=4))
    schedule.start_writing()
    post.refresh_from_db()
    assert post.status == S.REVIEW, "written five days ahead and held"
    assert NotificationEvent.objects.filter(event_type="publishing.review_needed").exists()
    assert schedule.publish_due(post.publish_at + timedelta(minutes=1)) == {}, "not approved: not published"
    services.publish_now(post, admin)
    post.refresh_from_db()
    assert post.status == S.SCHEDULED and post.approved_by == admin
    assert schedule.publish_due() and Post.objects.get(pk=post.pk).status == S.PUBLISHED


def test_an_article_that_fails_its_checks_is_asked_for_again_then_the_post_fails(plan):
    def good(request):
        return answers.fake_article(request.context)

    def bad(request):
        return {**good(request), "blocks": [{"type": "heading", "level": 2, "text": "Only a heading", "items": []}]}

    post = Post.objects.create(plan=plan, site=plan.site, publish_at=timezone.now())

    def ideas(request):
        return answers.fake_ideas(request.context)

    FakeProvider.script = [ideas, bad, good]  # one bad article: the second attempt is checked and used
    run_job(schedule.write(post).pk)
    post.refresh_from_db()
    assert post.status == S.SCHEDULED, post.error
    FakeProvider.script = [bad, bad]
    post2 = Post.objects.create(plan=plan, site=plan.site, publish_at=timezone.now())
    run_job(schedule.write(post2).pk)
    post2.refresh_from_db()
    assert post2.status == S.FAILED and "did not pass the checks" in post2.error and post2.cost_usd > 0
    assert NotificationEvent.objects.filter(event_type="publishing.failed").exists()


@pytest.mark.parametrize(
    "change, problem",
    [
        (lambda d: d | {"title": "x" * 80}, "title"),
        (lambda d: d | {"meta_description": "short"}, "meta_description"),
        (lambda d: d | {"blocks": d["blocks"][1:]}, "starts with a paragraph"),
        (lambda d: d | {"links": [{"path": "/elsewhere/", "anchor": "related guide 1"}]}, "not one of the site's"),
        (lambda d: d | {"links": [{"path": "/ingredients/", "anchor": "not in the text"}]}, "is not in any paragraph"),
        (lambda d: d | {"summary": "See https://spam.example for more"}, "no URLs"),
        (lambda d: d | {"title": "<b>Bold</b> skin care routine"}, "plain text only"),
        (lambda d: d | {"title": "Something else entirely"}, "the title does not mention"),
    ],
)
def test_the_checks_of_an_article(change, problem):
    ctx = {"keyword": "skin care routine", "words": 400, "pages": {"/ingredients/": "I", "/routine/": "R"}}
    data = answers.fake_article(ctx)
    assert answers.check_article(data, ctx) == []
    assert any(problem in p for p in answers.check_article(change(data), ctx))


def test_research_takes_googles_suggestions_and_leaves_out_what_the_site_covers(plan, monkeypatch):
    plan.research = PublishingPlan.Research.SERP
    plan.hub_title, plan.country = "Blog", "UA"
    plan.save()
    monkeypatch.setattr(research.dataforseo, "countries", lambda: {"UA": 2804})
    row = SimpleNamespace(related=["skin care routine for teens", "skin types", "a"], organic=[],
                          questions=["How often to exfoliate?"])  # fmt: skip
    asked = []
    monkeypatch.setattr(research.seo, "serp_of", lambda kw, loc, lang, site=None: asked.append((kw, loc, lang)) or (
        row, Decimal("0.002")))  # fmt: skip
    cost = research.research(plan, titles=["Skin types explained"], key="t")
    assert cost == Decimal("0.002") and asked == [("skin care", 2804, "uk")]
    ideas = {i.phrase: i for i in plan.ideas.all()}
    assert set(ideas) == {"skin care routine for teens", "How often to exfoliate"}, "covered and one-word left out"
    assert ideas["skin care routine for teens"].questions == ["How often to exfoliate?"]
    research.research(plan, titles=[], key="t2")
    assert plan.ideas.count() == 3 and asked[1][0] != "skin care", "the next seed, the same ideas not twice"


def test_a_plans_budget_stops_the_writing_until_next_month(plan):
    PublishingPlan.objects.filter(pk=plan.pk).update(monthly_budget_usd=Decimal("0.01"))
    written(plan, cost_usd=Decimal("0.02"), status=S.PUBLISHED, path="/blog/old/")
    post = Post.objects.create(plan=plan, site=plan.site, publish_at=timezone.now())
    run_job(schedule.write(post).pk)
    post.refresh_from_db()
    assert post.status == S.PLANNED and "budget" in post.error


def test_the_api(plan, admin):
    api = APIClient()
    api.force_authenticate(admin)
    data = api.get("/api/publishing/").json()
    assert data["count"] == 1 and data["results"][0]["plan"]["enabled"] and data["can_edit"]
    other = Site.objects.create(domain=plan.site.domain.__class__.objects.create(name="new.test", status="approved"),
                                template=plan.site.template, status=Site.Status.LIVE)  # fmt: skip
    r = api.put(f"/api/publishing/sites/{other.pk}/plan/", {"enabled": False}, format="json")
    from apps.publishing.linking import varied

    assert {k: r.json()[k] for k in varied("new.test")} == varied("new.test"), "a new plan: the site's own linking"
    r = api.put(f"/api/publishing/sites/{plan.site.pk}/plan/", {"posts_per_month": 8, "country": "ua",
                                                                "seeds": [" serum ", ""]}, format="json")  # fmt: skip
    assert r.status_code == 200, r.json()
    assert r.json()["posts_per_month"] == 8 and r.json()["country"] == "UA"
    assert r.json()["seeds"] == ["serum"]
    for bad in ({"posts_per_month": 0}, {"words": 50}, {"country": "Ukraine"}, {"research": "x"}):
        assert api.put(f"/api/publishing/sites/{plan.site.pk}/plan/", bad, format="json").status_code == 400, bad

    post = written(plan, status=S.REVIEW)
    detail = api.get(f"/api/publishing/sites/{plan.site.pk}/").json()
    assert any(p["id"] == post.pk and p["blocks"] for p in detail["posts"])
    r = api.patch(f"/api/publishing/posts/{post.pk}/", {"title": "A better skin care routine"}, format="json")
    assert r.status_code == 200 and r.json()["title"] == "A better skin care routine"
    assert api.patch(f"/api/publishing/posts/{post.pk}/", {"title": "<script>"}, format="json").status_code == 400
    assert api.post(f"/api/publishing/posts/{post.pk}/approve/").json()["post"]["status"] == S.SCHEDULED
    assert api.post(f"/api/publishing/posts/{post.pk}/approve/").status_code == 400, "approved already"

    operator = User.objects.create_user("op", password="x", is_staff=True)
    api.force_authenticate(operator)
    assert api.get("/api/publishing/").json()["count"] == 0, "only the sites they may see"
    assert api.post(f"/api/publishing/posts/{post.pk}/skip/").status_code == 403
