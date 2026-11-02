"""Link Placement Manager: the HTML edits, the safety of addresses, Claude's answers, and the whole workflow on
the fake stack (a launched site → prepare → review → approve → deploy → the live HTML), with who may do what."""

import pytest
from django.contrib.auth import get_user_model
from rest_framework.test import APIClient

from apps.aigen.models import PromptPreset, UsageRecord
from apps.aigen.providers import FakeProvider, ProviderError
from apps.builder.dom import Edits, parse
from apps.core.jobs import create_job, run_job
from apps.core.models import AuditLog, Job
from apps.linkplacement import answers, markup
from apps.linkplacement.models import Acceptor, AnchorPlan, LinkPlacementSettings, Placement
from apps.linkplacement.safety import UnsafeUrl, check_acceptor_url, donor_path, page_file
from apps.sites.models import Site

pytestmark = [pytest.mark.django_db, pytest.mark.usefixtures("fake_claude")]
User = get_user_model()
S = Placement.Status

PAGE = """<!doctype html>
<html lang="en"><head><title>Tea guide</title>
<meta name="description" content="All about tea">
<link rel="canonical" href="https://tea.test/guide/">
<script type="application/ld+json">{"@type": "Article"}</script>
</head>
<body>
<header class="masthead"><a href="/">Tea</a><nav class="menu"><a href="/a/">A</a><a href="/b/">B</a></nav></header>
<main class="content">
<p class="crumbs"><a href="/a/">A</a></p>
<h1>Tea guide</h1>
<p class="byline">By someone</p>
<div class="prose">
<p>Tea is a drink made from leaves. It is enjoyed around the world.</p>
<h2>Green tea</h2>
<p class="lead">Green tea is not oxidised.</p>
<p>It tastes fresh &amp; grassy.</p>
<h2>Black tea</h2>
<p>Black tea is fully oxidised.<p>It is strong.
</div>
</main>
<footer class="colophon"><p><a href="/about/">About</a> · <a href="/privacy/">Privacy</a></p></footer>
</body></html>
"""


# --- the HTML core ---------------------------------------------------------------------------------------


def test_an_edit_changes_only_its_own_bytes():
    edits = Edits(PAGE)
    main = parse(PAGE).find("main")
    edits.insert(main.inner_end, "<aside>x</aside>")
    out = edits.apply()
    assert out.replace("<aside>x</aside>", "") == PAGE, "everything else byte for byte (entities, quotes, spacing)"


def test_the_page_divides_into_its_sections():
    found = markup.analyze(PAGE)
    assert [(s["id"], s["heading"]) for s in found["sections"]] == [
        ("intro", ""), ("section-1", "Green tea"), ("section-2", "Black tea")]  # fmt: skip
    assert found["title"] == "Tea guide" and found["lang"] == "en"
    assert "crumbs" not in str(found["sections"][0]) and found["sections"][2]["words"] == 8, "unclosed <p> handled"
    assert "someone" not in found["sections"][0]["excerpt"], "a byline is not text"


CHANGE = {"kind": "insert", "file": "index.html", "section": {"id": "section-1", "heading": "Green tea"},
          "text": "Tea lovers compare shops: Leaf & Co is one of them.", "anchor": "Leaf & Co",
          "url": "https://leaf.example/?a=1&b=2", "rel": "sponsored noopener", "label": "Advertisement",
          "classes": {"p": "lead", "label": "fineprint"}}  # fmt: skip


def blocks_in(page: str, url: str = "https://leaf.example/shop/", anchor: str = "Leaf shop") -> int:
    """The placement blocks with this link and anchor in a page (how the platform recognises its own)."""
    return len(markup.placement_blocks(parse(page), {"url": url, "anchor": anchor}))


def test_the_block_goes_after_its_section_disclosed_escaped_and_once():
    out, how = markup.insert_block(PAGE, CHANGE)
    assert how == "heading"
    block = out[out.index('<p class="fineprint">') : out.index("one of them.</p>") + 16]
    assert out.index(block) > out.index("grassy") and out.index(block) < out.index("Black tea")
    assert '<p class="fineprint"><small>Advertisement</small></p>' in block
    assert '<a href="https://leaf.example/?a=1&amp;b=2" rel="sponsored noopener">Leaf &amp; Co</a>' in block
    assert "<p>Tea lovers compare shops" in block, "a paragraph like the one before it (<p>, no class)"
    assert "aside" not in block and "data-" not in block, "nothing of its own: no wrapper, no marker"
    assert len(markup.placement_blocks(parse(out), CHANGE)) == 1, "recognised by its link and anchor"
    again, how = markup.insert_block(out, CHANGE)
    assert again == out and how == "present", "applying twice changes nothing"


LEGACY = """<html><head><meta name="GENERATOR" content="Microsoft FrontPage Express 2.0"><title>Old</title></head>
<body bgcolor="#FFFFFF">
<p align="left"><font color="#800000" size="3" face="Arial">This web site is the home of two utility programs that
are free to download and to use, with no registration.</font> <a href="why.html"><font size="3">Why free</font></a></p>
<p><font face="Arial Narrow" onmouseover="steal()" id="x1">Looking for a new place to host your site?</font></p>
</body></html>"""


def test_the_paragraph_takes_the_form_of_the_one_before_it():
    """A placement must not stand out from the page: a 2003 page sets its font in each paragraph with <font>, so
    ours does too; only presentational attributes are copied (never an id or a handler)."""
    change = {**CHANGE, "section": {"id": "end"}, "label": "", "rel": "", "classes": {}}
    out, how = markup.insert_block(LEGACY, change)
    block = out[out.index("Looking for") :]
    assert '<p><font face="Arial Narrow">Tea lovers compare shops: <a href="https://leaf.example/?a=1&amp;b=2">' in out
    assert "steal" not in block.split("</p>")[1] and 'id="x1"' not in block.split("</p>")[1]
    assert "aside" not in out and len(markup.placement_blocks(parse(out), change)) == 1
    assert markup.insert_block(out, change) == (out, "present"), "applying twice changes nothing"
    first = markup.shape_of(parse(LEGACY).find("p"))
    assert first.attrs == (("align", "left"),) and first.wrappers == (
        ("font", (("color", "#800000"), ("size", "3"), ("face", "Arial"))),)  # fmt: skip


def test_a_renamed_section_falls_back_to_the_end_of_the_main_text():
    change = {**CHANGE, "section": {"id": "section-9", "heading": "Gone"}}
    out, how = markup.insert_block(PAGE, change)
    assert how == "end" and out.index("Tea lovers compare") > out.index("It is strong.")


