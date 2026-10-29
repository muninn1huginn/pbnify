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
from apps.publishing import answers, render, research, schedule, services
from apps.publishing.models import Post, PublishingPlan, TopicIdea
from apps.sites.models import Site

pytestmark = [pytest.mark.django_db, pytest.mark.usefixtures("fake_claude")]
S = Post.Status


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


def deploy_job(site, status, error="") -> Job:
    job = create_job("redeploy_site", site)
    Job.objects.filter(pk=job.pk).update(status=status, error=error, finished_at=timezone.now())
    return Job.objects.get(pk=job.pk)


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
    named = re.search(r"Sitemap: https://glow.test/(\S+)", (root / "robots.txt").read_text()).group(1)
    sitemap = (root / named).read_text()  # the site's own, whatever its look named it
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
    # 1-3 days ahead, then at a random hour of that (local) day: a later day, not 24 h (at 18:00, tomorrow 9:00)
    days = (timezone.localdate(first.publish_at) - timezone.localdate(now)).days
    assert 1 <= days <= 3, "the first one soon"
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
    services.approve(post, admin)
    post.refresh_from_db()
    assert post.status == S.SCHEDULED and post.approved_by == admin and post.approved
    services.edit(post, {"title": "Skin care routine, made simple"}, admin)
    post.refresh_from_db()
    assert post.status == S.REVIEW and not post.approved, "changed after approval: to be approved again"
    PublishingPlan.objects.filter(pk=plan.pk).update(review=False)
    Post.objects.filter(pk=post.pk).update(status=S.SCHEDULED)  # approved once, then changed by hand in the database
    PublishingPlan.objects.filter(pk=plan.pk).update(review=True)
    assert schedule.publish_due(post.publish_at + timedelta(minutes=1)) == {}, "what goes out is what was approved"
    services.publish_now(Post.objects.get(pk=post.pk), admin)
    assert schedule.publish_due(), "approved as it is now"
    assert Post.objects.get(pk=post.pk).status == S.PUBLISHING
    assert schedule.confirm() == 1 and Post.objects.get(pk=post.pk).status == S.PUBLISHED


def test_an_article_that_fails_its_checks_is_asked_for_again_then_the_post_fails(
    plan, django_capture_on_commit_callbacks
):
    def good(request):
        return answers.fake_article(request.context)

    def bad(request):
        return {**good(request), "blocks": [{"type": "heading", "level": 2, "text": "Only a heading", "items": []}]}

    post = Post.objects.create(plan=plan, site=plan.site, publish_at=timezone.now())

    def ideas(request):
        return answers.fake_ideas(request.context)

    FakeProvider.script = [ideas, bad, good]  # one bad article: the second attempt is checked and used
    schedule.write(post)  # eager: run at once
    post.refresh_from_db()
    assert post.status == S.SCHEDULED, post.error
    FakeProvider.script = [bad, bad]
    post2 = Post.objects.create(plan=plan, site=plan.site, publish_at=timezone.now())
    with django_capture_on_commit_callbacks(execute=True):  # the job's outcome is told on commit
        schedule.write(post2)
    post2.refresh_from_db()
    assert post2.status == S.FAILED and "did not pass the checks" in post2.error and post2.cost_usd > 0
    plan.refresh_from_db()
    assert plan.failures == 1 and not plan.stalled
    assert NotificationEvent.objects.filter(event_type="publishing.failed").exists()
    assert not NotificationEvent.objects.filter(event_type="jobs.failed").exists(), "said once, by publishing"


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
    assert plan.ideas.count() == 3 and asked[1][0] == "skin care routine for teens", "a found phrase explored next"
    deeper = plan.ideas.get(phrase="skin types")
    assert deeper.depth == 1 and deeper.cluster == "skin care", "one step out, in the seed's cluster"
    assert [s for s, _, _ in research.seeds(plan)] == ["skin care", "skin care routine for teens"], "no further"


def test_research_keeps_off_what_wanders_or_repeats(plan, monkeypatch):
    plan.research, plan.hub_title, plan.country = PublishingPlan.Research.SERP, "Blog", "UA"
    plan.save()
    monkeypatch.setattr(research.dataforseo, "countries", lambda: {"UA": 2804})
    row = SimpleNamespace(organic=[], questions=[], related=[
        "best phone deals today",  # wandered off: nothing of the seed or the site's topic
        "skin care routine steps", "skin care routine steps order",  # the second is the first again
    ])  # fmt: skip
    monkeypatch.setattr(research.seo, "serp_of", lambda *a, **k: (row, Decimal(0)))
    research.research(plan, titles=["Night cream"], key="t")
    assert list(plan.ideas.values_list("phrase", flat=True)) == ["skin care routine steps"]
    research.add_ideas(
        plan, [("evening skin care routine", "related")], seed="x", titles=["Skin care routine at night"]
    )
    assert plan.ideas.count() == 1, "most of its words in a title the site has: the same search"


