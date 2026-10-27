"""The Content editor: one editor for restored and AI pages, and no trace of it on a published site."""

import re
from decimal import Decimal

import pytest
from django.contrib.auth.models import Permission, User
from rest_framework.test import APIClient

from apps.aigen import services as aigen
from apps.aigen.providers import FakeProvider
from apps.builder.sanitize import AI_BODY, PAGE, clean
from apps.cms import blocks
from apps.cms.html import merge, normalize
from apps.cms.models import ContentPage
from apps.core.jobs import create_job, run_job
from apps.core.models import Job
from apps.domains.models import Domain
from apps.projects.models import Project
from apps.sites.models import Site
from apps.wayback.models import WaybackSnapshotPlan

pytestmark = pytest.mark.django_db

# Anything that would tell a reader the page went through this platform or this editor.
FOOTPRINTS = re.compile(r"pbnify|data-block|data-lp|prosemirror|tiptap|contenteditable|min-width:\s*\d+px", re.I)

HOME = """<!DOCTYPE html>
<html lang='en'>
<head>
<meta charset="utf-8">
<title>Glow Notes &amp; more</title>
<meta name='description' content='Old description'>
<link rel="stylesheet" href="style.css">
</head>
<body>
<header class="top"><nav><a href="/">Home</a> <a href="/about/">About</a></nav></header>
<main id="content">
  <h1 class='entry-title'>Glow Notes</h1>
  <p class=lead>Skin care that&nbsp;works,  since 2009.</p>

  <p>Second paragraph <a href="/about/" onclick="track()">about us</a>.</p>
  <ul><li>Serums</li><li>Creams</li></ul>
  <script>legacy()</script>
</main>
<footer><p>&copy; 2012 Glow</p></footer>
</body>
</html>
"""

ABOUT = """<html><head><title>About</title></head><body><article><h1>About</h1><p>We are a small team.</p>
<p>Write to us.</p></article></body></html>"""


def api(user):
    c = APIClient()
    c.force_authenticate(user)
    return c


@pytest.fixture
def admin():
    return User.objects.create_superuser("root", password="x")


@pytest.fixture
def operator(admin):
    return User.objects.create_user("olga", password="x", is_staff=True)


@pytest.fixture
def restored(settings, tmp_path, fakes, operator):
    """A restored site in Olga's project: two pages and a stylesheet, quality approved."""
    settings.WAYBACK_ROOT = tmp_path / "wayback"
    project = Project.objects.create(name="Olga's", owner=operator)
    domain = Domain.objects.create(name="glow.test", registrar=fakes["registrar"], source=Domain.Source.OWNED,
                                   project=project)  # fmt: skip
    site = Site.objects.create(domain=domain, kind=Site.Kind.WAYBACK)
    plan = WaybackSnapshotPlan.objects.create(site=site, source_host="glow.test", output_dir="restored",
                                              review_status=WaybackSnapshotPlan.Review.PASSED)  # fmt: skip
    out = plan.output_path
    (out / "about").mkdir(parents=True)
    (out / "index.html").write_text(HOME)
    (out / "about" / "index.html").write_text(ABOUT)
    (out / "style.css").write_text("body{color:#222}")
    (out / "robots.txt").write_text("User-agent: *\n")
    return site


def launch(site):
    job = create_job("launch_site", site)
    assert run_job(job.pk).status == Job.Status.SUCCEEDED, Job.objects.get(pk=job.pk).error
    site.refresh_from_db()


def node_file(settings, site, rel="index.html"):
    return (settings.LOCAL_DEPLOY_ROOT / site.server.name / "sites" / site.domain.name / "current" / rel).read_text()


def page_url(site, path="/"):
    return f"/api/sites/{site.pk}/content/page/?path={path}"


# --- the HTML ------------------------------------------------------------------------------------------------