def test_a_passage_may_follow_a_paragraph_inside_a_section_on_a_page_without_headings():
    """An old home page has no headings: one section, so a passage after a section always went to the end."""
    found = markup.analyze(LEGACY)["sections"]
    assert [s["id"] for s in found] == ["intro"] and found[0]["points"][0]["after"] == 1
    assert found[0]["points"][0]["excerpt"].startswith("This web site is the home")
    assert markup.place_ids(found) == ["intro", "intro:1"]
    place = markup.place_of(found, "intro:1")
    assert place == {"id": "intro", "heading": "", "after": 1}
    assert markup.place_of(found, "intro:7") == {"id": "intro", "heading": ""}, "a paragraph it has not: the section"
    assert markup.place_of(found, "nowhere") == {"id": "end", "heading": ""}
    change = {**CHANGE, "section": place, "label": "", "rel": "", "classes": {}}
    out, how = markup.insert_block(LEGACY, change)
    at = out.index("Tea lovers compare")
    assert out.index("no registration") < at < out.index("Looking for a new place"), "after the first paragraph"
    assert markup.insert_block(out, change) == (out, "present")
    # a section with headings: after the first of its paragraphs, before the next
    out, _ = markup.insert_block(PAGE, {**CHANGE, "section": markup.place_of(markup.analyze(PAGE)["sections"],
                                                                                  "section-1:1")})  # fmt: skip
    assert out.index("not oxidised") < out.index("Tea lovers compare") < out.index("grassy")


def test_claudes_text_never_becomes_markup():
    evil = {**CHANGE, "text": "<script>alert(1)</script> Leaf & Co", "label": '"><img src=x>'}
    out, _ = markup.insert_block(PAGE, evil)
    assert "<script>alert" not in out and "<img src=x>" not in out


def test_a_new_page_is_the_sites_own_page_with_new_text():
    change = {"kind": "new_page", "path": "/oolong/", "title": "Oolong <tea>", "meta_description": "About oolong",
              "nav_label": "Oolong", "nav": "footer", "anchor": "Leaf & Co", "url": "https://leaf.example/",
              "rel": "sponsored", "label": "Sponsored", "template_file": "guide/index.html",
              "blocks": [{"type": "paragraph", "level": 0, "text": "Oolong is in between. Leaf & Co sells it.",
                          "items": []},
                         {"type": "heading", "level": 2, "text": "How to brew", "items": []},
                         {"type": "list", "level": 0, "text": "", "items": ["Hot water", "Wait"]}],
              "classes": {}}  # fmt: skip
    out = markup.new_page(PAGE, change, "https://tea.test")
    tree = parse(out)
    assert [h.text() for h in tree.find_all("h1")] == ["Oolong <tea>"] and "<h1>Oolong &lt;tea&gt;</h1>" in out
    assert tree.find("title").text() == "Oolong <tea>"
    assert 'href="https://tea.test/oolong/"' in out and "ld+json" not in out
    assert 'content="About oolong"' in out and "pbnify" not in out, "nothing names the platform"
    assert '<header class="masthead">' in out and '<footer class="colophon">' in out, "the site's own frame"
    assert "By someone" not in out and "crumbs" not in out, "the template's byline describes another page"
    assert "Green tea" not in out and '<div class="prose">' in out
    assert '<a href="https://leaf.example/" rel="sponsored">Leaf &amp; Co</a>' in out and "<li>Wait</li>" in out
    assert "<small>Sponsored</small>" in out


def test_menu_links_are_written_like_the_ones_there():
    out = markup.menu_link(PAGE, "/oolong/", "Oolong", "footer")
    assert '<a href="/privacy/">Privacy</a> · <a href="/oolong/">Oolong</a>' in out
    assert markup.menu_link(out, "/oolong/", "Oolong", "footer") == out
    header = markup.menu_link(PAGE, "/oolong/", "Oolong", "header")
    assert '<a href="/b/">B</a><a href="/oolong/">Oolong</a></nav>' in header
    assert markup.menu_link("<html><body><p>x</p></body></html>", "/o/", "O", "footer") is None


def test_sitemaps():
    xml = '<?xml version="1.0"?><urlset><url><loc>https://tea.test/</loc></url></urlset>'
    out = markup.sitemap_with(xml, "https://tea.test/oolong/", "2026-10-22")
    assert out.count("<url>") == 2 and markup.sitemap_with(out, "https://tea.test/oolong/", "2026-10-23") == out
    assert markup.sitemap_paths("Sitemap: https://tea.test/s.xml\nSitemap: https://evil.test/x.xml", "tea.test") == [
        "s.xml"]  # fmt: skip


# --- addresses ---------------------------------------------------------------------------------------------


@pytest.mark.parametrize(
    "url",
    [
        "ftp://x.com/",
        "http://user:pw@x.com/",
        "http://127.0.0.1/",
        "http://10.0.0.5/",
        "http://localhost/",
        "http://intranet/",
        "https://a.internal/",
        'https://x.com/"a',
    ],
)
def test_acceptor_urls_must_be_public_web_addresses(url):
    with pytest.raises(UnsafeUrl):
        check_acceptor_url(url)


def test_a_donor_page_is_a_path_on_the_donor_and_a_file_in_its_build(tmp_path):
    assert donor_path("tea.test", "https://www.tea.test/guide/?x=1") == "/guide/"
    assert donor_path("tea.test", "guide/") == "/guide/"
    with pytest.raises(UnsafeUrl):
        donor_path("tea.test", "https://other.test/guide/")
    (tmp_path / "guide").mkdir()
    (tmp_path / "guide" / "index.html").write_text("x")
    assert page_file(tmp_path, "/guide/") == "guide/index.html"
    with pytest.raises(UnsafeUrl):
        page_file(tmp_path, "/../../etc/passwd")


# --- Claude's answers -------------------------------------------------------------------------------------

CTX = {"placement_type": "existing_page", "anchor": "Leaf", "url": "https://leaf.example/",
       "section_ids": ["intro", "section-1"]}  # fmt: skip


def test_an_answer_must_keep_to_the_brief():
    good = answers.fake_insert(CTX)
    assert answers.check_insert(good, CTX) == []
    bad = {**good, "suggested_text": "Visit <b>Leaf</b> at www.other.com. Leaf!", "target_url": "https://x.com/",
           "section_id": "section-7", "disclosure_required": False}  # fmt: skip
    problems = " | ".join(answers.check_insert(bad, CTX))
    for expected in ("target_url", "disclosure_required", "exactly once", "plain text", "no URLs", "section_id"):
        assert expected in problems


def test_a_new_page_answer_needs_a_real_page():
    ctx = {**CTX, "placement_type": "new_page", "topic": "Oolong"}
    assert answers.check_new_page(answers.fake_new_page(ctx), ctx) == []
    thin = {**answers.fake_new_page(ctx), "blocks": [{"type": "heading", "level": 3, "text": "x", "items": []}]}
    problems = " | ".join(answers.check_new_page(thin, ctx))
    assert "skip a level" in problems and "exactly one paragraph" in problems and "too short" in problems
    assert answers.clean_slug("Not a slug!", "Oolong Tea", {"oolong-tea"}) == "oolong-tea-2"


# --- the workflow on the fake stack ----------------------------------------------------------------------


@pytest.fixture
def admin(db):
    return User.objects.create_user("boss", is_staff=True, is_superuser=True)


@pytest.fixture
def operator(db):
    return User.objects.create_user("op", is_staff=True)


def api(user):
    c = APIClient()
    c.force_authenticate(user)
    return c


