"""Website Migration, stage 1: the operator's own site by its URL → snapshot → artifact → approval → deploy."""

import httpx
import pytest
from django.contrib.auth import get_user_model
from django.core.exceptions import ValidationError
from rest_framework.test import APIClient

from apps.builder.look import Look
from apps.core import http
from apps.core.jobs import create_job, run_job
from apps.core.models import AuditLog
from apps.migration import build, services, source
from apps.migration.models import MigrationJob, MigrationPage
from apps.sites.models import Site

pytestmark = pytest.mark.django_db
User = get_user_model()

HOME = """<!doctype html><html><head><title>Old Cafe</title><link rel="stylesheet" href="/css/site.css">
<script src="https://www.googletagmanager.com/gtag/js?id=G-1"></script></head><body>
<nav><a href="/about/">About</a> <a href="/menu.html">Menu</a> <a href="https://partner.example/">Partner</a></nav>
<img src="/img/a.jpg" srcset="/img/a.jpg 1x, /img/a@2x.jpg 2x" alt="Coffee">
<form action="/contact" method="post"><input name="q"></form></body></html>"""
ABOUT = '<html><head><title>About</title></head><body><a href="/">Home</a><p>We roast.</p></body></html>'
MENU = '<html><head><title>Menu</title></head><body><a href="/gone/">Old page</a><p>Espresso.</p></body></html>'
POST = (
    "<html><head><title>Post</title></head><body><p>From the sitemap only.</p>"
    '<a href="https://oldcafe.test/about/">About us</a></body></html>'
)
CSS = "body{background:url('../img/bg.png')}"
SITEMAP = (
    "<urlset><url><loc>https://oldcafe.test/blog/post/</loc></url><url><loc>https://evil.test/x/</loc></url></urlset>"
)


def site_of(routes: dict, seen: list | None = None):
    def answer(request: httpx.Request) -> httpx.Response:
        url = str(request.url)
        if seen is not None:
            seen.append(url)
        if url not in routes:
            return httpx.Response(404, text="not found", headers={"content-type": "text/html"})
        code, body, ctype = routes[url]
        if code in (301, 302):
            return httpx.Response(code, headers={"location": body})
        return httpx.Response(code, content=body.encode() if isinstance(body, str) else body,
                              headers={"content-type": ctype})  # fmt: skip

    return httpx.MockTransport(answer)


ROUTES = {
    "https://oldcafe.test/": (200, HOME, "text/html; charset=utf-8"),
    "https://oldcafe.test/about/": (200, ABOUT, "text/html"),
    "https://oldcafe.test/menu.html": (200, MENU, "text/html"),
    "https://oldcafe.test/blog/post/": (200, POST, "text/html"),
    "https://oldcafe.test/sitemap.xml": (200, SITEMAP, "application/xml"),
    "https://oldcafe.test/css/site.css": (200, CSS, "text/css"),
    "https://oldcafe.test/img/a.jpg": (200, b"\xff\xd8jpeg-a", "image/jpeg"),
    "https://oldcafe.test/img/a@2x.jpg": (200, b"\xff\xd8jpeg-a2", "image/jpeg"),
    "https://oldcafe.test/img/bg.png": (200, b"\x89PNG-bg", "image/png"),
}


@pytest.fixture
def live_web(monkeypatch, settings):
    settings.MIGRATION_ROOT = settings.BUILD_ROOT.parent / "migration"
    settings.MIGRATION_REQUESTS_PER_SECOND = 1000
    monkeypatch.setattr(source, "public_host", lambda host: host.endswith(".test"))
    seen = []
    monkeypatch.setattr(http, "TRANSPORT_OVERRIDE", site_of(ROUTES, seen))
    return seen


@pytest.fixture
def admin(db):
    return User.objects.create_user("boss", password="x", is_staff=True, is_superuser=True)


@pytest.fixture
def target(make_site):
    site = make_site("newcafe.test")
    Site.objects.filter(pk=site.pk).update(kind=Site.Kind.MIGRATED)
    site.refresh_from_db()
    return site


def test_a_migration_starts_from_a_plain_public_address_and_who_started_it_is_kept(target, admin, live_web):
    with pytest.raises(ValidationError):
        services.start(target, admin, source_url="https://newcafe.test/")  # its own new domain
    with pytest.raises(ValidationError):
        services.start(target, admin, source_url="ftp://oldcafe.test/")
    job = services.start(target, admin, source_url="https://oldcafe.test/")
    assert job.attested_by == admin and job.attested_at
    log = AuditLog.objects.get(details__action="migration_started")
    assert log.actor == admin and log.details["source_domain"] == "oldcafe.test" and "text" not in log.details