def test_editor_html_loses_the_editors_marks():
    sent = ('<p class="ProseMirror-trailingBreak lead">A</p><ul><li><p>one</p></li><li><p>two</p></li></ul>'
            '<table style="min-width: 50px"><colgroup><col></colgroup><tbody><tr><td><p>x</p></td></tr></tbody></table>'
            '<p></p><p><a href="javascript:alert(1)">bad</a> <img src="x.png" onerror="y()"></p>')  # fmt: skip
    out = normalize(sent, PAGE)
    assert out == ('<p class="lead">A</p><ul><li>one</li><li>two</li></ul><table><tbody><tr><td>x</td></tr></tbody>'
                   '</table><p><a>bad</a> <img src="x.png"></p>')  # fmt: skip
    assert clean('<p data-block="faq">x</p><section data-block="faq"></section>', AI_BODY) == (
        '<p>x</p><section data-block="faq"></section>'
    )


def test_merge_keeps_every_unchanged_block_byte_for_byte():
    original = (
        '\n  <h1 class=\'t\'>Title</h1>\n  <p>One&nbsp;two <a href="/a" onclick="x()">a</a></p>\n\n  <p>Old</p>\n'
    )
    edited = normalize('<h1 class="t">Title</h1><p>One two <a href="/a">a</a></p><p>New <em>text</em></p>', PAGE)
    out = merge(original, edited, PAGE)
    kept = '\n  <h1 class=\'t\'>Title</h1>\n  <p>One&nbsp;two <a href="/a" onclick="x()">a</a></p>'
    assert out == kept + "\n\n  <p>New <em>text</em></p>\n", "the new block takes the place (and spacing) of the old"
    assert merge(original, normalize(original, PAGE), PAGE) == original, "nothing changed: the bytes as they were"


def test_ai_blocks_round_trip_through_the_editor():
    content = [
        {"type": "heading", "level": 2, "text": "Why & how"},
        {"type": "paragraph", "text": "Plain."},
        {"type": "list", "text": "", "items": ["a", "b"]},
        {"type": "faq", "text": "FAQ", "qa": [{"q": "Q?", "a": "A."}]},
        {"type": "callout", "text": "Note"},
        {"type": "quote", "text": "Said"},
        {"type": "cta", "text": "Go", "href": "/go/"},
    ]
    assert blocks.from_html(blocks.to_html(content)) == content
    rich = blocks.from_html('<p>Hi <b>bold</b> <a href="/x" target="_blank">x</a></p><ol><li><i>first</i></li></ol>')
    assert rich == [
        {"type": "paragraph", "text": "Hi bold x", "html": 'Hi <strong>bold</strong> <a href="/x">x</a>'},
        {"type": "list", "text": "", "items": ["first"], "ordered": True, "items_html": ["<em>first</em>"]},
    ]


# --- restored sites ------------------------------------------------------------------------------------------


def test_a_restored_page_opens_as_its_text_region(restored, operator):
    r = api(operator).get(f"/api/sites/{restored.pk}/content/").json()
    assert r["source"]["kind"] == "wayback" and r["source"]["html_mode"] and not r["can_publish"]
    assert {p["path"]: p["title"] for p in r["pages"]} == {"/": "Glow Notes & more", "/about/": "About"}
    page = api(operator).get(page_url(restored)).json()
    doc = page["document"]
    assert (doc["title"], doc["description"]) == ("Glow Notes & more", "Old description")
    assert doc["body"].startswith('<h1 class="entry-title">Glow Notes</h1>') and "<script" not in doc["body"]
    assert "<nav" not in doc["body"] and "<footer" not in doc["body"], "the text region, not the page furniture"
    assert page["status"] == "original" and any("stay where they are" in n for n in page["notes"])


def _edited_home(doc: dict) -> dict:
    body = doc["body"].replace("Second paragraph", "Second, <strong>edited</strong> paragraph")
    return {**doc, "body": body, "title": "Glow Notes — skin care", "description": "New description"}