@pytest.fixture
def live_site(make_site, operator):
    """A launched starter site in the operator's project, with an article to place on."""
    from apps.projects.access import default_project
    from apps.sites.models import Article, SiteCategory

    site = make_site("tea.test")
    site.domain.project = default_project(operator)
    site.domain.save()
    cat = SiteCategory.objects.create(site=site, name="Guides", slug="guides")
    Article.objects.create(
        site=site,
        category=cat,
        title="Green tea",
        slug="green-tea",
        status="approved",
        body_html="<p>" + "Green tea is fresh. " * 60 + "</p><p>It grows in Asia.</p>"
        "<h2>Brewing</h2><p>Use hot water.</p>",
    )
    job = create_job("launch_site", site)
    assert run_job(job.pk).status == Job.Status.SUCCEEDED, Job.objects.get(pk=job.pk).error
    site.refresh_from_db()
    assert site.status == Site.Status.LIVE and site.last_health["ok"]
    return site


@pytest.fixture
def acceptor(db):
    return Acceptor.objects.create(name="Leaf shop", target_url="https://leaf.example/shop/", topic="tea shop",
                                   description="An online tea shop")  # fmt: skip


def node_file(settings, site, rel="index.html"):
    return (settings.LOCAL_DEPLOY_ROOT / site.server.name / "sites" / site.domain.name / "current" / rel).read_text()


def new_placement(user, site, acceptor, **fields) -> Placement:
    plan = AnchorPlan.objects.create(name="Plan", created_by=user)
    r = api(user).post("/api/link-placement/placements/", {
        "plan": plan.pk, "acceptor": acceptor.pk, "donor_site": site.pk, "anchor_text": "Leaf shop",
        "placement_type": "homepage", **fields}, format="json")  # fmt: skip
    assert r.status_code == 201, r.json()
    return Placement.objects.get(pk=r.json()["id"])


def prepare(user, placement) -> dict:
    r = api(user).post(f"/api/link-placement/placements/{placement.pk}/prepare/", {}, format="json")
    assert r.status_code == 200, r.json()
    return api(user).get(f"/api/link-placement/placements/{placement.pk}/").json()


def publish(admin_user, placement) -> dict:
    c = api(admin_user)
    detail = c.get(f"/api/link-placement/placements/{placement.pk}/").json()
    r = c.post(f"/api/link-placement/placements/{placement.pk}/approve/",
               {"content_hash": detail["current"]["content_hash"]}, format="json")  # fmt: skip
    assert r.status_code == 200, r.json()
    r = c.post(f"/api/link-placement/placements/{placement.pk}/deploy/", {}, format="json")
    assert r.status_code == 200, r.json()
    return r.json()


def test_homepage_placement_end_to_end(live_site, acceptor, operator, admin, settings):
    site = live_site
    before = node_file(settings, site)
    placement = new_placement(operator, site, acceptor)
    detail = prepare(operator, placement)
    assert detail["status"] == "ready_for_review", detail["error"]
    assert detail["current"]["number"] == 1 and detail["current"]["author_kind"] == "ai"
    assert all(c["ok"] for c in detail["current"]["checks"] if c["severity"] == "blocker"), detail["current"]["checks"]
    assert detail["preview"]["available"] and detail["preview"]["url"].startswith("/preview/")
    assert detail["live_url"] is None, "not on the site yet: Open is the preview"
    assert node_file(settings, site) == before, "preparing changes nothing on the server"
    diff = api(operator).get(f"/api/link-placement/placements/{placement.pk}/diff/").json()
    added = [line for f in diff["files"] for line in f["lines"] if line.startswith("+") and "Leaf shop</a>" in line]
    assert len(added) == 1 and "Leaf shop</a>" in added[0]
    assert api(operator).get(detail["preview"]["url"]).status_code == 200

    c = api(operator)
    assert c.post(f"/api/link-placement/placements/{placement.pk}/submit/").status_code == 200
    detail = c.get(f"/api/link-placement/placements/{placement.pk}/").json()
    assert (
        c.post(
            f"/api/link-placement/placements/{placement.pk}/approve/",
            {"content_hash": detail["current"]["content_hash"]},
        ).status_code
        == 403
    ), "operators do not approve"
    assert c.post(f"/api/link-placement/placements/{placement.pk}/deploy/").status_code == 403
    out = publish(admin, placement)
    assert out["status"] == "published" and out["in_site"], out["error"]
    assert out["live_url"] == site.base_url.rstrip("/") + "/", "Open: the page itself on the donor's site"
    listed = api(operator).get("/api/link-placement/placements/").json()["results"][0]
    assert listed["page_url"] == "https://tea.test/", "Where: the address of the page the link is on"
    assert listed["preview_url"].startswith("/preview/") and api(operator).get(listed["preview_url"]).status_code == 200
    live = node_file(settings, site)
    assert '<a href="https://leaf.example/shop/">Leaf shop</a>' in live and blocks_in(live) == 1
    assert "data-lp" not in live and "pbnify" not in live.lower(), "no marker of the platform on a public page"
    assert "sponsored" not in live, "a plain dofollow link: no rel, no label"
    v = out["verifications"][0]
    assert v["ok"] and {c["code"] for c in v["checks"]} >= {"http_200", "anchor", "url", "disclosure", "css", "links"}
    assert AuditLog.objects.filter(details__action="link_placement_approved").exists()
    assert UsageRecord.objects.filter(idempotency_key__startswith=f"lp{placement.pk}:").count() == 1

    # Any later deploy of the site keeps the placement: it is part of every build.
    job = create_job("redeploy_site", site)
    assert run_job(job.pk).status == Job.Status.SUCCEEDED
    assert blocks_in(node_file(settings, site)) == 1

    # Taking it out rebuilds the site without it.
    r = api(admin).post(f"/api/link-placement/placements/{placement.pk}/unpublish/")
    assert r.status_code == 200 and r.json()["status"] == "rolled_back" and not r.json()["in_site"]
    assert r.json()["live_url"] is None
    assert blocks_in(node_file(settings, site)) == 0


def test_deleting_live_placements_takes_them_out_of_the_site_in_one_redeploy(live_site, acceptor, operator, admin,
                                                                             settings):  # fmt: skip
    site = live_site
    live = new_placement(operator, site, acceptor)
    prepare(operator, live)
    publish(admin, live)
    other = Acceptor.objects.create(name="Kettles", target_url="https://kettle.example/", topic="kettles")
    draft = new_placement(operator, site, other, anchor_text="Kettles")
    assert blocks_in(node_file(settings, site)) == 1

    r = api(operator).post("/api/link-placement/placements/bulk/", {"ids": [live.pk, draft.pk], "action": "delete"},
                           format="json")  # fmt: skip
    assert r.status_code == 200 and r.json()["done"] == [draft.pk], r.json()
    assert r.json()["skipped"] == [{"id": live.pk, "reason": "Only admins take placements out of sites"}]
    assert api(operator).delete(f"/api/link-placement/placements/{live.pk}/").status_code == 403

    r = api(admin).post("/api/link-placement/placements/bulk/", {"ids": [live.pk], "action": "delete"}, format="json")
    assert r.status_code == 200 and r.json()["done"] == [live.pk] and len(r.json()["redeploys"]) == 1, r.json()
    assert not Placement.objects.filter(pk__in=[live.pk, draft.pk]).exists()
    assert Job.objects.get(pk=r.json()["redeploys"][0]).status == Job.Status.SUCCEEDED
    assert blocks_in(node_file(settings, site)) == 0, "the link is gone from the live site"
    assert api(admin).post("/api/link-placement/placements/bulk/", {"ids": [1], "action": "nope"},
                           format="json").status_code == 400  # fmt: skip