def test_a_site_is_imported_whole_files_and_links_kept_and_the_artifact_is_named_by_its_checksum(
    target, admin, live_web
):
    job = services.start(target, admin, source_url="https://oldcafe.test/")
    job.refresh_from_db()
    assert job.status == MigrationJob.Status.BUILT, job.error
    saved = set(job.pages.filter(status="saved").values_list("path", flat=True))
    assert {"index.html", "about/index.html", "menu.html", "blog/post/index.html"} <= saved, "links and sitemap"
    assert not job.pages.filter(url__contains="evil.test").exists(), "the sitemap's other hosts are not followed"
    assert job.pages.get(url__endswith="/gone/").status == "failed"
    assets = set(job.assets.filter(ok=True).values_list("path", flat=True))
    assert {"css/site.css", "img/a.jpg", "img/a@2x.jpg", "img/bg.png"} <= assets, "srcset and CSS url() too"
    assert job.analysis["forms"] == 1 and "forms (they post to the old server)" in job.analysis["will_not_move"]

    root = build.artifact_dir(job, job.artifact_hash)
    home = (root / "index.html").read_text()
    assert 'href="css/site.css"' in home and "about/" in home and "googletagmanager" not in home
    assert "https://partner.example/" in home, "the owner's outbound links are kept"
    assert (root / "img" / "bg.png").read_bytes() == b"\x89PNG-bg" and (
        root / Look.for_site(target).sitemap_path
    ).exists()
    assert build.manifest_of(root)[1] == job.artifact_hash


def test_import_again_reuses_the_snapshot_and_builds_the_same_artifact(target, admin, live_web):
    job = services.start(target, admin, source_url="https://oldcafe.test/")
    job.refresh_from_db()
    first, fetched = job.artifact_hash, len(live_web)
    run_job(create_job(services.IMPORT, target, user=admin).pk)
    job.refresh_from_db()
    assert job.artifact_hash == first, "the same snapshot and rules: the same artifact"
    assert len(live_web) - fetched <= 1 + len(ROUTES), "pages are not fetched again (only files not saved yet)"


def test_selected_pages_scan_first_and_only_those_go_into_the_site(target, admin, live_web):
    job = services.start(target, admin, source_url="https://oldcafe.test/", mode="selected")
    job.refresh_from_db()
    assert job.status == MigrationJob.Status.DRAFT and not job.artifact_hash, "scanned: the operator picks"
    menu = job.pages.get(path="menu.html")
    services.select(job, [menu.pk], False)
    services.run(job, admin, services.IMPORT)
    job.refresh_from_db()
    root = build.artifact_dir(job, job.artifact_hash)
    assert (root / "index.html").exists() and not (root / "menu.html").exists()


def test_the_crawler_stays_on_the_public_internet_and_never_works_around_a_refusal(
    target, admin, monkeypatch, settings
):
    settings.MIGRATION_ROOT = settings.BUILD_ROOT.parent / "migration"
    monkeypatch.setattr(http, "TRANSPORT_OVERRIDE", site_of({
        "https://oldcafe.test/": (302, "http://127.0.0.1:8000/admin/", ""),
    }))  # fmt: skip
    monkeypatch.setattr(source, "public_host", lambda host: host.endswith(".test"))
    job = services.start(target, admin, source_url="https://oldcafe.test/")
    job.refresh_from_db()
    assert job.status == MigrationJob.Status.FAILED and "not on the public internet" in job.error

    monkeypatch.setattr(http, "TRANSPORT_OVERRIDE", site_of({"https://oldcafe.test/": (403, "no", "text/html")}))
    job = services.start(target, admin, source_url="https://oldcafe.test/")
    job.refresh_from_db()
    assert "not worked around" in job.error


def test_limits_on_pages_and_bytes(target, admin, live_web, settings):
    job = services.start(target, admin, source_url="https://oldcafe.test/", max_pages=2)
    assert job.pages.count() <= 2
    settings.MIGRATION_MAX_BYTES = 10
    job = services.start(target, admin, source_url="https://oldcafe.test/")
    job.refresh_from_db()
    assert "download limit" in job.error


def test_approval_is_an_admins_incomplete_only_on_purpose_and_the_deploy_takes_exactly_that_build(
    target, admin, live_web, make_site
):
    from apps.builder.static_builder import build_migrated

    operator = User.objects.create_user("op", password="x", is_staff=True)
    job = services.start(target, admin, source_url="https://oldcafe.test/")
    api = APIClient()
    api.force_authenticate(operator)
    assert api.post(f"/api/sites/{target.pk}/migration/approve/", {}, format="json").status_code == 403
    api.force_authenticate(admin)
    r = api.post(f"/api/sites/{target.pk}/migration/approve/", {}, format="json")
    assert r.status_code == 400 and "failed" in str(r.json()), "a page failed (/gone/): not by default"
    r = api.post(f"/api/sites/{target.pk}/migration/approve/", {"accept_incomplete": True}, format="json")
    assert r.json()["approved_hash"] == r.json()["artifact_hash"]
    assert api.get(r.json()["preview"] + "about/").status_code == 200, "the preview is the artifact"

    job.refresh_from_db()
    out = build_migrated(target)
    assert (out.path / "about" / "index.html").read_text() == (
        build.artifact_dir(job, job.approved_hash) / "about" / "index.html"
    ).read_text()
    (build.artifact_dir(job, job.approved_hash) / "index.html").write_text("tampered")
    with pytest.raises(ValueError, match="changed on disk"):
        build_migrated(target)