def test_edit_save_preview_publish_and_nothing_else_changes(restored, operator, admin, settings, client):
    launch(restored)
    before = node_file(settings, restored)
    c = api(operator)
    page = c.get(page_url(restored)).json()
    saved = c.put(page_url(restored), {"document": _edited_home(page["document"]), "base": None}, format="json")
    assert saved.status_code == 200, saved.json()
    page = saved.json()
    assert page["status"] == "draft" and page["revision"]["number"] == 1
    again = c.put(page_url(restored), {"document": page["document"], "base": page["revision"]["id"]}, format="json")
    assert again.json()["revision"]["number"] == 1, "saving what is saved makes no revision"
    stale = c.put(page_url(restored), {"document": page["document"], "base": None}, format="json")
    assert stale.status_code == 400 and "reload" in stale.json()["detail"]

    # the preview shows the draft; the archive on disk and the live site do not change
    url = c.post(f"/api/sites/{restored.pk}/content/preview/").json()["url"]
    preview = client.get(url).content.decode()
    assert "<strong>edited</strong>" in preview and "Glow Notes — skin care" in preview
    assert (restored.wayback_plan.output_path / "index.html").read_text() == HOME
    assert node_file(settings, restored) == before

    # operators save, admins publish
    assert c.post(f"/api/sites/{restored.pk}/content/publish/", {"paths": ["/"]}, format="json").status_code == 403
    r = api(admin).post(f"/api/sites/{restored.pk}/content/publish/", {"paths": ["/"]}, format="json").json()
    assert r["published"] == ["/"] and Job.objects.get(pk=r["job"]).status == Job.Status.SUCCEEDED
    live = node_file(settings, restored)
    assert "Second, <strong>edited</strong> paragraph" in live
    assert "<title>Glow Notes — skin care</title>" in live and "content='New description'" not in live
    assert "<meta name='description' content=\"New description\">" in live
    # everything but the edited paragraph, the title and the description: byte for byte as before
    expected = (before.replace("Second paragraph", "Second, <strong>edited</strong> paragraph")
                .replace("Glow Notes &amp; more", "Glow Notes — skin care")
                .replace("content='Old description'", 'content="New description"'))  # fmt: skip
    edited_p = re.search(r"\n  <p>Second.*?</p>", live).group(0)
    original_p = re.search(r"\n  <p>Second.*?</p>", expected).group(0)
    assert live == expected.replace(original_p, edited_p)
    assert "onclick" not in edited_p, "the edited block is written clean"
    assert not FOOTPRINTS.search(live)
    assert ContentPage.objects.get(site=restored, path="/").published_revision.number == 1


def test_a_redeploy_and_a_new_restore_keep_the_edit(restored, operator, admin, settings):
    launch(restored)
    c = api(operator)
    doc = c.get(page_url(restored)).json()["document"]
    c.put(page_url(restored), {"document": _edited_home(doc), "base": None}, format="json")
    api(admin).post(f"/api/sites/{restored.pk}/content/publish/", {}, format="json")
    # a new restore changes the page outside the text region
    out = restored.wayback_plan.output_path / "index.html"
    out.write_text(HOME.replace("&copy; 2012", "&copy; 2013"))
    job = create_job("redeploy_site", restored)
    assert run_job(job.pk).status == Job.Status.SUCCEEDED
    live = node_file(settings, restored)
    assert "&copy; 2013" in live and "<strong>edited</strong>" in live
    # a restore that moves the text elsewhere: the edit is not written into the wrong place, the deploy says why
    out.write_text(HOME.replace('<main id="content">', '<main id="body-text">'))
    job = create_job("redeploy_site", restored)
    assert run_job(job.pk).status == Job.Status.FAILED
    assert "text area of the page is not where it was" in Job.objects.get(pk=job.pk).error