def test_deleting_a_plan_takes_its_live_placements_out_first(live_site, acceptor, operator, admin, settings):
    placement = new_placement(operator, live_site, acceptor)
    prepare(operator, placement)
    publish(admin, placement)
    plan = placement.plan
    assert api(operator).delete(f"/api/link-placement/plans/{plan.pk}/").status_code == 400, "operators may not"
    assert api(admin).delete(f"/api/link-placement/plans/{plan.pk}/").status_code == 204
    assert not Placement.objects.filter(pk=placement.pk).exists()
    assert blocks_in(node_file(settings, live_site)) == 0


def test_rollback_puts_back_the_release_before_the_deploy(live_site, acceptor, operator, admin, settings):
    site = live_site
    before_release = site.current_release
    placement = new_placement(operator, site, acceptor)
    prepare(operator, placement)
    publish(admin, placement)
    assert blocks_in(node_file(settings, site)) == 1
    r = api(admin).post(f"/api/link-placement/placements/{placement.pk}/rollback/")
    assert r.status_code == 200, r.json()
    site.refresh_from_db()
    assert site.current_release == before_release and blocks_in(node_file(settings, site)) == 0
    assert r.json()["status"] == "rolled_back" and not r.json()["in_site"]
    # nothing in the builds any more: a redeploy does not bring it back
    assert run_job(create_job("redeploy_site", site).pk).status == Job.Status.SUCCEEDED
    assert blocks_in(node_file(settings, site)) == 0


def test_existing_page_placement(live_site, acceptor, operator, admin, settings):
    path = "/guides/green-tea/"
    placement = new_placement(operator, live_site, acceptor, placement_type="existing_page",
                              source_page_url=f"https://tea.test{path}")  # fmt: skip
    detail = prepare(operator, placement)
    assert detail["status"] == "ready_for_review", detail["error"]
    change = detail["current"]["change"]
    assert change["file"] == "guides/green-tea/index.html" and change["section"]["heading"] == "Brewing"
    out = publish(admin, placement)
    assert out["status"] == "published", out["error"]
    page = node_file(settings, live_site, "guides/green-tea/index.html")
    assert page.index("Leaf shop</a>") > page.index("Use hot water.") and blocks_in(page) == 1


def test_new_page_placement(live_site, acceptor, operator, admin, settings):
    placement = new_placement(operator, live_site, acceptor, placement_type="new_page", new_page_topic="Oolong tea")
    detail = prepare(operator, placement)
    assert detail["status"] == "ready_for_review", detail["error"]
    change = detail["current"]["change"]
    assert change["path"] == "/oolong-tea/" and change["nav"] == "footer"
    assert change["template_file"] == "guides/green-tea/index.html", "an article of the site is the model"
    out = publish(admin, placement)
    assert out["status"] == "published", out["error"]
    assert out["live_url"] == "https://tea.test/oolong-tea/", "Open: the new page itself"
    page = node_file(settings, live_site, "oolong-tea/index.html")
    home = node_file(settings, live_site)
    assert "Oolong tea: a practical guide" in page and "Leaf shop</a>" in page

    def stylesheets(text):
        return [n.attrs["href"] for n in parse(text).find_all("link") if n.attrs.get("rel") == "stylesheet"]

    assert stylesheets(page) == stylesheets(home) != [], "the same stylesheet as the rest of the site"
    assert 'href="/oolong-tea/"' in home[home.index("<footer") :], "linked from the footer"
    from apps.builder.look import Look

    assert "https://tea.test/oolong-tea/" in node_file(settings, live_site, Look.for_site(live_site).sitemap_path)
    checks = {c["code"]: c["ok"] for c in out["verifications"][0]["checks"]}
    assert checks["navigation"] and checks["sitemap"] and checks["html"]


def test_a_page_far_from_the_acceptor_still_gets_the_link(live_site, acceptor, operator):
    placement = new_placement(operator, live_site, acceptor)
    FakeProvider.script = [lambda r: {**answers.fake_insert(r.context), "fits": False, "relevance": 5,
                                      "new_page_topic": "Choosing tea online"}]  # fmt: skip
    detail = prepare(operator, placement)
    assert detail["status"] == "ready_for_review", detail["error"]
    assert detail["current"]["analysis"]["relevance"] == 5, "the relevance is shown to the editor"
    assert detail["suggestion"] == {}


def test_claude_and_the_operator_may_place_it_after_a_paragraph_of_a_section(live_site, acceptor, operator):
    placement = new_placement(operator, live_site, acceptor, placement_type="existing_page",
                              source_page_url="https://tea.test/guides/green-tea/")  # fmt: skip

    def early(r):
        place = next(i for i in r.context["place_ids"] if ":" in i)
        assert f"[{place}] after the paragraph" in r.prompt
        return {**answers.fake_insert(r.context), "section_id": place}

    FakeProvider.script = [early]
    detail = prepare(operator, placement)
    assert detail["status"] == "ready_for_review", detail["error"]
    chosen = detail["current"]["change"]["section"]
    assert isinstance(chosen["after"], int) and detail["current"]["analysis"]["sections"][0]["points"] is not None

    # the operator moves it to another paragraph; a place the page has not is refused to the section
    r = api(operator).post(f"/api/link-placement/placements/{placement.pk}/edit/",
                           {"section": {"id": chosen["id"], "after": 99}}, format="json")  # fmt: skip
    assert r.status_code == 200, r.json()
    detail = api(operator).get(f"/api/link-placement/placements/{placement.pk}/").json()
    assert "after" not in detail["current"]["change"]["section"], "no such paragraph: after the section"


def test_a_wrong_answer_is_asked_again_then_fails(live_site, acceptor, operator):
    placement = new_placement(operator, live_site, acceptor)
    wrong = lambda r: {**answers.fake_insert(r.context), "suggested_text": "No anchor here."}  # noqa: E731
    FakeProvider.script = [wrong]
    assert prepare(operator, placement)["status"] == "ready_for_review"
    assert "Fix exactly these problems" in FakeProvider.calls[1].prompt
    FakeProvider.reset()
    FakeProvider.script = [wrong, wrong]
    detail = prepare(operator, placement)
    assert detail["status"] == "failed" and "did not pass the checks" in detail["error"]


def test_claude_being_down_waits_and_retries(live_site, acceptor, operator):
    placement = new_placement(operator, live_site, acceptor)
    FakeProvider.script = [ProviderError("overloaded", transient=True, retry_after=30)]
    detail = prepare(operator, placement)
    assert detail["job"]["status"] == "waiting" and detail["status"] == "generating"
    assert run_job(detail["job"]["id"]).status == Job.Status.SUCCEEDED
    placement.refresh_from_db()
    assert placement.status == S.READY_FOR_REVIEW


