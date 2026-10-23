from pathlib import Path

import pytest
from django.db import models

from apps.builder.look import Look
from apps.builder.static_builder import validate_build
from apps.core.jobs import create_job, reset_step, run_job
from apps.core.models import Job
from apps.domains.models import Domain
from apps.sites.models import Site
from apps.wayback import cdx
from apps.wayback.classify import classify_html
from apps.wayback.ids import file_id_for, local_relpath
from apps.wayback.models import WaybackFile, WaybackSnapshotPlan
from apps.wayback.services import ensure_plan
from apps.wayback.snapshot import choose

from .fake_archive import FakeArchive

pytestmark = pytest.mark.django_db


@pytest.fixture
def archive(settings, tmp_path):
    settings.WAYBACK_ROOT = tmp_path / "wayback"
    settings.WAYBACK_MAX_BROKEN_LINKS = 0.5  # the fake site has 2 of 6 links broken on purpose
    fake = FakeArchive(fail_first_cdx_with_429=True)
    cdx.TRANSPORT_OVERRIDE = fake.transport()
    yield fake
    cdx.TRANSPORT_OVERRIDE = None


@pytest.fixture
def wb_site(fakes):
    domain = Domain.objects.create(name="glow.test", registrar=fakes["registrar"], source=Domain.Source.OWNED)
    return Site.objects.create(domain=domain, kind=Site.Kind.WAYBACK)


def verify(site, admin_user):
    return ensure_plan(site)


def run(job_type, site):
    job = create_job(job_type, site)
    result = run_job(job.pk)
    job.refresh_from_db()
    return job, result


def test_analysis_downloads_no_content(archive, wb_site):
    job, result = run("wayback_analyze", wb_site)
    assert result.status == Job.Status.SUCCEEDED, job.error
    assert [s.name for s in job.steps.all()] == ["cdx_index", "select_snapshot"]
    assert not any("id_/" in c and "glow.test/css" in c for c in archive.calls), "no content downloads"
    assert not WaybackFile.objects.exists()


def test_snapshot_skips_parked_era(archive, wb_site):
    run("wayback_analyze", wb_site)
    plan = WaybackSnapshotPlan.objects.get(site=wb_site)
    assert plan.target_timestamp.startswith("2016")
    rejected = [s for s in plan.selection_report["samples"] if s["rejected"]]
    assert rejected and rejected[0]["timestamp"].startswith("2020")
    # 2016 "Glow Notes" -> 4 years without captures -> 2020 "for sale": the main era ends with 2016.
    assert plan.cutoff_timestamp == "20170101000000"