def test_a_migrated_site_launches_through_the_usual_pipeline_and_its_pages_are_editable(target, admin, live_web):
    from apps.api.serializers import has_content
    from apps.cms.sources import source_for

    job = services.start(target, admin, source_url="https://oldcafe.test/")
    assert not has_content(Site.objects.get(pk=target.pk)), "nothing approved: no Content button"
    services.approve(MigrationJob.objects.get(pk=job.pk), admin, accept_incomplete=True)
    assert has_content(Site.objects.get(pk=target.pk)), "the Sites tab shows its Content button"
    result = run_job(create_job("launch_site", target, user=admin).pk)
    assert result.status == "succeeded", result.error
    target.refresh_from_db()
    assert target.status == Site.Status.LIVE
    content = source_for(target)
    assert type(content).__name__ == "MigratedSource"
    assert content.root == build.artifact_dir(job, MigrationJob.objects.get(pk=job.pk).approved_hash)


def test_the_migration_tab_answers_on_the_users_own_sites(target, admin, live_web):
    api = APIClient()
    api.force_authenticate(admin)
    assert api.get(f"/api/sites/{target.pk}/migration/").json() == {"migration": None, "renderer": False}
    r = api.post(f"/api/sites/{target.pk}/migration/start/", {"source_url": "https://oldcafe.test/"}, format="json")
    assert r.status_code == 201 and r.json()["status"] == "built"
    pages = api.get(f"/api/sites/{target.pk}/migration/pages/?status=saved").json()
    assert pages["count"] >= 4
    r = api.post(f"/api/sites/{target.pk}/migration/select/", {"all": True, "selected": False}, format="json")
    assert r.json()["changed"] >= 4 and not MigrationPage.objects.filter(selected=True, status="saved").exists()


# --- stage 2: replacement rules and brand profiles ----------------------------------------------------------
from apps.migration.rules import RuleError, RuleSet, Spec, check  # noqa: E402
from apps.migration.transform import transform_page  # noqa: E402

PAGE = """<html><head><title>Old Cafe &amp; Bar</title><meta name="description" content="Old Cafe in Kyiv">
<script type="application/ld+json">{"@type":"Organization","name":"Old Cafe","url":"https://oldcafe.test/"}</script>
<style>.old-cafe{color:red}</style><script>var name = "Old Cafe";</script></head>
<body><nav><a href="https://www.oldcafe.test/menu/">OLD CAFE menu</a></nav><main><h1>Old Cafe</h1>
<p class="old-cafe">Old   Cafe roasts. Oldcafe is a word. <code>Old Cafe</code></p></main>
<footer>Write to <a href="mailto:hi@oldcafe.test?subject=x">hi@oldcafe.test</a>,
call <a href="tel:+380441234567">+38 (044) 123-45-67</a></footer>
</body></html>"""


def test_rules_change_text_attributes_metadata_and_links_and_nothing_else():
    rules = RuleSet.of(
        [
            Spec("hi@oldcafe.test", "hello@new.test", kind="email"),
            Spec("+380441234567", "+380500000000", kind="phone"),
            Spec("oldcafe.test", "new.test", kind="domain"),
            Spec("Old Cafe", "New Cafe"),
        ]
    )
    r = transform_page(PAGE, rules, record=True)
    out = r.html
    assert "<title>New Cafe &amp; Bar</title>" in out and 'content="New Cafe in Kyiv"' in out
    assert '"name":"New Cafe","url":"https://new.test/"' in out, "JSON-LD, in its own compact layout"
    assert 'href="https://new.test/menu/">NEW CAFE menu' in out, "the case kept, the host replaced"
    assert "New Cafe roasts" in out and "Oldcafe is a word" in out, "a phrase across spaces, not inside a word"
    assert ".old-cafe{color:red}" in out and 'var name = "Old Cafe";' in out and "<code>Old Cafe</code>" in out
    assert 'class="old-cafe"' in out, "markup untouched"
    assert 'mailto:hello@new.test?subject=x">hello@new.test' in out and 'href="tel:+380500000000"' in out
    unchanged = [
        line for line in PAGE.splitlines() if "Old" not in line and "oldcafe" not in line and "+38" not in line
    ]
    assert all(line in out for line in unchanged), "every line no rule touched is byte for byte the same"
    assert r.hits["rule:0:text:Old Cafe"] >= 5 and {c[0] for c in r.changes} >= {"metadata", "main", "navigation"}