def test_a_plans_budget_stops_the_writing_until_next_month(plan):
    from apps.publishing.pipeline import add_cost, month_spent, this_month

    PublishingPlan.objects.filter(pk=plan.pk).update(monthly_budget_usd=Decimal("0.01"))
    old = written(plan, status=S.PUBLISHED, path="/blog/old/")
    add_cost(old, Decimal("0.02"))
    assert month_spent(plan) == Decimal("0.02")
    post = Post.objects.create(plan=plan, site=plan.site, publish_at=timezone.now())
    schedule.write(post)  # eager: run at once
    post.refresh_from_db()
    assert post.status == S.PLANNED and "budget" in post.error
    services.edit(old, {"summary": "Edited later."}, None)  # editing costs nothing: the month's sum is unchanged
    assert month_spent(plan) == Decimal("0.02")
    PublishingPlan.objects.filter(pk=plan.pk).update(spent_month=this_month() - timedelta(days=1))
    assert month_spent(plan) == 0, "a new month, a new budget"


def test_a_failed_deploy_puts_the_post_back_and_three_fail_it(plan):
    post = written(plan, status=S.PUBLISHING, published_at=timezone.now())
    for attempt in (1, 2, 3):
        job = deploy_job(plan.site, Job.Status.FAILED, error="rsync: connection refused")
        Post.objects.filter(pk=post.pk).update(status=S.PUBLISHING, deploy_job=job)
        assert schedule.confirm() == 0
        post.refresh_from_db()
        assert post.deploy_attempts == attempt and "connection refused" in post.error
        assert post.status == (S.FAILED if attempt == 3 else S.SCHEDULED), "back for the next round, then failed"
    assert NotificationEvent.objects.filter(event_type="publishing.failed").exists()


def test_a_post_the_build_left_out_fails_with_the_builds_reason(plan):
    PublishingPlan.objects.filter(pk=plan.pk).update(hub_path="/blog/", hub_title="Blog")
    post = written(plan, status=S.PUBLISHING, published_at=timezone.now(), path="/routine/")  # a page of the site
    job = create_job("redeploy_site", plan.site)
    Post.objects.filter(pk=post.pk).update(deploy_job=job)
    run_job(job.pk)
    assert job.__class__.objects.get(pk=job.pk).status == Job.Status.SUCCEEDED, "the site deploys all the same"
    schedule.confirm()
    post.refresh_from_db()
    assert post.status == S.FAILED and "is a page of the site already" in post.error


def test_a_deployed_post_is_checked_at_once_and_fails_only_after_the_window(plan):
    job = deploy_job(plan.site, Job.Status.SUCCEEDED)
    post = written(plan, status=S.PUBLISHING, published_at=timezone.now(), deploy_job=job, path="/blog/nowhere/")
    assert schedule.confirm() == 0
    post.refresh_from_db()
    assert post.status == S.PUBLISHING and post.error.startswith("Checking: /blog/nowhere/ answers 404")
    schedule.confirm(timezone.now() + schedule.VERIFY_WINDOW + timedelta(minutes=1))
    post.refresh_from_db()
    assert post.status == S.FAILED and "Not right on the live site" in post.error


def test_writing_failures_in_a_row_stop_the_plan_and_saving_it_starts_it_again(plan, admin):
    def ideas(request):
        return answers.fake_ideas(request.context)

    def bad(request):
        return {"title": "x"}

    FakeProvider.script = [ideas] + [bad] * 6
    posts = [Post.objects.create(plan=plan, site=plan.site, publish_at=timezone.now()) for _ in range(3)]
    for post in posts:
        schedule.write(post)  # eager: run at once
    plan.refresh_from_db()
    assert plan.failures == 3 and plan.stalled and schedule.at_risk(plan).startswith("Stopped")
    Post.objects.create(plan=plan, site=plan.site, publish_at=timezone.now())
    assert schedule.start_writing() == 0, "a stopped plan writes nothing (each attempt costs)"
    stopped = NotificationEvent.objects.get(deduplication_key=schedule.stall_key(plan))
    assert stopped.is_open
    services.save_plan(plan, {}, admin)
    plan.refresh_from_db()
    assert not plan.stalled and plan.failures == 0
    stopped.refresh_from_db()
    assert not stopped.is_open, "started again: the incident is closed"