def test_full_restore(archive, wb_site, admin_user):
    plan = verify(wb_site, admin_user)
    job, result = run("wayback_restore", wb_site)
    assert result.status == Job.Status.SUCCEEDED, job.error
    plan.refresh_from_db()
    out = Path(plan.output_dir)

    files = {f.file_id: f.status for f in plan.files.all()}
    assert "casino.html" not in files, "post-drop files must not be restored"
    assert files["img/bg.png"] == "saved", "asset found by closest-capture lookup"
    assert files["img/hover.png"] == "saved", "image named only inside a script is kept"
    assert files["img/orphan.png"] == "skipped", "image no page uses is not downloaded"
    assert not any("img/orphan.png" in c for c in archive.calls if "id_/" in c)
    assert files["articles/spf.html"] == "saved", "archive redirect followed"
    assert "articles/index-tracking.html" in files  # utm_* query dropped -> no __q suffix

    home = (out / "index.html").read_text()
    assert "archive.org" not in home
    assert "google-analytics" not in home and "_gaq" not in home
    assert "dead-widgets" not in home
    assert "<form" not in home
    assert 'href="about/"' in home and 'href="articles/spf.html"' in home
    assert 'src="js/menu.js"' in home and 'src="img/logo.png"' in home
    assert "missing.png" not in home
    assert "gone.html" not in home and "Gone article" in home  # broken link unwrapped, text kept
    assert "other.example" not in home and "Partner" in home  # outbound link removed, text kept
    post = plan.quality_report["postprocess"]
    assert post["outbound_domains"]["other.example"] == 1 and post["external_leftovers"] == []
    assert home.count('charset="utf-8"') == 1 and "iso-8859-1" not in home

    about = (out / "about" / "index.html").read_text(encoding="utf-8")
    assert "Ми пишемо про догляд" in about, "cp1251 page converted to UTF-8"
    retinol = (out / "articles" / "retinol.html").read_text()
    assert 'href="../about/"' in retinol
    assert "deep.html" not in retinol  # no existing ancestor except homepage -> unwrapped
    css = (out / "css" / "site.css").read_text()
    assert 'url("../img/bg.png")' in css and 'url("../img/logo.png")' in css

    assert (out / "articles" / "index.html").is_file(), "directory index generated"
    sitemap = Look.for_site(plan.site).sitemap_path
    assert "https://glow.test/articles/retinol.html" in (out / sitemap).read_text()
    assert f"Sitemap: https://glow.test/{sitemap}" in (out / "robots.txt").read_text()
    assert validate_build(out, ("index.html", "robots.txt", sitemap)) == []
    summary = plan.quality_report["summary"]
    assert summary["pages_restored"] == summary["pages_total"]
    # missing.png is referenced but was never archived: it counts as missing although no file row failed
    assert "img/missing.png" in post["missing_assets"]
    assert summary["assets_not_archived"] == 1 and summary["assets_missing"] >= 1
    assert summary["assets_restored"] == summary["assets_total"] - summary["assets_missing"]
    assert plan.review_status == "passed"
    assert wb_site.__class__.objects.get(pk=wb_site.pk).status == "content_ready"


def test_output_follows_moved_data_dir(archive, wb_site, admin_user, settings, tmp_path):
    """A plan restored under the host checkout still builds once the data dir is /data in the containers."""
    verify(wb_site, admin_user)
    run("wayback_restore", wb_site)
    plan = WaybackSnapshotPlan.objects.get(site=wb_site)
    moved = tmp_path / "moved"
    settings.WAYBACK_ROOT.rename(moved)
    settings.WAYBACK_ROOT = moved
    assert not Path(plan.output_dir).exists()
    assert (plan.output_path / "index.html").is_file()


def test_resume_skips_saved_files(archive, wb_site, admin_user):
    verify(wb_site, admin_user)
    run("wayback_restore", wb_site)
    before = len(archive.calls)
    job, result = run("wayback_restore", wb_site)  # new job, same plan
    assert result.status == Job.Status.SUCCEEDED
    raw_fetches = [c for c in archive.calls[before:] if "id_/" in c and "/cdx/" not in c]
    homepage_samples = [c for c in raw_fetches if c.rstrip("/").endswith(("glow.test", "www.glow.test"))]
    assert len(raw_fetches) == len(homepage_samples), "only snapshot sampling re-fetches; files are not re-downloaded"


def test_low_quality_goes_to_manual_review(archive, wb_site, admin_user, settings):
    settings.WAYBACK_QUALITY_THRESHOLD = 0.999
    plan = verify(wb_site, admin_user)
    job, result = run("wayback_restore", wb_site)
    assert result.status == Job.Status.FAILED and "manual review" in job.error
    plan.refresh_from_db()
    assert plan.review_status == "needs_review"
    assert plan.progress["phase"] == "quality" and "manual review" in plan.progress["error"]  # shown in the UI
    plan.review_status = "approved"
    plan.save()
    reset_step(job)
    assert run_job(job.pk).status == Job.Status.SUCCEEDED


def test_launch_publishes_restored_site(archive, wb_site, admin_user, settings):
    verify(wb_site, admin_user)
    run("wayback_restore", wb_site)
    job, result = run("launch_site", wb_site)
    assert result.status == Job.Status.SUCCEEDED, job.error
    wb_site.refresh_from_db()
    current = settings.LOCAL_DEPLOY_ROOT / wb_site.server.name / "sites" / "glow.test" / "current"
    assert "Glow Notes" in (current / "index.html").read_text()