def test_match_types_and_scopes():
    page = (
        "<html><head><title>Cat</title></head><body><nav>Cat</nav><h1>cat</h1><p>Cat Catalog CAT</p>"
        "<footer>Cat</footer></body></html>"
    )

    def run(**kw):
        return transform_page(page, RuleSet.of([Spec("Cat", "Dog", **kw)])).html

    assert run(match="exact").count("Dog") == 5 and "Dogalog" in run(match="exact"), "a substring, its case"
    assert "Dog Catalog CAT" in run(match="word"), "a whole word, its case"
    assert run(match="ci").count("Dog") + run(match="ci").count("DOG") == 7
    headings = run(match="phrase", scope="headings")
    assert "<h1>Dog</h1>" in headings and "<nav>Cat</nav>" in headings and "<title>Cat</title>" in headings
    assert "<title>Dog</title>" in run(match="phrase", scope="metadata") and "<footer>Dog</footer>" in run(
        match="phrase", scope="contact"
    )
    assert transform_page(page, RuleSet.of([Spec("Cat", "Dog", pages=(7,))]).for_page(8)).html == page, "other pages"


def test_a_rule_is_checked_before_it_is_kept():
    with pytest.raises(RuleError, match="Advanced"):
        check(Spec(r"Old\s+Cafe", "x", match="regex"))
    with pytest.raises(RuleError, match="forever"):
        check(Spec(r"(a+)+b", "x", match="regex"), advanced=True)
    check(Spec(r"Old\s+(Cafe)", r"New \1", match="regex"), advanced=True)
    for bad in (
        Spec("", "x"),
        Spec("12", "3", kind="phone"),
        Spec("no-at", "x", kind="email"),
        Spec("a/b", "c", kind="domain"),
    ):
        with pytest.raises(RuleError):
            check(bad)


@pytest.fixture
def imported(target, admin, live_web):
    return services.start(target, admin, source_url="https://oldcafe.test/")


def test_a_brand_profile_and_rules_go_into_the_build_counted_first_and_the_snapshot_stays(imported, admin):
    from apps.migration.models import BrandReplacementProfile

    job = imported
    before = (source.snapshot_dir(job) / "index.html").read_bytes()
    job.profile = BrandReplacementProfile.objects.create(
        name="New", old_brand="Old Cafe", new_brand="New Cafe", old_domain="oldcafe.test", new_domain="newcafe.test"
    )
    job.save()
    services.save_rule(job, {"find": "We roast", "replace": "We brew"}, admin)
    dry = services.dry_run(job)
    assert {r["find"]: r["hits"] for r in dry["rules"]}["Old Cafe"] >= 1 and dry["pages_changed"] >= 2
    assert not dry["leftovers"], "nothing of the old brand would be left"
    diff = services.diff(job, job.pages.get(path="about/index.html"))
    assert {"region": "main", "before": "We roast.", "after": "We brew."} in diff

    services.run(job, admin, services.IMPORT)
    job.refresh_from_db()
    root = build.artifact_dir(job, job.artifact_hash)
    assert (
        "<title>New Cafe</title>" in (root / "index.html").read_text()
        and "We brew" in (root / "about" / "index.html").read_text()
    )
    post = (root / "blog" / "post" / "index.html").read_text()
    assert 'href="../../about/"' in post and "https://newcafe.test/about/" not in post, "its own link stays inside"
    assert job.rules_hash and job.report["transform"]["pages_changed"] >= 2
    assert (source.snapshot_dir(job) / "index.html").read_bytes() == before, "the snapshot is never written"
    first = job.artifact_hash
    services.run(job, admin, services.IMPORT)
    job.refresh_from_db()
    assert job.artifact_hash == first, "the same rules: the same artifact (from the page cache)"
    services.save_rule(job, {"find": "Espresso", "replace": "Ristretto"}, admin)
    services.run(job, admin, services.IMPORT)
    job.refresh_from_db()
    assert job.artifact_hash != first


def test_hundreds_of_rules_go_in_at_once_and_none_if_one_is_wrong(imported, admin):
    api = APIClient()
    api.force_authenticate(admin)
    url = f"/api/sites/{imported.site_id}/migration/rules/bulk/"
    rows = [{"find": f"word{i}", "replace": f"term{i}", "priority": i} for i in range(300)]
    assert api.post(url, {"rules": rows}, format="json").json() == {"created": 300, "total": 300}
    bad = rows[:2] + [{"find": "(a+)+", "replace": "x", "match": "regex"}]
    r = api.post(url, {"rules": bad, "replace": True}, format="json")
    assert r.status_code == 400 and "3" in r.json()["errors"] and imported.rules.count() == 300, "all or none"