def test_an_operator_edit_is_a_new_revision_checked_like_claudes(live_site, acceptor, operator, admin):
    placement = new_placement(operator, live_site, acceptor)
    prepare(operator, placement)
    c = api(operator)
    bad = c.post(f"/api/link-placement/placements/{placement.pk}/edit/", {"text": "No anchor."}, format="json")
    assert bad.status_code == 400 and "exactly once" in bad.json()["detail"]
    r = c.post(f"/api/link-placement/placements/{placement.pk}/edit/",
               {"text": "Our own words about Leaf shop for readers."}, format="json")  # fmt: skip
    assert r.status_code == 200 and r.json()["current"]["number"] == 2, r.json()
    assert r.json()["current"]["author_kind"] == "operator" and r.json()["status"] == "ready_for_review"
    old_hash = r.json()["revisions"][1]["content_hash"]
    stale = api(admin).post(f"/api/link-placement/placements/{placement.pk}/approve/", {"content_hash": old_hash})
    assert stale.status_code == 400 and "changed since you looked" in stale.json()["detail"]


def test_preparation_waits_for_a_slot(live_site, acceptor, operator):
    LinkPlacementSettings.objects.update_or_create(pk=1, defaults={"max_parallel": 1})
    other = new_placement(operator, live_site, acceptor)
    Placement.objects.filter(pk=other.pk).update(status=S.GENERATING)
    placement = new_placement(operator, live_site, acceptor, placement_type="new_page", new_page_topic="Oolong")
    detail = prepare(operator, placement)
    assert detail["job"]["status"] == "waiting" and detail["status"] == "queued"


def test_publishing_waits_for_whatever_else_changes_the_site(live_site, acceptor, operator, admin):
    placement = new_placement(operator, live_site, acceptor)
    prepare(operator, placement)
    redeploy = create_job("redeploy_site", live_site)  # queued, not run yet
    out = publish(admin, placement)
    assert out["job"]["status"] == "waiting" and out["status"] == "approved" and not out["in_site"]
    assert run_job(redeploy.pk).status == Job.Status.SUCCEEDED
    assert run_job(out["job"]["id"]).status == Job.Status.SUCCEEDED
    placement.refresh_from_db()
    assert placement.status == S.PUBLISHED


def test_a_failed_build_leaves_the_site_and_the_placement_as_they_were(live_site, acceptor, operator, admin,
                                                                       monkeypatch, settings):  # fmt: skip
    from apps.deploy import services as deploy

    placement = new_placement(operator, live_site, acceptor)
    prepare(operator, placement)
    before = node_file(settings, live_site)
    monkeypatch.setattr(deploy, "build_and_upload", lambda site: (_ for _ in ()).throw(deploy.BuildFailed("disk full")))
    out = publish(admin, placement)
    assert out["status"] == "approved" and not out["in_site"] and "site is unchanged" in out["error"]
    assert node_file(settings, live_site) == before


def test_only_available_donors_and_allowed_acceptors(live_site, acceptor, operator, admin, make_site):
    c = api(operator)
    hidden = Acceptor.objects.create(name="Private", target_url="https://private.example/")
    hidden.allowed_users.add(admin)
    Acceptor.objects.create(name="Old", target_url="https://old.example/", status="inactive")
    assert [a["name"] for a in c.get("/api/link-placement/acceptors/").json()] == ["Leaf shop"]
    assert "allowed_users" not in c.get("/api/link-placement/acceptors/").json()[0]
    assert (
        c.post("/api/link-placement/acceptors/", {"name": "x", "target_url": "https://x.example/"}).status_code == 403
    )
    assert [d["domain"] for d in c.get("/api/link-placement/donors/").json()] == ["tea.test"]
    Site.objects.filter(pk=live_site.pk).update(last_health={"ok": False})
    assert c.get("/api/link-placement/donors/").json() == []
    unavailable = c.get("/api/link-placement/donors/?all=1").json()[0]
    assert not unavailable["available"] and "health check" in unavailable["problems"][0]
    # the picker searches on the server and keeps its chosen site in whatever the search
    assert [d["domain"] for d in c.get("/api/link-placement/donors/?all=1&limit=50&q=TEA").json()] == ["tea.test"]
    assert c.get("/api/link-placement/donors/?all=1&limit=50&q=nothing").json() == []
    kept = c.get(f"/api/link-placement/donors/?all=1&limit=50&q=nothing&id={live_site.pk}").json()
    assert [d["domain"] for d in kept] == ["tea.test"]
    plan = AnchorPlan.objects.create(name="P", created_by=operator)
    r = c.post(
        "/api/link-placement/placements/",
        {
            "plan": plan.pk,
            "acceptor": acceptor.pk,
            "donor_site": live_site.pk,
            "anchor_text": "Leaf shop",
            "placement_type": "homepage",
        },
    )
    assert r.status_code == 400 and "health check" in str(r.json())
    Site.objects.filter(pk=live_site.pk).update(last_health={"ok": True})
    r = c.post("/api/link-placement/placements/", {"plan": plan.pk, "acceptor": hidden.pk, "donor_site": live_site.pk,
                                                   "anchor_text": "x", "placement_type": "homepage"})  # fmt: skip
    assert r.status_code == 400 and "acceptor" in r.json()


def test_the_donor_list_asks_the_database_the_same_whatever_the_number_of_sites(admin, make_site):
    from django.db import connection
    from django.test.utils import CaptureQueriesContext

    def queries():
        with CaptureQueriesContext(connection) as q:
            assert api(admin).get("/api/link-placement/donors/?all=1").status_code == 200
        return len(q)

    for i in range(2):
        make_site(f"few{i}.test")
    few = queries()
    for i in range(10):
        make_site(f"many{i}.test")
    assert queries() == few  # not a query a site: 5 000 sites took 2 s


def test_admins_write_acceptors_with_safe_urls(admin):
    c = api(admin)
    r = c.post("/api/link-placement/acceptors/", {"name": "Lab", "target_url": "http://192.168.1.10/"})
    assert r.status_code == 400 and "public" in str(r.json())
    r = c.post("/api/link-placement/acceptors/", {"name": "Shop", "target_url": "https://Shop.Example.com/x",
                                                  "topic": "tea"})  # fmt: skip
    assert r.status_code == 201 and r.json()["domain"] == "shop.example.com"


def test_the_prompts_are_in_the_prompt_manager(admin):
    rows = api(admin).get("/api/ai-generator/prompts/").json()
    link = {r["purpose"]: r for r in rows if r["purpose"].startswith("link_")}
    assert set(link) == {"link_homepage", "link_existing_page", "link_new_page"}
    assert all(r["template"] and r["default_template"] == r["template"] for r in link.values())
    assert PromptPreset.objects.get(purpose="link_new_page").published().number == 1