def test_a_library_image_in_a_restored_page_is_the_sites_own_copy(restored, operator, admin, settings, client):
    from apps.aigen import media

    launch(restored)
    asset = media.ingest(restored, media._png(8, 8, (1, 2, 3)), "new.png", admin, source_kind="upload", license="own")
    domain = Domain.objects.create(name="else.test", registrar=restored.domain.registrar, source=Domain.Source.OWNED)
    other = Site.objects.create(domain=domain, kind=Site.Kind.WAYBACK)
    theirs = media.ingest(other, media._png(4, 4, (9, 9, 9)), "x.png", admin, source_kind="upload", license="own")
    c = api(operator)
    url = page_url(restored, "/about/")
    doc = c.get(url).json()["document"]
    img = '<img src="/api/ai-generator/media/{}/file/" alt="Our team" width="120">'

    # only the site's own library
    foreign = {**doc, "body": doc["body"] + img.format(theirs.pk)}
    assert "not in this site's library" in str(c.put(url, {"document": foreign, "base": None}, format="json").json())
    page = c.put(url, {"document": {**doc, "body": doc["body"] + img.format(asset.pk)}, "base": None},
                 format="json").json()  # fmt: skip
    assert any("rights not confirmed" in n for n in page["notes"])
    assert "page /about/" in media.uses(asset)

    # the preview shows the site's copy, by an address relative to the page, and serves it
    preview = c.post(f"/api/sites/{restored.pk}/content/preview/").json()["url"]
    copy = media.site_path(asset)
    html = client.get(preview + "about/").content.decode()
    assert f'src="../{copy}" alt="Our team" width="120"' in html and "/api/ai-generator" not in html
    assert client.get(preview + copy).getvalue() == open(asset.path, "rb").read()
    assert client.get(preview + "media/0123456789abcdef.png").status_code == 404

    # published only once its rights are shown; then the site carries the file and nothing of the console
    publish = f"/api/sites/{restored.pk}/content/publish/"
    refused = api(admin).post(publish, {"paths": ["/about/"]}, format="json")
    assert refused.status_code == 400 and "rights not confirmed" in str(refused.json())
    media.review(asset, admin, approve=True)
    assert api(admin).post(publish, {"paths": ["/about/"]}, format="json").status_code == 200
    live = node_file(settings, restored, "about/index.html")
    assert f'<img src="../{copy}" alt="Our team" width="120">' in live and not FOOTPRINTS.search(live)
    assert (settings.LOCAL_DEPLOY_ROOT / restored.server.name / "sites" / "glow.test" / "current" / copy).read_bytes() \
        == open(asset.path, "rb").read()  # fmt: skip
    with pytest.raises(Exception, match="Still shown"):
        media.delete(asset, admin)

    # rights withdrawn later: the next build fails rather than show it
    media.review(asset, admin, approve=False)
    job = create_job("redeploy_site", restored)
    assert run_job(job.pk).status == Job.Status.FAILED
    assert "rights not confirmed" in Job.objects.get(pk=job.pk).error


def test_revert_brings_the_restored_page_back(restored, operator, admin, settings):
    launch(restored)
    before = node_file(settings, restored, "about/index.html")
    c = api(operator)
    doc = c.get(page_url(restored, "/about/")).json()["document"]
    c.put(page_url(restored, "/about/"), {"document": {**doc, "body": doc["body"] + "<p>New line.</p>"}, "base": None},
          format="json")  # fmt: skip
    api(admin).post(f"/api/sites/{restored.pk}/content/publish/", {}, format="json")
    assert "<p>New line.</p>" in node_file(settings, restored, "about/index.html")
    r = c.post(f"/api/sites/{restored.pk}/content/revert/", {"path": "/about/"}, format="json").json()
    assert r["status"] == "draft"
    api(admin).post(f"/api/sites/{restored.pk}/content/publish/", {}, format="json")
    assert node_file(settings, restored, "about/index.html") == before
    history = c.get(f"/api/sites/{restored.pk}/content/revisions/?path=/about/").json()["revisions"]
    assert [h["number"] for h in history] == [1]
    restored_rev = c.post(f"/api/sites/{restored.pk}/content/restore/",
                          {"path": "/about/", "revision": history[0]["id"]}, format="json").json()  # fmt: skip
    assert restored_rev["revision"]["number"] == 2 and "New line." in restored_rev["document"]["body"]