def test_branded_images_and_old_values_left_are_reported(imported, admin, live_web):
    from apps.migration.models import BrandReplacementProfile
    from apps.migration.transform import brand_images, leftovers

    page = '<img src="/img/old-cafe-logo.png"><img src="/x.jpg" alt="Old Cafe sign"><img src="/y.jpg">'
    assert brand_images(page, ["Old Cafe"]) == ["/img/old-cafe-logo.png", "/x.jpg"]
    assert leftovers("<p>OLD cafe and oldcafe.test</p>", ["Old Cafe", "oldcafe.test", "x@y"]) == {
        "Old Cafe": 1,
        "oldcafe.test": 1,
    }
    imported.profile = BrandReplacementProfile.objects.create(name="Half", old_brand="Old Cafe", new_brand="",
                                                              old_domain="partner.example")  # fmt: skip
    imported.save()
    assert services.dry_run(imported)["leftovers"]["Old Cafe"] >= 1, "a profile without the new name leaves it"


def test_profiles_are_seen_within_projects(admin, db):
    from apps.migration.models import BrandReplacementProfile
    from apps.projects.models import Project

    alice = User.objects.create_user("alice", password="x", is_staff=True)
    bob = User.objects.create_user("bob", password="x", is_staff=True)
    mine = Project.objects.create(name="A", owner=alice)
    BrandReplacementProfile.objects.create(name="Bob's", project=Project.objects.create(name="B", owner=bob))
    api = APIClient()
    api.force_authenticate(alice)
    assert api.post("/api/migration/profiles/", {"name": "No project"}, format="json").status_code == 400
    assert api.post("/api/migration/profiles/", {"name": "Mine", "project": mine.pk}, format="json").status_code == 201
    assert [p["name"] for p in api.get("/api/migration/profiles/").json()] == ["Mine"]


# --- stage 3: translation ------------------------------------------------------------------------------------
def test_a_block_is_translated_whole_with_its_markup_as_placeholders_and_rebuilt_exactly():
    from apps.migration.segments import apply_translations, page_segments

    src = ('<html><head><title>Old Cafe</title><meta name="description" content="Best coffee">'
           '<script type="application/ld+json">{"@type":"Cafe","name":"Old Cafe","url":"https://oldcafe.test/"}</script>'
           '</head><body><p>Read <a href="/m" title="The menu">our <b>menu</b></a> today!<br>Open 9-5.</p>'
           '<img src="x.png" alt="A cup"><p translate="no">Brand</p><script>var t="Do not";</script>'
           "<pre>code here</pre></body></html>")  # fmt: skip
    segs = page_segments(src)
    assert "Read <1>our <2>menu</2></1> today!<3/>Open 9-5." in segs
    assert {"Old Cafe", "Best coffee", "The menu", "A cup"} <= set(segs)
    assert not {"Brand", "Do not", "code here"} & set(" ".join(segs).split(" ")), "no-translate, scripts, code"
    tr = {
        "Read <1>our <2>menu</2></1> today!<3/>Open 9-5.": "Heute <1>unsere <2>Karte</2></1> lesen!<3/>9-17 Uhr.",
        "Old Cafe": "Altes Café", "Best coffee": "Bester Kaffee", "The menu": "Die Karte", "A cup": "Eine Tasse",
    }  # fmt: skip
    out, done, missing = apply_translations(src, tr, lang="de")
    assert '<html lang="de">' in out and "<title>Altes Café</title>" in out and 'content="Bester Kaffee"' in out
    assert '<p>Heute <a href="/m" title="Die Karte">unsere <b>Karte</b></a> lesen!<br>9-17 Uhr.</p>' in out
    assert 'alt="Eine Tasse"' in out and '"name":"Altes Café"' in out and '"url":"https://oldcafe.test/"' in out
    assert '<p translate="no">Brand</p>' in out and 'var t="Do not"' in out and not missing and done == 5

    broken = {**tr, "Read <1>our <2>menu</2></1> today!<3/>Open 9-5.": "Heute <1>unsere Karte</1> lesen!"}
    out, _, missing = apply_translations(src, broken)
    assert "Read <a" in out and missing == ["Read <1>our <2>menu</2></1> today!<3/>Open 9-5."], "a lost tag: kept"