def test_placements_on_an_ai_site_survive_its_checked_deploy(make_site, operator, admin, acceptor, settings,
                                                             tmp_path):  # fmt: skip
    """An AI site's deploy rebuilds its approved release and compares it file by file with the preview; the
    placements come after that check, so a placement neither breaks it nor is lost by it."""
    from decimal import Decimal

    from apps.aigen import services as aigen
    from apps.aigen.models import GenerationSpec
    from apps.projects.access import default_project

    settings.AIGEN_PREVIEW_ROOT = tmp_path / "aigen"
    settings.AIGEN_BATCH_MIN_PAGES = 1000
    site = make_site("ai.test")
    site.domain.project = default_project(operator)
    site.domain.save()
    spec = GenerationSpec.objects.create(site=site, owner=admin, brand_name="Hair Notes", topic="hair care",
                                         page_target=10, primary_locale="en-US", countries=["US"],
                                         budget_cap_usd=Decimal("20"))  # fmt: skip
    run = aigen.start_run(spec, admin, "k1")
    run.refresh_from_db()
    aigen.approve_pages([(p, p.current_revision_id) for p in run.pages.filter(current_revision__isnull=False)], admin)
    release = aigen.build_preview(run, admin)
    aigen.approve_release(release, admin, release.content_hash)
    run.refresh_from_db()
    assert aigen.deploy(run, admin).status == Job.Status.SUCCEEDED
    site.refresh_from_db()

    placement = new_placement(operator, site, acceptor, placement_type="new_page", new_page_topic="Hair tools")
    assert prepare(operator, placement)["status"] == "ready_for_review"
    assert publish(admin, placement)["status"] == "published"
    assert run_job(create_job("redeploy_site", site).pk).status == Job.Status.SUCCEEDED, "the AI check still passes"
    assert "Leaf shop</a>" in node_file(settings, site, "hair-tools/index.html")


def test_a_text_wrapper_with_a_chrome_like_class_is_still_text():
    page = PAGE.replace('<div class="prose">', '<div class="entry-content share-enabled">')
    assert [s["heading"] for s in markup.analyze(page)["sections"]] == ["", "Green tea", "Black tea"]


def test_deleting_a_site_takes_its_placements_with_it(live_site, acceptor, operator, admin):
    from apps.deploy.services import delete_site

    placement = new_placement(operator, live_site, acceptor)
    prepare(operator, placement)
    publish(admin, placement)
    delete_site(Site.objects.get(pk=live_site.pk), admin)
    assert not Placement.objects.exists() and Acceptor.objects.filter(pk=acceptor.pk).exists()


def test_settings_labels_well_formed(admin):
    c = api(admin)
    assert LinkPlacementSettings.current().link_rel == "", "links are dofollow by default"
    bad = c.put("/api/link-placement/settings/", {"disclosure_labels": {"advertisement": "Ad"}}, format="json")
    assert bad.status_code == 400
    r = c.put("/api/link-placement/settings/", {"disclosure_labels": {"advertisement": {"uk": "Реклама!"}},
                                                "max_parallel": 3}, format="json")  # fmt: skip
    assert r.status_code == 200 and r.json()["max_parallel"] == 3
    from apps.linkplacement.writing import disclosure_label

    assert disclosure_label("advertisement", "uk-UA") == "Реклама!" and disclosure_label("sponsored", "pl") == (
        "Materiał sponsorowany")  # fmt: skip


# --- v1.1: duplicates, page detection, layout, bulk, navigation, versioning, link metadata ---------------


def create(user, site, acceptor, **fields):
    plan = fields.pop("plan", None) or AnchorPlan.objects.create(name="Plan", created_by=user)
    body = {"plan": plan.pk, "acceptor": acceptor.pk, "donor_site": site.pk, "anchor_text": "Leaf shop",
            "placement_type": "homepage", **fields}  # fmt: skip
    return api(user).post("/api/link-placement/placements/", body, format="json")


def test_the_same_placement_twice_needs_a_confirmation(live_site, acceptor, operator):
    assert create(operator, live_site, acceptor).status_code == 201
    again = create(operator, live_site, acceptor, anchor_text="leaf SHOP ")
    assert again.status_code == 400 and "same acceptor, anchor and page" in again.json()["duplicate"][0]
    other_page = create(operator, live_site, acceptor, placement_type="existing_page",
                        source_page_url="/guides/green-tea/")  # fmt: skip
    assert other_page.status_code == 201, "the same acceptor on another page is not a duplicate"
    confirmed = create(operator, live_site, acceptor, confirm_duplicate=True)
    assert confirmed.status_code == 201 and confirmed.json()["duplicate_confirmed_at"]
    assert AuditLog.objects.filter(details__action="link_placement_duplicate_confirmed").count() == 1


def test_the_live_html_counts_links_made_outside_the_module(live_site, acceptor, operator, admin, settings):
    placement = new_placement(operator, live_site, acceptor)
    prepare(operator, placement)
    publish(admin, placement)
    r = create(operator, live_site, acceptor, anchor_text="another anchor")
    reasons = " | ".join(r.json()["duplicate"])
    assert f"#{placement.pk} already links this page" in reasons
    # a link put into a page by hand, which no placement knows about
    page = (
        settings.LOCAL_DEPLOY_ROOT / live_site.server.name / "sites" / "tea.test" / "current" / "guides" / "green-tea"
    )
    html = (page / "index.html").read_text()
    (page / "index.html").write_text(
        html.replace("</main>", '<p><a href="https://leaf.example/shop">by hand</a></p></main>')
    )
    r = create(operator, live_site, acceptor, placement_type="existing_page", source_page_url="/guides/green-tea/")
    assert r.status_code == 400 and "already links to the acceptor with “by hand”" in r.json()["duplicate"][0]


def test_a_link_already_in_the_source_blocks_the_preview_unless_confirmed(make_site, operator, acceptor, settings):
    from apps.projects.access import default_project
    from apps.sites.models import Article, SiteCategory

    site = make_site("tea.test")
    site.domain.project = default_project(operator)
    site.domain.save()
    cat = SiteCategory.objects.create(site=site, name="Guides", slug="guides")
    Article.objects.create(
        site=site,
        category=cat,
        title="Green tea",
        slug="green-tea",
        status="approved",
        body_html='<p>Buy at <a href="https://leaf.example/shop/">Leaf</a>. ' + "Tea. " * 80 + "</p>",
    )
    assert run_job(create_job("launch_site", site).pk).status == Job.Status.SUCCEEDED
    plan = AnchorPlan.objects.create(name="P", created_by=operator)
    placement = Placement.objects.create(plan=plan, acceptor=acceptor, donor_site=site, anchor_text="Leaf shop",
                                         placement_type="existing_page", source_page_url="/guides/green-tea/",
                                         created_by=operator)  # made before the link was there  # fmt: skip
    detail = prepare(operator, placement)
    blocker = next(c for c in detail["current"]["checks"] if c["code"] == "already_linked")
    assert not blocker["ok"] and "“Leaf”" in blocker["detail"]
    assert "The preview has problems" in detail["error"]
    assert api(operator).post(f"/api/link-placement/placements/{placement.pk}/submit/").status_code == 400
    Placement.objects.filter(pk=placement.pk).update(duplicate_confirmed_at="2026-10-23T00:00:00Z")
    detail = prepare(operator, placement)
    assert next(c for c in detail["current"]["checks"] if c["code"] == "already_linked")["ok"]