def test_history_is_capped_but_keeps_what_is_published(restored, operator, admin):
    from apps.cms.wayback import HISTORY_KEPT

    c = api(operator)
    doc = c.get(page_url(restored, "/about/")).json()["document"]
    base = None
    for n in range(HISTORY_KEPT + 5):
        r = c.put(
            page_url(restored, "/about/"), {"document": {**doc, "title": f"About {n}"}, "base": base}, format="json"
        )
        base = r.json()["revision"]["id"]
        if n == 0:
            api(admin).post(f"/api/sites/{restored.pk}/content/publish/", {}, format="json")
    page = ContentPage.objects.get(site=restored, path="/about/")
    numbers = sorted(page.revisions.values_list("number", flat=True))
    assert len(numbers) == HISTORY_KEPT + 1 and numbers[0] == 1, "the published r1 stays, the rest is the newest"
    assert page.published_revision.number == 1 and page.current_revision.number == HISTORY_KEPT + 5


def test_a_link_placement_is_shown_beside_the_text_and_in_the_preview(restored, operator, admin, settings, client):
    from apps.linkplacement.models import Acceptor, AnchorPlan, Placement, PlacementRevision

    launch(restored)
    placement = Placement.objects.create(
        plan=AnchorPlan.objects.create(name="P", created_by=admin), donor_site=restored, anchor_text="Leaf shop",
        acceptor=Acceptor.objects.create(name="Leaf", target_url="https://leaf.example/shop/"),
        placement_type="homepage", created_by=admin)  # fmt: skip
    change = {"kind": "insert", "file": "index.html", "section": {"id": "end"}, "text": "Try Leaf shop today.",
              "anchor": "Leaf shop", "url": "https://leaf.example/shop/", "rel": ""}  # fmt: skip
    rev = PlacementRevision.objects.create(placement=placement, number=1, change=change, author_kind="operator")
    Placement.objects.filter(pk=placement.pk).update(published_revision=rev, in_site=True, status="published")
    c = api(operator)
    page = c.get(page_url(restored)).json()
    assert page["placements"] == [{"id": placement.pk, "anchor": "Leaf shop", "url": "https://leaf.example/shop/",
                                   "kind": "insert"}]  # fmt: skip
    assert "Leaf shop" not in page["document"]["body"], "not part of the content: Unpublish takes it out alone"
    assert c.get(page_url(restored, "/about/")).json()["placements"] == []
    preview = client.get(c.post(f"/api/sites/{restored.pk}/content/preview/").json()["url"]).content.decode()
    assert '<a href="https://leaf.example/shop/">Leaf shop</a>' in preview
    # an edit published with the placement in the site: the link once, the edit in
    c.put(page_url(restored), {"document": _edited_home(page["document"]), "base": None}, format="json")
    api(admin).post(f"/api/sites/{restored.pk}/content/publish/", {}, format="json")
    live = node_file(settings, restored)
    assert live.count("Leaf shop</a>") == 1 and "<strong>edited</strong>" in live


def test_publishers_by_permission_and_bad_input(restored, operator, admin):
    operator.user_permissions.add(Permission.objects.get(codename="publish_content"))
    c = api(User.objects.get(pk=operator.pk))
    assert c.get(f"/api/sites/{restored.pk}/content/").json()["can_publish"]
    assert (
        c.post(f"/api/sites/{restored.pk}/content/publish/", {}, format="json")
        .json()["detail"]
        .startswith("Nothing to publish")
    )
    assert c.get(page_url(restored, "/../../etc/passwd")).status_code == 400
    assert c.get(page_url(restored, "/style.css")).status_code == 400
    doc = c.get(page_url(restored)).json()["document"]
    empty = c.put(page_url(restored), {"document": {**doc, "body": "<script>x</script>"}, "base": None}, format="json")
    assert empty.status_code == 400 and "no text" in empty.json()["detail"]


def test_a_template_site_has_no_content_to_edit(make_site, admin):
    site = make_site("plain.test")
    assert api(admin).get(f"/api/sites/{site.pk}/content/").status_code == 409