def test_the_site_is_translated_once_into_the_memory_and_the_build_replaces_the_original(imported, admin, fake_claude):
    from apps.migration.models import TranslationMemory

    job = imported
    with pytest.raises(ValidationError):
        services.save_translation(job, {"translate": True, "target_langs": ["de", "fr"]})  # replace: one language
    job.refresh_from_db()
    services.save_translation(job, {"translate": True, "target_langs": ["de"], "source_lang": "en",
                                    "glossary": [{"term": "Old Cafe"}]})  # fmt: skip
    from apps.migration import translate

    estimate = translate.estimate(job)
    assert estimate["langs"]["de"]["to_translate"] > 0 and not estimate["problems"]
    services.translate(job, admin)
    job.refresh_from_db()
    assert job.status == MigrationJob.Status.BUILT, job.error
    calls = len(fake_claude.calls)
    assert calls >= 1 and "Old Cafe (keep as it is)" in fake_claude.calls[0].prompt
    root = build.artifact_dir(job, job.artifact_hash)
    about = (root / "about" / "index.html").read_text()
    assert '<html lang="de">' in about and "<p>[de] We roast.</p>" in about and "<title>[de] About</title>" in about
    assert job.translation["langs"]["de"]["failed"] == 0 and job.report["transform"]["languages"]["de"]["translated"]
    from apps.core.models import Job

    log = Job.objects.filter(job_type=services.TRANSLATE).latest("created_at").log
    assert "[translate] de: " in log and " to translate in " in log and "batch 1/" in log, "progress as it goes"
    after = translate.estimate(job)["langs"]["de"]
    assert TranslationMemory.objects.filter(target_lang="de").count() == after["segments"]
    assert after["to_translate"] == 0, "all in the memory now"

    first = job.artifact_hash
    services.translate(job, admin)
    job.refresh_from_db()
    assert len(fake_claude.calls) == calls and job.artifact_hash == first, "nothing paid twice, the same artifact"

    page = job.pages.get(path="about/index.html")
    with pytest.raises(ValidationError):
        services.correct_translation(job, page, "de", "<1>Home</1>", "Start", admin)  # its tag lost
    services.correct_translation(job, page, "de", "We roast.", "Wir rösten.", admin)
    services.run(job, admin, services.IMPORT)
    job.refresh_from_db()
    assert "<p>Wir rösten.</p>" in (build.artifact_dir(job, job.artifact_hash) / "about" / "index.html").read_text()
    assert len(fake_claude.calls) == calls, "a correction is not sent to Claude"


def test_added_languages_live_under_their_folder_linked_to_each_other_with_hreflang(imported, admin, fake_claude):
    job = imported
    services.save_translation(job, {"translate": True, "target_langs": ["de", "pt-BR"], "translate_mode": "add",
                                    "source_lang": "en"})  # fmt: skip
    services.translate(job, admin)
    job.refresh_from_db()
    assert job.status == MigrationJob.Status.BUILT, job.error
    root = build.artifact_dir(job, job.artifact_hash)
    home, de_home = (root / "index.html").read_text(), (root / "de" / "index.html").read_text()
    de_about = (root / "de" / "about" / "index.html").read_text()
    assert "<p>We roast.</p>" in (root / "about" / "index.html").read_text(), "the original stays"
    assert "[de] We roast." in de_about and '<html lang="de">' in de_about
    assert (root / "pt-br" / "about" / "index.html").exists()
    assert 'hreflang="de" href="https://newcafe.test/de/about/"' in de_about
    assert 'hreflang="x-default" href="https://newcafe.test/about/"' in de_about
    assert 'hreflang="pt-BR"' in home and "pbnify-lang" in home
    assert 'href="about/"' in de_home, "a copy links to the copy's pages"
    assert 'href="../css/site.css"' in de_home and 'src="../img/a.jpg"' in de_home, "and to the original's files"
    assert job.report["transform"]["languages"]["en"]["pages"] == job.report["pages"]


def test_the_budget_is_checked_before_anything_is_sent(imported, admin, fake_claude, monkeypatch):
    from decimal import Decimal

    from apps.migration import translate

    job = imported
    services.save_translation(job, {"translate": True, "target_langs": ["de"], "source_lang": "en"})
    monkeypatch.setattr(translate, "claude_quota", lambda: Decimal("0"))
    with pytest.raises(ValidationError):
        services.translate(job, admin)
    assert not fake_claude.calls


# --- stage 3b: translated addresses, AI Rewrite ----------------------------------------------------------------
def test_translated_addresses_move_the_pages_and_a_301_waits_on_the_new_domain_only(imported, admin, fake_claude):
    from apps.redirects.models import RedirectRule

    job = imported
    services.save_translation(job, {"translate": True, "target_langs": ["de"], "source_lang": "en",
                                    "translate_slugs": True})  # fmt: skip
    services.translate(job, admin)
    job.refresh_from_db()
    assert job.status == MigrationJob.Status.BUILT, job.error
    root = build.artifact_dir(job, job.artifact_hash)
    assert (root / "de-about" / "index.html").exists() and not (root / "about" / "index.html").exists()
    assert (root / "de-blog" / "de-post" / "index.html").exists()
    assert 'href="de-about/"' in (root / "index.html").read_text(), "links follow the pages"
    moved = {r["from"]: r["to"] for r in job.report["url_map"] if r["moved"]}
    assert moved["https://oldcafe.test/about/"] == "https://newcafe.test/de-about/"
    assert not RedirectRule.objects.filter(site=job.site).exists(), "nothing before the approval"

    services.approve(job, admin, accept_incomplete=True)
    rules = {(r.source_host, r.source_path): r for r in RedirectRule.objects.filter(site=job.site)}
    rule = rules[("", "/about/")]
    assert rule.destination_url == "/de-about/" and rule.status_code == 301 and rule.state == "draft"
    assert rule.origin == "migration" and all(host == "" for host, _ in rules), "the new domain's own, never the old"