def test_a_plan_is_at_risk_when_its_next_post_is_not_ready_in_time(plan):
    soon = Post.objects.create(plan=plan, site=plan.site, publish_at=timezone.now() + timedelta(hours=10))
    assert "is planned" in schedule.at_risk(plan)
    Post.objects.filter(pk=soon.pk).update(status=S.SCHEDULED)
    assert schedule.at_risk(plan) == ""
    PublishingPlan.objects.filter(pk=plan.pk).update(review=True)
    plan.refresh_from_db()
    assert "not approved" in schedule.at_risk(plan)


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


def test_the_list_of_sites_does_not_query_each_row(plan, admin):
    from django.db import connection
    from django.test.utils import CaptureQueriesContext

    api = APIClient()
    api.force_authenticate(admin)
    soon = timezone.now() + timedelta(hours=10)

    def add_site(name):
        domain = plan.site.domain.__class__.objects.create(name=name, status="approved")
        site = Site.objects.create(domain=domain, template=plan.site.template, status=Site.Status.LIVE)
        other = PublishingPlan.objects.create(site=site, enabled=True, research=PublishingPlan.Research.NONE)
        Post.objects.create(plan=other, site=site, publish_at=soon, path=f"/blog/{name}/")

    def queries():
        with CaptureQueriesContext(connection) as ctx:
            rows = api.get("/api/publishing/").json()["results"]
        return len(ctx), rows

    add_site("one.test")
    few, _ = queries()
    for i in range(5):
        add_site(f"more{i}.test")
    many, rows = queries()
    assert many == few, "the same queries for 2 sites and for 7"
    row = next(r for r in rows if r["domain"] == "one.test")
    assert "is planned" in row["risk"] and row["next"]["url"].endswith("one.test/blog/one.test/")


def test_a_country_comes_from_the_language_and_a_plan_without_one_stops_instead_of_failing(plan, admin, monkeypatch):
    monkeypatch.setattr(research.dataforseo, "countries", lambda: {"US": 2840, "UA": 2804})
    site = plan.site
    Site.objects.filter(pk=site.pk).update(locale="en")
    plan.refresh_from_db()
    assert research.location(plan) == (2840, "en"), "a locale with no region: its language's country"
    Site.objects.filter(pk=site.pk).update(locale="xx")
    plan.refresh_from_db()
    with pytest.raises(research.NotConfigured):
        research.location(plan)

    api = APIClient()
    api.force_authenticate(admin)
    r = api.put(f"/api/publishing/sites/{site.pk}/plan/", {"research": "serp"}, format="json")
    assert r.status_code == 400 and "Set the plan's country" in r.json()["errors"]["country"][0]
    assert api.put(f"/api/publishing/sites/{site.pk}/plan/", {"research": "serp", "country": "us"},
                   format="json").status_code == 200  # fmt: skip

    PublishingPlan.objects.filter(pk=plan.pk).update(research="serp", country="", hub_title="Blog")
    post = Post.objects.create(plan=plan, site=site, publish_at=timezone.now())
    schedule.write(post)
    post.refresh_from_db()
    plan.refresh_from_db()
    assert post.status == S.PLANNED and post.error.startswith("Waiting: Set the plan's country"), post.error
    assert "Set the plan's country" in plan.stalled and plan.failures == 0, "the plan's fault, not the post's"
    assert schedule.start_writing() == 0


FLAT = """<html><head><title>SendTo FTP Help</title></head>
<body bgcolor="#FFFFEE">
<p><img src="logo.gif"> | <a href="./">Home Page</a> | <a href="help.html">Help</a></p>
<hr>
<dl><dd><a href="#introduction">What is it</a></dd><dd><a href="#install">How to install</a></dd></dl>
<p><font face="Arial" size="3"><b>What is it</b><a name="introduction"></a><br>SendTo FTP is an easy-to-use file
transfer program for sending files from your local PC to a remote host, very handy and time saving for web page
publishing and updating.</font></p>
<p><font face="Arial" size="3"><b>How to install</b><br>To install it, unzip the downloaded file to a temporary
folder and run Setup.exe, which creates a shortcut in your Windows Send To folder and replaces the files of an
earlier version.</font></p>
<hr>
<p>Footer: <a href="kpalive.html">Keep It Alive</a> | <a href="contact.html">Contact</a></p>
</body></html>"""