def test_launch_blocked_until_quality_passes(archive, wb_site, admin_user):
    plan = verify(wb_site, admin_user)
    run("wayback_restore", wb_site)
    plan.refresh_from_db()
    plan.review_status = WaybackSnapshotPlan.Review.NEEDS_REVIEW
    plan.save()
    job, result = run("launch_site", wb_site)
    assert result.status == Job.Status.FAILED and "quality review" in job.error


def test_ids_dedupe_and_safety():
    assert file_id_for("http://www.x.com/a/") == file_id_for("https://x.com/a") == "a"
    assert file_id_for("http://x.com/p?utm_source=1&id=2") == file_id_for("http://x.com/p?id=2")
    assert ".." not in local_relpath(file_id_for("http://x.com/../../etc/passwd"))


def test_choose_rejects_language_change():
    good_en = {"lang": "en", "text_len": 900, "parked": False, "spam": []}
    ja = {"lang": "ja", "text_len": 900, "parked": False, "spam": []}

    class C:
        def __init__(self, ts):
            self.timestamp = ts

    from collections import Counter

    chosen, report, _, _ = choose([(C("2021"), ja), (C("2015"), good_en), (C("2013"), good_en)],
                            Counter({"2015": 50, "2013": 40, "2021": 5}))  # fmt: skip
    assert chosen == "2015"
    assert "language" in report[0]["rejected"][0]


def test_classifier_parked_and_spam():
    assert classify_html("<title>Buy this domain</title><body>This domain is for sale</body>")["parked"]
    assert classify_html("<body>" + "online casino slots " * 5 + "</body>")["spam"] == ["casino"]


def test_429_without_retry_after_sets_shared_cooldown():
    import httpx

    from apps.core import ratelimit

    resp = httpx.Response(429)
    assert cdx.retry_after_seconds(resp) is None
    assert cdx.retry_after_seconds(httpx.Response(429, headers={"Retry-After": "0"})) == 0.0
    ratelimit.set_cooldown("archive_org", 30)
    with pytest.raises(ratelimit.RateLimited):
        ratelimit.acquire("archive_org")


def test_homepage_only_restore_needs_review(archive, wb_site, admin_user, settings):
    """Regression: 1 page + all links dead scored exactly 0.8 and passed."""
    settings.WAYBACK_MIN_PAGES = 50
    verify(wb_site, admin_user)
    job, result = run("wayback_restore", wb_site)
    plan = WaybackSnapshotPlan.objects.get(site=wb_site)
    assert result.status == Job.Status.FAILED
    assert plan.review_status == "needs_review"
    assert any("too few pages" in r for r in plan.quality_report["summary"]["review_reasons"])


def test_cdx_uses_prefix_match_paging_and_host_filter(archive, wb_site):
    run("wayback_analyze", wb_site)
    plan = WaybackSnapshotPlan.objects.get(site=wb_site)
    assert plan.cdx_stats["unique_urls"] > 5, "regression: url=<host>/* returned only the homepage"
    cdx_calls = [c for c in archive.calls if "/cdx/" in c and "closest" not in c]
    assert all("matchType=prefix" in c and "page=" not in c for c in cdx_calls)
    assert any("resumeKey=k1" in c for c in cdx_calls), "second chunk fetched via resume key"
    from apps.wayback.services import load_captures

    assert not any("evil" in c.original for c in load_captures(plan))


def test_archive_outage_page_is_retried_not_saved(settings, tmp_path, wb_site, admin_user, monkeypatch):
    """archive.org's 'Temporarily Offline' page (even with HTTP 200) must never end up as site content."""
    import asyncio

    settings.WAYBACK_ROOT = tmp_path / "wayback"
    settings.WAYBACK_MAX_BROKEN_LINKS = 0.6
    real_sleep = asyncio.sleep
    monkeypatch.setattr(asyncio, "sleep", lambda s: real_sleep(0))
    fake = FakeArchive(outage_requests=3)
    cdx.TRANSPORT_OVERRIDE = fake.transport()
    try:
        verify(wb_site, admin_user)
        job, result = run("wayback_restore", wb_site)
    finally:
        cdx.TRANSPORT_OVERRIDE = None
    assert result.status == Job.Status.SUCCEEDED, job.error
    plan = WaybackSnapshotPlan.objects.get(site=wb_site)
    for path in Path(plan.output_dir).rglob("*.html"):
        assert "Temporarily Offline" not in path.read_text(errors="ignore"), path