def test_a_block_is_rewritten_by_claude_proposed_and_applied_only_once_accepted(imported, admin, fake_claude):
    from apps.migration.models import BlockRewrite

    job = imported
    page = job.pages.get(path="about/index.html")
    with pytest.raises(ValidationError):
        services.request_rewrite(job, page, "", "Not on the page", "Shorter", admin)
    with pytest.raises(ValidationError):
        services.request_rewrite(job, page, "", "We roast.", "", admin)
    r = services.request_rewrite(job, page, "", "We roast.", "Say it warmer", admin)
    assert (r.status, r.target) == (BlockRewrite.Status.PROPOSED, "We roast. (rewritten)")
    assert "Say it warmer" in fake_claude.calls[-1].prompt

    services.run(job, admin, services.IMPORT)
    job.refresh_from_db()
    about = build.artifact_dir(job, job.artifact_hash) / "about" / "index.html"
    assert "<p>We roast.</p>" in about.read_text(), "a proposal is not applied"
    services.review_rewrite(r, "accepted", admin)
    services.run(job, admin, services.IMPORT)
    job.refresh_from_db()
    about = build.artifact_dir(job, job.artifact_hash) / "about" / "index.html"
    assert "<p>We roast. (rewritten)</p>" in about.read_text()

    c = APIClient()
    c.force_login(admin)
    data = c.get(f"/api/sites/{job.site_id}/migration/blocks/{page.pk}/").json()
    assert {"text": "We roast.", "rewrites": [data["blocks"][1]["rewrites"][0]]} in data["blocks"]
    assert data["blocks"][1]["rewrites"][0]["status"] == "accepted" and not data["stale"]


# --- trackers, other sites' scripts, no JavaScript at all ---------------------------------------------------
TRACKED = """<!doctype html><html><head><title>T</title>
<script async src="https://www.googletagmanager.com/gtag/js?id=G-ABC123"></script>
<script>window.dataLayer=window.dataLayer||[];function gtag(){dataLayer.push(arguments)}
gtag('config','G-ABC123');</script>
<script>!function(f,b,e,v){var t=b.createElement(e);t.src=v}(window,document,'script','https://connect.facebook.net/x.js');
fbq('init','1');</script>
<script>(function(m,e,t,r,i){m[i]=function(){}})(window,document,"script","https://mc.yandex.ru/metrika/tag.js","ym");
ym(12345,"init",{});</script>
<script src="https://widgets.somevendor.io/chat.js"></script>
<script src="/js/own.js"></script><script src="/js/track.js"></script><script>console.log('own inline')</script>
<link rel="stylesheet" href="https://fonts.someother.com/font.css"><meta name="google-site-verification" content="abc">
</head><body><h1 onclick="menu()">Hello</h1>
<noscript><img height="1" width="1" src="https://www.facebook.com/tr?id=1&ev=PageView"></noscript>
<iframe src="https://www.youtube.com/embed/xyz"></iframe><img src="https://ads.network.example/banner.png">
<a href="https://partner.example/" onclick="gtag('event','click')">Partner</a></body></html>"""


@pytest.fixture
def tracked_site(live_web, monkeypatch):
    monkeypatch.setitem(ROUTES, "https://oldcafe.test/", (200, TRACKED, "text/html"))
    monkeypatch.setitem(ROUTES, "https://oldcafe.test/js/own.js", (200, "document.title='x'", "text/javascript"))
    monkeypatch.setitem(ROUTES, "https://oldcafe.test/js/track.js", (200, "gtag('config','G-1')", "text/javascript"))


def test_analytics_and_other_sites_scripts_never_reach_the_new_site(target, admin, tracked_site):
    job = services.start(target, admin, source_url="https://oldcafe.test/")
    job.refresh_from_db()
    root = build.artifact_dir(job, job.artifact_hash)
    home = (root / "index.html").read_text()
    for gone in ("googletagmanager", "gtag(", "facebook", "fbq", "yandex", "ym(", "somevendor", "someother",
                 "youtube", "ads.network", "google-site-verification", "<iframe", "<noscript"):  # fmt: skip
        assert gone not in home, gone
    assert "own inline" in home and 'src="js/own.js"' in home and 'onclick="menu()"' in home, "the site's own code"
    assert "https://partner.example/" in home, "the owner's links stay, their tracking does not"
    assert "gtag" not in (root / "js/track.js").read_text() and (root / "js/own.js").read_text() == "document.title='x'"
    cleanup = job.report["cleanup"]
    assert cleanup["trackers_removed"] >= 4 and cleanup["dead_scripts_removed"] >= 1