def test_a_page_with_its_text_right_in_body_carries_a_post_between_its_header_and_footer():
    from types import SimpleNamespace

    post = SimpleNamespace(
        path="/awake.html", title="Keep a PC awake", meta_description="d" * 120, links=[],
        blocks=[{"type": "heading", "level": 2, "text": "Why it sleeps", "items": []},
                {"type": "paragraph", "level": 0, "text": "How to keep a PC awake.", "items": []}],
        published_at=timezone.now(), publish_at=None,
    )  # fmt: skip
    template = render.Template("/sftp/help.html", FLAT)
    page = render.post_page_any([template], post, base_url="https://x.test", locale="en", related=[],
                                related_heading="")  # fmt: skip
    assert "How to keep a PC awake." in page and "SendTo FTP is an easy-to-use" not in page, "the old text replaced"
    assert '<a href="/sftp/help.html">Help</a>' in page and '<a href="/sftp/">Home Page</a>' in page, (
        "its relative links still lead where they led: no link to itself, no 404"
    )
    assert '<img src="/sftp/logo.gif">' in page and '<a href="/sftp/kpalive.html">Keep It Alive</a>' in page
    assert "#introduction" not in page, "the old page's table of contents goes with its text"
    assert '<p><font face="Arial" size="3">How to keep a PC awake.</font></p>' in page, "written as its own"
    assert '<h1><font face="Arial" size="4">Keep a PC awake</font></h1>' in page, "as large as its bold lines"
    assert '<h2><font face="Arial" size="3">Why it sleeps</font></h2>' in page
    assert "data-publishing-text" not in page and "<title>Keep a PC awake</title>" in page

    newest = [render.Listed("/awake.html", "Keep a PC awake", "Short.", "2026-10-24")]
    home = render.home_with_latest(FLAT, newest, style="list", heading="New", hub="/tips.html", hub_title="Tips",
                                   hub_link=True)  # fmt: skip
    assert home.index('<a href="/awake.html">') < home.index("Footer:"), "after the text, before the footer"
    assert (
        '<p><font face="Arial" size="3"><b>New</b><br>\n<a href="/awake.html">Keep a PC awake</a><br>\n'
        '<a href="/tips.html">Tips</a></font></p>'
    ) in home, "a bold line and lines of links, as the site writes"
    assert "<h2" not in home and "<ul" not in home


def test_posts_are_addressed_the_way_the_site_addresses_its_pages(plan, tmp_path):
    from apps.publishing import site as site_info

    tmp_path = tmp_path / "site"
    tmp_path.mkdir()
    (tmp_path / "help.html").write_text("x")
    (tmp_path / "about.html").write_text("x")
    (tmp_path / "index.html").write_text("x")
    assert site_info.url_style(tmp_path) == "files"
    hub = site_info.free_hub(tmp_path, "pclightning.com", "files")
    assert hub.endswith(".html") and hub.count("/") == 1
    names = {site_info.free_hub(tmp_path, f"site{i}.test", "dirs") for i in range(40)}
    assert len(names) > 10, "the section's address differs from site to site"
    plan.urls, plan.hub_path = PublishingPlan.Urls.FILES, "/tips.html"
    assert plan.post_path("keep-awake") == "/keep-awake.html"
    assert render.hub_path_of("/tips.html", 2) == "/tips-2.html" and render.hub_path_of("/tips/", 2) == "/tips/2/"
    plan.urls, plan.hub_path = PublishingPlan.Urls.DIRS, "/tips/"
    assert plan.post_path("keep-awake") == "/tips/keep-awake/"
    (tmp_path / "guides").mkdir()
    (tmp_path / "guides" / "index.html").write_text("x")
    (tmp_path / "oil").mkdir()
    (tmp_path / "oil" / "index.html").write_text("x")
    (tmp_path / "help.html").unlink()
    assert site_info.url_style(tmp_path) == "dirs"


def test_a_skipped_posts_failed_write_is_off_the_dashboard(plan):
    from apps.api.dashboard import build

    post = Post.objects.create(plan=plan, site=plan.site, publish_at=timezone.now() + timedelta(days=30))
    job = create_job(schedule.WRITE_JOB, post)
    Job.objects.filter(pk=job.pk).update(status="failed", finished_at=timezone.now(), error="pick_topic: no country")
    assert [j["id"] for j in build(30)["attention"]["failed_jobs"]] == [job.pk]
    Post.objects.filter(pk=post.pk).update(status=S.SKIPPED)
    assert build(30)["attention"]["failed_jobs"] == []


def test_skipping_a_failed_post_closes_its_incident(plan, admin):
    post = written(plan, status=S.FAILED)
    schedule.fail(post, "build: broken")
    incident = NotificationEvent.objects.get(deduplication_key=schedule.failure_key(post))
    services.skip(post, admin)
    incident.refresh_from_db()
    assert not incident.is_open, "out of the plan: nothing left to fix"