def test_smart_page_detection(live_site, acceptor, operator):
    c = api(operator)
    found = c.post("/api/link-placement/page-check/", {"donor_site": live_site.pk,
                                                       "url": "https://tea.test/guides/green-tea/"}).json()  # fmt: skip
    assert found["exists"] and found["suggest"] == "existing_page" and "Green tea" in found["title"]
    missing = c.post("/api/link-placement/page-check/", {"donor_site": live_site.pk, "url": "/oolong-guide/"}).json()
    assert not missing["exists"] and missing["suggest"] == "new_page" and missing["topic"] == "Oolong guide"
    assert not Placement.objects.exists(), "detecting never makes anything"
    r = create(operator, live_site, acceptor, placement_type="existing_page", source_page_url="/oolong-guide/")
    assert r.status_code == 400 and "create it as a new page" in r.json()["source_page_url"][0]
    r = create(operator, live_site, acceptor, placement_type="new_page", new_page_topic="Tea",
               new_page_path="/guides/green-tea/")  # fmt: skip
    assert r.status_code == 400 and "place the link on it" in r.json()["new_page_path"][0]
    r = create(operator, live_site, acceptor, placement_type="new_page", new_page_topic="Oolong guide",
               new_page_path="https://tea.test/oolong-guide")  # fmt: skip
    assert r.status_code == 201 and r.json()["new_page_path"] == "/oolong-guide/"
    other = api(User.objects.create_user("stranger", is_staff=True))
    assert other.post("/api/link-placement/page-check/", {"donor_site": live_site.pk, "url": "/"}).status_code == 404


def test_a_new_page_is_made_at_the_address_asked_for(live_site, acceptor, operator, admin, settings):
    r = create(operator, live_site, acceptor, placement_type="new_page", new_page_topic="Oolong guide",
               new_page_path="/oolong-guide/")  # fmt: skip
    placement = Placement.objects.get(pk=r.json()["id"])
    assert prepare(operator, placement)["current"]["change"]["path"] == "/oolong-guide/"
    assert publish(admin, placement)["status"] == "published"
    assert "Leaf shop</a>" in node_file(settings, live_site, "oolong-guide/index.html")


def test_layout_is_kept_and_anything_more_is_a_blocker(live_site, acceptor, operator, admin, monkeypatch):
    from apps.linkplacement import checks

    assert checks.one_insertion("<a><b></b></a>", "<a><b></b><i>x</i></a>") == "<i>x</i>"
    assert checks.one_insertion("<a><b></b></a>", "<a class=x><b></b><i>x</i></a>") is None
    placement = new_placement(operator, live_site, acceptor, placement_type="new_page", new_page_topic="Oolong")
    codes = {c["code"]: c["ok"] for c in prepare(operator, placement)["current"]["checks"]}
    assert codes["minimal_change"] and codes["layout"] and codes["header_kept"] and codes["footer_kept"]
    out = publish(admin, placement)
    assert {c["code"]: c["ok"] for c in out["verifications"][0]["checks"]}["css"], "live: the home page's styles"

    real = markup.insert_block
    monkeypatch.setattr(
        markup,
        "insert_block",
        lambda page, change: (
            real(page, change)[0].replace("<head>", '<head><link rel="stylesheet" href="/evil.css">'),
            "heading",
        ),
    )
    other = new_placement(operator, live_site, Acceptor.objects.create(name="B", target_url="https://b.example/"))
    detail = prepare(operator, other)
    minimal = next(c for c in detail["current"]["checks"] if c["code"] == "minimal_change")
    assert not minimal["ok"] and "index.html" in minimal["detail"] and "problems" in detail["error"]


def test_menus(live_site, acceptor, operator, admin, settings):
    footer = new_placement(operator, live_site, acceptor, placement_type="new_page", new_page_topic="Oolong")
    prepare(operator, footer)
    publish(admin, footer)
    home = node_file(settings, live_site)
    assert (
        home[home.index("<footer") :].count('href="/oolong/"') == 1
        and 'href="/oolong/"' not in home[: home.index("<footer")]
    )
    assert run_job(create_job("redeploy_site", live_site).pk).status == Job.Status.SUCCEEDED
    assert node_file(settings, live_site).count('href="/oolong/"') == 1, "never twice in a menu"

    second = Acceptor.objects.create(name="B", target_url="https://b.example/")
    none = new_placement(operator, live_site, second, placement_type="new_page", new_page_topic="Puer",
                         nav_placement="none")  # fmt: skip
    detail = prepare(operator, none)
    assert detail["current"]["change"]["nav"] == "none" and "navigation" not in {
        c["code"] for c in detail["current"]["checks"]
    }
    publish(admin, none)
    assert 'href="/puer/"' not in node_file(settings, live_site), "no menu change"

    header = new_placement(operator, live_site, Acceptor.objects.create(name="C", target_url="https://c.example/"),
                           placement_type="new_page", new_page_topic="Matcha", nav_placement="header")  # fmt: skip
    detail = prepare(operator, header)
    codes = {c["code"]: c for c in detail["current"]["checks"]}
    assert codes["navigation"]["ok"] and codes["menu_duplicates"]["ok"] and codes["menu_names"]["ok"]
    assert publish(admin, header)["status"] == "published"
    home = node_file(settings, live_site)
    assert home[: home.index("</header>")].count('href="/matcha/"') == 1


def test_restoring_an_earlier_revision(live_site, acceptor, operator, admin, settings):
    placement = new_placement(operator, live_site, acceptor)
    first = prepare(operator, placement)["current"]["change"]["text"]
    c = api(operator)
    c.post(f"/api/link-placement/placements/{placement.pk}/edit/", {"text": "A second text about Leaf shop here."},
           format="json")  # fmt: skip
    publish(admin, placement)
    assert "A second text" in node_file(settings, live_site)
    r = c.post(f"/api/link-placement/placements/{placement.pk}/restore/", {"revision": 1}, format="json")
    assert r.status_code == 200 and r.json()["current"]["number"] == 3 and r.json()["current"]["note"] == "Restored r1"
    assert r.json()["current"]["change"]["text"] == first and r.json()["in_site"], "r2 stays live until r3 is deployed"
    assert c.post(f"/api/link-placement/placements/{placement.pk}/restore/", {"revision": 3}).status_code == 400
    out = publish(admin, placement)
    live = node_file(settings, live_site)
    assert out["published_revision_number"] == 3 and first.split("Leaf shop")[0] in live and "A second" not in live


def test_link_metadata_and_editorial_links(live_site, acceptor, operator, admin, settings):
    plain = Placement.objects.get(pk=create(operator, live_site, acceptor).json()["id"])
    link = api(operator).get(f"/api/link-placement/placements/{plain.pk}/").json()["link"]
    assert link == {
        "kind": "editorial",
        "type": "homepage",
        "target_url": "https://leaf.example/shop/",
        "anchor": "Leaf shop",
        "page": "/",
        "rel": "",
        "label": "",
        "paid": False,
    }
    editorial = create(operator, live_site, Acceptor.objects.create(name="Wiki", target_url="https://wiki.example/tea"),
                       anchor_text="tea history", link_kind="editorial", placement_type="existing_page",
                       source_page_url="/guides/green-tea/")  # fmt: skip
    placement = Placement.objects.get(pk=editorial.json()["id"])
    FakeProvider.script = [lambda r: {**answers.fake_insert(r.context), "disclosure_required": False}]
    detail = prepare(operator, placement)
    assert detail["status"] == "ready_for_review", detail["error"]
    assert (
        "paid placement" not in FakeProvider.calls[0].system and "independent editorial" in FakeProvider.calls[0].system
    )
    assert detail["current"]["change"]["rel"] == "" and detail["current"]["change"]["label"] == ""
    out = publish(admin, placement)
    assert out["status"] == "published", out["error"]
    page = node_file(settings, live_site, "guides/green-tea/index.html")
    assert '<a href="https://wiki.example/tea">tea history</a>' in page and "<small>" not in page
    assert out["link"]["rel"] == "" and out["link"]["page"] == "/guides/green-tea/" and not out["link"]["paid"]