def test_no_javascript_at_all_removes_the_sites_own_and_forbids_scripts_when_served(target, admin, tracked_site):
    from apps.deploy.caddy import CSP_LEGACY, CSP_NO_SCRIPTS, csp
    from apps.deploy.services import site_web_config

    class Deployer:
        def render_web(self, domain, **kw):
            return kw

    job = services.start(target, admin, source_url="https://oldcafe.test/")
    target.refresh_from_db()
    kw = site_web_config(target, Deployer(), access=object(), redirects="")
    assert (kw["legacy"], kw["scripts"]) == (True, True), "a migrated site keeps its inline code: not the AI policy"
    assert csp("legacy") == CSP_LEGACY

    api = APIClient()
    api.force_authenticate(admin)
    assert api.patch(f"/api/sites/{target.pk}/migration/settings/", {"strip_scripts": True}, format="json").json()[
        "strip_scripts"
    ]
    services.run(job, admin, services.IMPORT)
    job.refresh_from_db()
    root = build.artifact_dir(job, job.artifact_hash)
    home = (root / "index.html").read_text()
    assert "<script" not in home and "onclick" not in home and not (root / "js/own.js").exists()
    assert "Hello" in home and "https://partner.example/" in home
    target.refresh_from_db()
    kw = site_web_config(target, Deployer(), access=object(), redirects="")
    assert (kw["legacy"], kw["scripts"]) == (True, False) and "script-src 'none'" in CSP_NO_SCRIPTS


def test_launch_says_at_once_that_the_build_waits_for_approval(target, admin, live_web, fakes):
    from apps.core.models import Job
    from apps.infra.models import Server

    api = APIClient()
    api.force_authenticate(admin)
    assert "no build yet" in api.get(f"/api/sites/{target.pk}/").json()["launch_blocker"]
    services.start(target, admin, source_url="https://oldcafe.test/")
    assert "not approved" in api.get(f"/api/sites/{target.pk}/").json()["launch_blocker"]
    r = api.post("/api/sites/launch/", {"ids": [target.pk]}, format="json")
    assert r.status_code == 400 and "not approved" in r.json()["detail"] and "newcafe.test" in r.json()["detail"]
    assert not Job.objects.filter(job_type="launch_site").exists(), "no job made only to fail"
    target.server = Server.objects.create(provider=fakes["hosting"], name="n1", ipv4="203.0.113.7", status="active")
    target.save(update_fields=["server"])
    assert "not approved" in api.get(f"/api/sites/{target.pk}/").json()["build_blocker"]
    r = api.post("/api/sites/redeploy/", {"ids": [target.pk]}, format="json")
    assert r.status_code == 400 and "not approved" in r.json()["detail"], "Rebuild & redeploy waits as well"
    services.approve(target.migration, admin, accept_incomplete=True)
    detail = api.get(f"/api/sites/{target.pk}/").json()
    assert detail["launch_blocker"] is None and detail["build_blocker"] is None


def test_an_svg_drawn_in_css_keeps_its_own_references(target, admin, live_web, monkeypatch):
    # an icon drawn in a data: URI refers to its own filter as url(%23a): neither a file nor the end of the url()
    icon = (
        "url(\"data:image/svg+xml;charset=utf-8,%3Csvg width='36' xmlns='http://www.w3.org/2000/svg'%3E"
        "%3Cg filter='url(%23a)'%3E%3Cpath d='M0 0h1'/%3E%3C/g%3E%3C/svg%3E\")"
    )
    style = (
        f"<style>.faq{{background:{icon} no-repeat}} .x{{mask:url(%23b)}} .bg{{background:url('/img/bg.png')}}</style>"
    )
    page = f"<html><head><title>Icons</title>{style}</head><body><p>Hi</p></body></html>"
    monkeypatch.setitem(ROUTES, "https://oldcafe.test/", (200, page, "text/html"))
    job = services.start(target, admin, source_url="https://oldcafe.test/")
    job.refresh_from_db()
    home = (build.artifact_dir(job, job.artifact_hash) / "index.html").read_text()
    assert icon in home and "url(%23b)" in home, "the icon and the fragment reference as they were"
    assert 'url("img/bg.png")' in home, "a real file is still rewritten"
    assert not [m for m in job.report["cleanup"]["missing_assets"] if "#" in m]
