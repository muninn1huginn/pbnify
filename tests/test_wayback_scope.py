from pathlib import Path

import pytest
from rest_framework.test import APIClient

from apps.builder.look import Look
from apps.core.jobs import create_job, run_job
from apps.core.models import Job
from apps.domains.models import Domain
from apps.sites.models import Site
from apps.wayback import cdx
from apps.wayback.cdx import Capture
from apps.wayback.scope import FilterPattern, Scope, assign_prefixes, parse_patterns
from apps.wayback.services import ensure_plan
from apps.wayback.snapshot import composite_file_list

from .fake_archive import FakeArchive

pytestmark = pytest.mark.django_db


@pytest.fixture
def archive(settings, tmp_path):
    settings.WAYBACK_ROOT = tmp_path / "wayback"
    settings.WAYBACK_MAX_BROKEN_LINKS = 0.6
    settings.WAYBACK_MIN_PAGES = 1
    # Two full restores in one test exceed the real 30 req/min archive.org budget; the fake has no limit.
    settings.API_RATE_LIMITS = {**settings.API_RATE_LIMITS, "archive_org": 10_000}
    fake = FakeArchive()
    cdx.TRANSPORT_OVERRIDE = fake.transport()
    yield fake
    cdx.TRANSPORT_OVERRIDE = None


@pytest.fixture
def plan(fakes, admin_user):
    domain = Domain.objects.create(name="glow.test", registrar=fakes["registrar"], source=Domain.Source.OWNED)
    site = Site.objects.create(domain=domain, kind=Site.Kind.WAYBACK)
    plan = ensure_plan(site)
    return plan


def restore(plan):
    job = create_job("wayback_restore", plan.site)
    result = run_job(job.pk)
    job.refresh_from_db()
    plan.refresh_from_db()
    return job, result


# --- unit ---------------------------------------------------------------------------
def test_filter_patterns_follow_wmd_straw():
    import re

    assert FilterPattern("Articles").matches("http://x.com/articles/a")  # plain text: case-insensitive substring
    assert FilterPattern(r"/\.html$/i").matches("http://x.com/A.HTML")  # /regex/flags
    assert not FilterPattern(r"/\.html$/").matches("http://x.com/A.HTML")
    # As in wmd-straw, anything wrapped in slashes is a regex: "/Articles/" is case-sensitive.
    assert FilterPattern("/Articles/").regex is not None
    assert not FilterPattern("/Articles/").matches("http://x.com/articles/a")
    with pytest.raises(re.error):
        parse_patterns("/(unclosed/")


def test_scope_keeps_homepage_and_maps_subdomains():
    scope = Scope(host="www.glow.test", prefixes={"blog.glow.test": "blog/"},
                  include=parse_patterns("/articles/"), exclude=parse_patterns("spf"))  # fmt: skip
    assert scope.wanted("http://glow.test/")  # homepage survives an include filter
    assert scope.wanted("http://glow.test/articles/retinol.html")
    assert not scope.wanted("http://glow.test/articles/spf.html")
    assert not scope.wanted("http://glow.test/about/")
    assert scope.file_id("http://blog.glow.test/post-1.html") == "blog/post-1.html"
    assert scope.file_id("http://blog.glow.test/") == "blog/"
    assert scope.in_site("https://blog.glow.test/x") and not scope.in_site("http://shop.glow.test/")
    assert scope.subdomain_of_site("http://shop.glow.test/") == "shop.glow.test"
    assert scope.subdomain_of_site("http://glow.test.evil/") is None


def test_prefix_collision_uses_full_host():
    assert assign_prefixes("glow.test", ["blog.glow.test", "shop.eu.glow.test"], {"blog", "about"}) == {
        "blog.glow.test": "blog.glow.test/",
        "shop.eu.glow.test": "shop-eu/",
    }


def test_from_timestamp_lower_bound():
    caps = [Capture("20120101000000", "http://glow.test/old.html", "200", "text/html"),
            Capture("20160101000000", "http://glow.test/new.html", "200", "text/html")]  # fmt: skip
    scope = Scope(host="glow.test", from_timestamp="2015")
    assert [c.original for c in composite_file_list(caps, "", 100, scope)] == ["http://glow.test/new.html"]


# --- pipeline -----------------------------------------------------------------------------
def test_exclude_filter_skips_urls_and_links_are_cleaned(archive, plan):
    plan.exclude_patterns = "spf.html\n/index-tracking/i"
    plan.save()
    job, result = restore(plan)
    assert result.status == Job.Status.SUCCEEDED, job.error
    ids = set(plan.files.values_list("file_id", flat=True))
    assert "articles/spf.html" not in ids and "articles/index-tracking.html" not in ids
    assert "" in ids and "articles/retinol.html" in ids
    home = (Path(plan.output_dir) / "index.html").read_text()
    assert "spf.html" not in home  # link to an excluded page does not dangle