CSV = """acceptor,anchor,donor,type,page_url,topic,nav
Leaf shop,Leaf shop,tea.test,homepage,,,
https://leaf.example/shop/,tea shop,tea.test,existing_page,/guides/green-tea/,,
Leaf shop,Leaf guide,tea.test,new_page,,Oolong,footer
"""


def test_csv_import_is_checked_whole_then_made_and_prepared(live_site, acceptor, operator, admin):
    plan = AnchorPlan.objects.create(name="Bulk", created_by=operator)
    c = api(operator)
    url = f"/api/link-placement/plans/{plan.pk}/import/"
    bad = CSV + "Nope,x,tea.test,homepage,,,\nLeaf shop,x,other.test,homepage,,,\nLeaf shop,y,tea.test,page,/none/,,\n"
    r = c.post(url, {"csv": bad}, format="json").json()
    assert (
        not r["applied"]
        and r["errors"] == 3
        and [row["ok"] for row in r["rows"]] == [True, True, True, False, False, False]
    )
    assert "acceptor" in r["rows"][3]["errors"] and "donor" in r["rows"][4]["errors"]
    assert "create it as a new page" in r["rows"][5]["errors"]["source_page_url"]
    assert not Placement.objects.exists(), "a dry run makes nothing"
    twice = CSV + "Leaf shop,Leaf shop,tea.test,home,,,\n"
    r = c.post(url, {"csv": twice, "dry_run": False}, format="json").json()
    assert not r["applied"] and r["duplicates"] == 1 and "the same as line 2" in r["rows"][3]["duplicates"][0]["reason"]
    r = c.post(url, {"csv": CSV, "dry_run": True}, format="json").json()
    assert all(row["ok"] for row in r["rows"]) and not r["applied"]
    r = c.post(url, {"csv": CSV, "dry_run": False, "run": True}, format="json").json()
    assert r["applied"] and len(r["created"]) == 3 and r["started"] == 3
    statuses = {p.anchor_text: p.status for p in Placement.objects.filter(plan=plan)}
    assert set(statuses.values()) == {"ready_for_review"}, statuses


def test_bulk_jobs_on_one_site_wait_their_turn_and_all_finish(live_site, acceptor, operator):
    LinkPlacementSettings.objects.update_or_create(pk=1, defaults={"max_parallel": 5, "max_per_site": 1})
    busy = new_placement(operator, live_site, Acceptor.objects.create(name="Busy", target_url="https://busy.example/"))
    Placement.objects.filter(pk=busy.pk).update(status=S.GENERATING)
    plan = AnchorPlan.objects.create(name="Bulk", created_by=operator)
    r = api(operator).post(f"/api/link-placement/plans/{plan.pk}/import/",
                           {"csv": CSV, "dry_run": False, "run": True}, format="json").json()  # fmt: skip
    placements = list(Placement.objects.filter(plan=plan))
    assert r["started"] == 3 and all(p.status == S.QUEUED and p.job.status == Job.Status.WAITING for p in placements)
    Placement.objects.filter(pk=busy.pk).update(status=S.FAILED)
    for p in placements:  # the queue retries them one after another
        assert run_job(p.job_id).status == Job.Status.SUCCEEDED
    assert {p.status for p in Placement.objects.filter(plan=plan)} == {S.READY_FOR_REVIEW}


def test_a_new_page_is_known_by_the_build_not_by_a_mark_in_it(tmp_path):
    from apps.linkplacement import overlay

    (tmp_path / "guide").mkdir()
    (tmp_path / "guide" / "index.html").write_text(PAGE)
    (tmp_path / "taken").mkdir()
    (tmp_path / "taken" / "index.html").write_text(PAGE)
    change = {"kind": "new_page", "path": "/oolong/", "title": "Oolong", "meta_description": "About oolong",
              "nav_label": "Oolong", "nav": "none", "anchor": "Leaf & Co", "url": "https://leaf.example/",
              "rel": "", "label": "", "template_file": "guide/index.html", "classes": {},
              "blocks": [{"type": "paragraph", "level": 0, "text": "Leaf & Co sells it.", "items": []}]}  # fmt: skip
    first = overlay.apply_change(tmp_path, change, 5, base_url="https://tea.test", host="tea.test")
    assert not first.problems and overlay.placement_pages(tmp_path) == {"oolong/index.html": 5}
    page = (tmp_path / "oolong" / "index.html").read_text()
    assert "pbnify" not in page and "data-lp" not in page, "the public page says nothing about whose it is"
    again = overlay.apply_change(tmp_path, change, 5, base_url="https://tea.test", host="tea.test")
    assert not again.problems, "applying its own page again is fine"
    other = overlay.apply_change(tmp_path, change, 6, base_url="https://tea.test", host="tea.test")
    assert other.problems == ["/oolong/ is already a page of the site"], "another placement's page is not taken"
    clash = overlay.apply_change(tmp_path, {**change, "path": "/taken/"}, 5, base_url="https://tea.test",
                                 host="tea.test")  # fmt: skip
    assert clash.problems == ["/taken/ is already a page of the site"], "nor is the site's own"
    assert overlay.REGISTRY.startswith("."), "a dot-file: the node never serves it"


def test_a_migrated_site_is_a_donor_once_its_build_is_approved(admin, make_site):
    from django.db import connection
    from django.test.utils import CaptureQueriesContext

    from apps.linkplacement.donors import buildable, rows
    from apps.migration.models import MigrationJob

    def migrated(name, approved=""):
        site = make_site(name)
        Site.objects.filter(pk=site.pk).update(kind=Site.Kind.MIGRATED)
        MigrationJob.objects.create(site=site, source_url=f"https://old-{name}/", source_host=f"old-{name}",
                                    artifact_hash="a" * 64, approved_hash=approved)  # fmt: skip
        site.refresh_from_db()
        return site

    waiting, approved = migrated("wait.test"), migrated("ok.test", "a" * 64)
    assert buildable(waiting) == "the migration's build is not approved", "not the brand it never has"
    assert buildable(approved) == ""

    def queries():
        with CaptureQueriesContext(connection) as q:
            found = {r["domain"]: r["problems"] for r in rows(Site.objects.all())}
        return len(q), found

    few, found = queries()
    assert "the migration's build is not approved" in found["wait.test"]
    assert not [p for p in found["ok.test"] if "approved" in p or "brand" in p]
    for i in range(5):
        migrated(f"m{i}.test", "a" * 64)
    assert queries()[0] == few, "the migration comes with the site, not a query a site"