def _samples(*rows):
    class C:
        def __init__(self, ts):
            self.timestamp = ts

    info = {"lang": "en", "text_len": 900, "parked": False, "spam": []}
    return [(C(ts), {**info, "title": title}) for ts, title in rows]


def test_later_era_after_long_gap_is_cut_off():
    """pandemicflu.gov: the real site lived 2006-2012; in 2025 the domain serves CDC content."""
    from collections import Counter

    samples = _samples(("20250220054840", "Pandemic Flu | CDC"), ("20120412053933", "Home | Flu.gov"),
                       ("20111217154615", "Flu.gov"), ("20081223010025", "PandemicFlu.gov"))  # fmt: skip
    weights = Counter({"2025": 30, "2012": 4000, "2011": 6000, "2008": 9000, "2009": 8000, "2010": 7000})
    chosen, report, _, era_cutoff = choose(samples, weights)
    assert chosen == "20120412053933"
    assert era_cutoff == "20130101000000"  # end of the main era: the gap and the later era are untrusted
    assert "later era" in report[0]["rejected"][0]
    assert not report[1]["rejected"]  # the 2008->2009 rebrand is not a gap


def test_small_recent_era_does_not_win_over_main_site():
    from collections import Counter

    samples = _samples(("20240101000000", "New owner"), ("20230101000000", "New owner"),
                       ("20150101000000", "Original"), ("20140101000000", "Original"))  # fmt: skip
    weights = Counter({"2024": 10, "2023": 10, "2015": 500, "2014": 500})
    assert choose(samples, weights)[0] == "20150101000000"


def test_retired_notice_is_rejected():
    html = "<title>girlshealth.gov</title><body>This website has been retired. Visit womenshealth.gov.</body>"
    assert classify_html(html)["retired"]


def test_sparse_site_with_same_title_stays_one_era():
    """A rarely archived site (gaps > 2 years) that keeps its identity must not lose its newest content."""
    from collections import Counter

    samples = _samples(("20200101000000", "Rose Skin Journal"), ("20160101000000", "Rose Skin Journal — Home"),
                       ("20100101000000", "Rose Skin Journal"))  # fmt: skip
    weights = Counter({"2010": 900, "2016": 50, "2020": 20})
    chosen, _, _, era_cutoff = choose(samples, weights)
    assert chosen == "20200101000000" and era_cutoff == ""


def test_one_slow_file_does_not_stall_the_batch(settings, tmp_path, wb_site, admin_user):
    """archive.org trickling one file must not block the rest: it fails on the deadline and the job goes on."""
    import time

    settings.WAYBACK_ROOT = tmp_path / "wayback"
    settings.WAYBACK_MAX_BROKEN_LINKS = 0.6
    settings.WAYBACK_FILE_DEADLINE = 0.5
    settings.WAYBACK_QUALITY_THRESHOLD = 0.7  # menu.js fails and missing.png was never archived: 2 of 5 resources
    fake = FakeArchive(slow={"js/menu.js": 30})
    cdx.TRANSPORT_OVERRIDE = fake.transport()
    try:
        verify(wb_site, admin_user)
        started = time.monotonic()
        job, result = run("wayback_restore", wb_site)
        elapsed = time.monotonic() - started
    finally:
        cdx.TRANSPORT_OVERRIDE = None
    assert elapsed < 15, f"a 30 s stall must be cut at the deadline (took {elapsed:.1f}s)"
    assert result.status == Job.Status.SUCCEEDED, job.error
    slow = WaybackFile.objects.get(file_id="js/menu.js")
    assert slow.status == "failed" and "no complete response" in slow.error
    assert WaybackFile.objects.filter(status="saved").count() >= 5