def test_include_filter(archive, plan):
    plan.include_patterns = r"/retinol\.html$/"
    plan.save()
    restore(plan)
    assert set(plan.files.filter(origin="cdx").values_list("file_id", flat=True)) == {"", "articles/retinol.html"}


def test_subdomain_discovery_then_opt_in(archive, plan):
    job, result = restore(plan)
    assert result.status == Job.Status.SUCCEEDED, job.error
    assert plan.discovered_subdomains == {"blog.glow.test": 1}
    assert not plan.files.filter(file_id__startswith="blog").exists(), "not restored until the operator opts in"

    plan.subdomains = ["blog.glow.test"]
    plan.save()
    job, result = restore(plan)
    assert result.status == Job.Status.SUCCEEDED, job.error
    assert plan.subdomain_prefixes == {"blog.glow.test": "blog/"}
    ids = set(plan.files.values_list("file_id", flat=True))
    assert {"blog/", "blog/post-1.html"} <= ids
    out = Path(plan.output_dir)
    home = (out / "index.html").read_text()
    assert 'href="blog/"' in home  # absolute subdomain link rewritten to the local prefix
    blog = (out / "blog" / "index.html").read_text()
    assert 'href="post-1.html"' in blog and 'href="../about/"' in blog
    assert "https://glow.test/blog/post-1.html" in (out / Look.for_site(plan.site).sitemap_path).read_text()


def test_reset_starts_over_but_keeps_settings(archive, plan, admin_user, settings):
    plan.exclude_patterns = "spf.html"
    plan.save()
    restore(plan)
    assert plan.files.exists() and plan.output_dir
    api = APIClient()
    api.force_authenticate(admin_user)
    r = api.post(f"/api/sites/{plan.site_id}/wayback/reset/")
    assert r.status_code == 200, r.content
    plan.refresh_from_db()
    assert not plan.files.exists() and plan.output_dir == "" and plan.cdx_stats == {}
    assert not (settings.WAYBACK_ROOT / str(plan.pk)).exists()
    assert plan.exclude_patterns == "spf.html"
    before = len(archive.calls)
    restore(plan)
    assert any("/cdx/" in c for c in archive.calls[before:]), "listing fetched again after reset"


def test_api_validates_scope_fields(archive, plan, admin_user):
    api = APIClient()
    api.force_authenticate(admin_user)
    url = f"/api/sites/{plan.site_id}/wayback/"
    assert api.patch(url, {"exclude_patterns": "/(bad/"}, format="json").status_code == 400
    assert api.patch(url, {"subdomains": ["evil.example"]}, format="json").status_code == 400
    assert api.patch(url, {"from_timestamp": "20x6"}, format="json").status_code == 400
    r = api.patch(url, {"subdomains": ["Blog.Glow.test", "www.blog.glow.test"], "from_timestamp": "2014"},
                  format="json")  # fmt: skip
    assert r.status_code == 200 and r.json()["subdomains"] == ["blog.glow.test"]


def test_start_over_with_settings_analysis_and_in_bulk(archive, plan, admin_user, settings):
    from apps.core.jobs import create_job
    from apps.core.models import Job
    from apps.sites.models import Site

    plan.exclude_patterns, plan.from_timestamp, plan.strip_scripts = "spf.html", "2015", True
    plan.timestamp_set_manually, plan.target_timestamp = True, "20160301"
    plan.save()
    restore(plan)
    Site.objects.filter(pk=plan.site_id).update(status=Site.Status.CONTENT_READY)
    api = APIClient()
    api.force_authenticate(admin_user)
    r = api.post(f"/api/sites/{plan.site_id}/wayback/reset/", {"settings": True, "analyze": True}, format="json")
    assert r.status_code == 200 and r.json()["job"], r.content
    plan.refresh_from_db()
    assert (plan.exclude_patterns, plan.from_timestamp, plan.strip_scripts, plan.timestamp_set_manually) == (
        "", "", False, False)  # fmt: skip
    assert plan.target_timestamp  # chosen again by the analysis that just ran
    assert Site.objects.get(pk=plan.site_id).status == Site.Status.DRAFT
    assert Job.objects.get(pk=r.json()["job"]).job_type == "wayback_analyze"

    busy = create_job("wayback_restore", plan.site)
    r = api.post("/api/sites/wayback_start_over/", {"ids": [plan.site_id]}, format="json").json()
    assert r["done"] == [] and "still running" in r["skipped"][plan.site.domain.name]
    Job.objects.filter(pk=busy.pk).update(status="cancelled")
    r = api.post("/api/sites/wayback_start_over/", {"ids": [plan.site_id]}, format="json").json()
    assert r["done"] == [plan.site.domain.name] and not plan.files.exists()