# --- AI sites ------------------------------------------------------------------------------------------------


@pytest.fixture
def ai_run(make_site, admin, settings, tmp_path):
    from apps.aigen.models import GenerationSpec

    settings.AIGEN_PROVIDER = "fake"
    settings.AIGEN_PREVIEW_ROOT = tmp_path / "previews"
    settings.CONTENT_PREVIEW_ROOT = tmp_path / "content-previews"
    settings.AIGEN_BATCH_MIN_PAGES = 1000
    FakeProvider.reset()
    site = make_site("ai.test")
    spec = GenerationSpec.objects.create(site=site, owner=admin, brand_name="Hair Notes", topic="догляд за волоссям",
                                         audience="дорослі", page_target=10, primary_locale="uk-UA", countries=["UA"],
                                         budget_cap_usd=Decimal("20"))  # fmt: skip
    run = aigen.start_run(spec, admin, "k1")
    run.refresh_from_db()
    yield run
    FakeProvider.reset()


def test_an_ai_page_is_edited_as_blocks_and_published_through_a_release(ai_run, admin, settings, client):
    site = ai_run.site
    c = api(admin)
    listing = c.get(f"/api/sites/{site.pk}/content/").json()
    assert listing["source"]["kind"] == "ai" and not listing["source"]["html_mode"] and listing["can_publish"]
    assert {p["status"] for p in listing["pages"]} == {"unpublished"}
    article = next(p for p in listing["pages"] if p["page_type"] == "article")
    page = c.get(page_url(site, article["path"])).json()
    body = page["document"]["body"]
    first_p = re.search(r"<p>(.*?)</p>", body).group(1)
    edited = body.replace(
        f"<p>{first_p}</p>", f'<p>{first_p} <strong>Важливо</strong>, <a href="/">головна</a>.</p>', 1
    )
    saved = c.put(page_url(site, article["path"]), {"document": {**page["document"], "body": edited},
                                                    "base": page["revision"]["id"]}, format="json")  # fmt: skip
    assert saved.status_code == 200, saved.json()
    assert saved.json()["revision"]["author"] == "root"

    # publishing: every other page of the release still waits for a reviewer
    refused = c.post(f"/api/sites/{site.pk}/content/publish/", {"paths": [article["path"]]}, format="json")
    assert refused.status_code == 400 and "wait for a reviewer" in refused.json()["detail"]

    preview = c.post(f"/api/sites/{site.pk}/content/preview/").json()["url"]
    assert "<strong>Важливо</strong>" in client.get(preview + article["path"].lstrip("/")).content.decode()

    r = c.post(f"/api/sites/{site.pk}/content/publish/", {}, format="json")
    assert r.status_code == 200, r.json()
    assert Job.objects.get(pk=r.json()["job"]).status == Job.Status.SUCCEEDED
    site.refresh_from_db()
    live = node_file(settings, site, article["path"].lstrip("/") + "index.html")
    assert '<strong>Важливо</strong>, <a href="/">головна</a>.' in live
    assert not FOOTPRINTS.search(live)
    assert c.get(page_url(site, article["path"])).json()["status"] == "published"


def test_ai_pages_refuse_markup_outside_their_blocks(ai_run, admin):
    site = ai_run.site
    c = api(admin)
    article = next(p for p in c.get(f"/api/sites/{site.pk}/content/").json()["pages"] if p["page_type"] == "article")
    page = c.get(page_url(site, article["path"])).json()
    body = page["document"]["body"] + '<table><tr><td>t</td></tr></table><p><span style="color:red">x</span></p>'
    saved = c.put(page_url(site, article["path"]), {"document": {**page["document"], "body": body},
                                                    "base": page["revision"]["id"]}, format="json").json()  # fmt: skip
    assert "<table" not in saved["document"]["body"] and "style" not in saved["document"]["body"]
    assert c.post(f"/api/sites/{site.pk}/content/discard/", {"path": article["path"]}, format="json").status_code == 400