def test_progress_is_reported_for_the_ui(archive, wb_site, admin_user):
    from apps.wayback.downloader import Progress, report_progress

    plan = verify(wb_site, admin_user)
    job, result = run("wayback_restore", wb_site)
    plan.refresh_from_db()
    assert result.status == Job.Status.SUCCEEDED, job.error
    assert plan.progress["phase"] == "done" and plan.progress["job"] == job.pk

    WaybackFile.objects.filter(plan=plan, file_id="js/menu.js").update(status="pending")
    p = Progress(total=4, done=2)
    report_progress(plan, p)
    plan.refresh_from_db()
    pr = plan.progress
    assert pr["phase"] == "download" and pr["files_total"] == plan.files.count()
    assert pr["files_done"] == pr["files_total"] - 1 and pr["by_status"]["pending"] == 1
    assert pr["rate_per_min"] > 0 and pr["eta_min"] is not None


def test_old_job_with_a_removed_step_still_runs(archive, wb_site, admin_user):
    from apps.core.models import JobStep

    verify(wb_site, admin_user)
    job = create_job("wayback_restore", wb_site)
    JobStep.objects.filter(job=job).update(order=models.F("order") * 10)
    JobStep.objects.create(job=job, name="rights_gate", order=25)  # a step that no longer exists
    result = run_job(job.pk)
    job.refresh_from_db()
    assert result.status == Job.Status.SUCCEEDED, job.error
    assert job.steps.get(name="rights_gate").status == "skipped"


def test_unreferenced_images_come_back_when_a_page_uses_them(archive, wb_site, admin_user, settings):
    from apps.wayback.downloader import UNREFERENCED, raw_dir, run_download

    plan = verify(wb_site, admin_user)
    run("wayback_restore", wb_site)
    plan.refresh_from_db()
    orphan = plan.files.get(file_id="img/orphan.png")
    assert orphan.status == "skipped" and orphan.error == UNREFERENCED
    page = raw_dir(plan) / "articles" / "spf.html"
    page.write_text(page.read_text() + '<img src="/img/orphan.png">')
    run_download(plan)
    orphan.refresh_from_db()
    assert orphan.status == "saved"
    settings.WAYBACK_ONLY_REFERENCED_IMAGES = False  # switch off: every listed image is downloaded
    assert run_download(plan)["files"]["skipped"] >= 1  # only content-policy skips (media, oversize) remain


def test_earlier_parking_era_is_not_used_to_fill_gaps():
    """pclightning.com: chosen 2016, parked 2006 and 2012 -> files from 2012 and before stay out."""
    from apps.wayback.cdx import Capture
    from apps.wayback.snapshot import composite_file_list, older_era_floor

    report = [
        {"timestamp": "20250713083427", "rejected": ["parking / domain for sale"]},
        {"timestamp": "20160109170341", "rejected": []},
        {"timestamp": "20131219032856", "rejected": ["language pt ≠ baseline en"]},
        {"timestamp": "20121024073124", "rejected": ["parking / domain for sale"]},
        {"timestamp": "20101227221946", "rejected": ["HTTP 503"]},
    ]
    floor = older_era_floor(report, "20160109170341")
    assert floor == "20131219032856" and older_era_floor(report[:2], "20160109170341") == ""
    caps = [
        Capture("20160109170341", "http://x.com/", "200", "text/html"),
        Capture("20060326012447", "http://x.com/get/lightning/home.htm", "200", "text/html"),
        Capture("20150101000000", "http://x.com/about.html", "200", "text/html"),
    ]
    kept = {c.original for c in composite_file_list(caps, "20170101000000", 100, floor=floor)}
    assert kept == {"http://x.com/", "http://x.com/about.html"}


def test_parking_lander_question_is_parking():
    assert classify_html("<title>pclightning.com</title><body>Welcome. Why am I seeing this web site?</body>")["parked"]


def test_redirects_stay_in_the_archive():
    from apps.wayback.downloader import _archive_url

    assert _archive_url("https://web.archive.org/web/2016id_/http://x.test/")
    for url in ("http://web.archive.org/x", "https://archive.org.evil.test/", "https://127.0.0.1/", "file:///etc"):
        assert not _archive_url(url), url
