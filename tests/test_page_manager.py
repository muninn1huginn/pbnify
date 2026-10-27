"""The Page Manager (apps.aigen.services.pages, through the Visual Editor's API): an AI site's pages added, copied,
given another address (links rewritten, a redirect proposed when it goes live), put in or out of the menu, archived
and restored; every change in the site only with the next release."""

import pytest

from apps.aigen.models import GeneratedPage, SiteBlueprint, SiteRelease
from apps.core.models import Job
from apps.redirects.models import RedirectRule

from . import test_cms as cms

pytestmark = pytest.mark.django_db
admin, operator, ai_run = cms.admin, cms.operator, cms.ai_run
api = cms.api


def url(site, what=""):
    return f"/api/sites/{site.pk}/visual-editor/{what}"


def listing(c, site):
    return {p["path"]: p for p in c.get(url(site, "pages/")).json()["pages"]}


def act(c, site, action, path, **data):
    return c.post(url(site, f"pages/{action}/?path={path}"), data, format="json")


def publish(c, site):
    r = c.post(f"/api/sites/{site.pk}/content/publish/", {}, format="json")
    assert r.status_code == 200 and "job" in r.json(), r.json()
    assert Job.objects.get(pk=r.json()["job"]).status == Job.Status.SUCCEEDED


def edit(c, site, path, change):
    doc = c.get(url(site, f"page/?path={path}")).json()
    doc["blocks"] = change(doc["blocks"])
    r = c.put(url(site, f"page/?path={path}"), {"document": doc, "base": doc["revision"]}, format="json")
    assert r.status_code == 200, r.json()


def test_a_new_page_in_the_menu_is_in_the_site_with_the_next_release(ai_run, admin, settings):
    site = ai_run.site
    c = api(admin)
    before = listing(c, site)
    assert {p["page_type"] for p in before.values()} >= {"home", "category", "article"}
    publish(c, site)
    assert SiteRelease.objects.filter(run=ai_run, status=SiteRelease.Status.DEPLOYED).exists()

    r = c.post(url(site, "pages/"), {"title": "Наші   послуги", "page_type": "custom", "slug": "services",
                                     "in_menu": True}, format="json")  # fmt: skip
    assert r.status_code == 201, r.json()
    path = r.json()["path"]
    # not written yet: the whole site is published without it, and says so; asked for by itself, it is refused
    left = c.post(f"/api/sites/{site.pk}/content/publish/", {}, format="json").json()
    assert left["left_out"] == [path]
    assert c.post(f"/api/sites/{site.pk}/content/publish/", {"paths": [path]}, format="json").status_code == 400
    edit(c, site, path, lambda blocks: [{**blocks[0], "text": "Ми доглядаємо волосся. " * 40}])
    assert path == "/services/"
    row = listing(c, site)[path]
    assert row["title"] == "Наші послуги" and row["in_menu"] and not row["live"] and row["status"] != "archived"
    assert SiteBlueprint.objects.filter(run=ai_run).first().author_kind == "operator", "the menu: a new version"
    assert not SiteRelease.objects.filter(run=ai_run, status=SiteRelease.Status.APPROVED).exists()
    assert c.get(url(site, f"page/?path={path}")).status_code == 200, "opened in the editor like any page"

    publish(c, site)
    site.refresh_from_db()
    assert "Ми доглядаємо волосся." in cms.node_file(settings, site, "services/index.html")
    assert 'href="/services/"' in cms.node_file(settings, site, "index.html"), "in the main menu"
    assert listing(c, site)[path]["live"]

    for bad in ({"title": "", "page_type": "custom"}, {"title": "X", "page_type": "home"},
                {"title": "X", "page_type": "article", "category_id": "nosuch"}):  # fmt: skip
        assert c.post(url(site, "pages/"), bad, format="json").status_code == 400, bad
    taken = c.post(url(site, "pages/"), {"title": "Assets", "page_type": "custom", "slug": "assets"}, format="json")
    assert taken.status_code == 201 and taken.json()["path"] != "/assets/", "the site's own folder is not a page's"
    cat = next(p for p in before.values() if p["page_type"] == "category")
    article = c.post(url(site, "pages/"), {"title": "Нова стаття", "page_type": "article",
                                           "category_id": cat["category_id"]}, format="json").json()  # fmt: skip
    assert article["path"].startswith(cat["path"]), "an article lives under its category"


def test_a_copy_has_its_own_address_and_block_ids(ai_run, admin):
    site = ai_run.site
    c = api(admin)
    original = next(p for p in listing(c, site).values() if p["page_type"] == "article")
    r = act(c, site, "duplicate", original["path"])
    assert r.status_code == 200, r.json()
    copy = c.get(url(site, f"page/?path={r.json()['path']}")).json()
    source = c.get(url(site, f"page/?path={original['path']}")).json()
    assert r.json()["path"].rstrip("/").endswith("-copy") and copy["title"].endswith("(copy)")
    assert [b.get("text") for b in copy["blocks"]] == [b.get("text") for b in source["blocks"]]
    assert not {b["id"] for b in copy["blocks"]} & {b["id"] for b in source["blocks"]}, "a style class is per id"
    home = next(p for p in listing(c, site).values() if p["page_type"] == "home")
    assert act(c, site, "duplicate", home["path"]).status_code == 400


def test_a_new_address_rewrites_the_links_to_it_and_proposes_a_redirect_when_it_goes_live(ai_run, admin):
    site = ai_run.site
    c = api(admin)
    pages = listing(c, site)
    target = next(p for p in pages.values() if p["page_type"] == "article")
    source = next(p for p in pages.values() if p["page_type"] == "article" and p["path"] != target["path"])
    link = f'<a href="{target["path"]}#top">Read</a>'
    edit(c, site, source["path"], lambda blocks: [*blocks, {"id": "blink0001", "type": "paragraph", "text": "Read",
                                                             "html": link}])  # fmt: skip
    assert source["path"] in listing(c, site)[target["path"]]["linked_from"]
    publish(c, site)

    used = (target["path"], source["path"])
    sibling = next(p for p in pages.values() if p["page_type"] == "article" and p["path"] not in used)
    for bad in ("", "assets", sibling["slug"], target["slug"]):
        assert act(c, site, "slug", target["path"], slug=bad).status_code == 400, bad
    r = act(c, site, "slug", target["path"], slug="new-address")
    assert r.status_code == 200, r.json()
    new = r.json()["path"]
    assert new.endswith("/new-address/") and r.json()["moved"] == {target["path"]: new}
    assert r.json()["pages_rewritten"] == 1
    linking = next(b for b in c.get(url(site, f"page/?path={source['path']}")).json()["blocks"]
                   if b["id"] == "blink0001")  # fmt: skip
    assert f'href="{new}#top"' in linking["html"], "the link follows, its fragment kept"
    assert not RedirectRule.objects.filter(site=site).exists(), "nothing proposed before the release goes live"

    publish(c, site)
    rule = RedirectRule.objects.get(site=site, source_path=target["path"])
    assert rule.state == RedirectRule.State.DRAFT and rule.origin == "ai_rename" and new in rule.destination_url


def test_a_category_moves_its_articles(ai_run, admin):
    site = ai_run.site
    c = api(admin)
    pages = listing(c, site)
    cat = next(p for p in pages.values() if p["page_type"] == "category")
    articles = [p for p in pages.values() if p["page_type"] == "article" and p["category_id"] == cat["category_id"]]
    r = act(c, site, "slug", cat["path"], slug="renamed-category")
    assert r.status_code == 200
    assert len(r.json()["moved"]) == 1 + len(articles)
    assert all(p.startswith("/renamed-category/") for p in r.json()["moved"].values())
    assert act(c, site, "slug", next(p for p in pages.values() if p["page_type"] == "home")["path"],
               slug="start").status_code == 400  # fmt: skip


def test_an_archived_page_leaves_the_site_its_links_are_broken_a_redirect_is_proposed_and_it_comes_back(
    ai_run, admin, settings
):
    site = ai_run.site
    c = api(admin)
    pages = listing(c, site)
    home = next(p for p in pages.values() if p["page_type"] == "home")
    cat = next(p for p in pages.values() if p["page_type"] == "category")
    gone = next(p for p in pages.values() if p["page_type"] == "article")
    other = next(p for p in pages.values() if p["page_type"] == "article" and p["path"] != gone["path"])
    edit(c, site, other["path"], lambda blocks: [*blocks, {"id": "bcta00001", "type": "cta", "text": "Read",
                                                            "href": gone["path"]}])  # fmt: skip
    assert act(c, site, "menu", gone["path"], on=True).json()["changed"]
    publish(c, site)
    assert listing(c, site)[gone["path"]]["live"]

    assert act(c, site, "archive", home["path"]).status_code == 400, "the home page stays"
    assert act(c, site, "archive", cat["path"]).status_code == 400, "a category with articles stays"
    assert act(c, site, "archive", gone["path"], redirect_to="/nosuch/").status_code == 400
    refused = act(c, site, "archive", gone["path"])
    assert refused.status_code == 400 and other["path"] in str(refused.json()), "linked to: where should links lead"
    r = act(c, site, "archive", gone["path"], redirect_to=home["path"])
    assert r.status_code == 200 and len(r.json()["redirects"]) == 1 and r.json()["pages_rewritten"] == 1, r.json()
    rule = RedirectRule.objects.get(pk=r.json()["redirects"][0])
    assert rule.source_path == gone["path"] and rule.state == RedirectRule.State.DRAFT
    now = listing(c, site)
    assert now[gone["path"]]["archived"] and not now[gone["path"]]["in_menu"]
    assert now[other["path"]]["broken_links"] == [], "its link leads to the home page now"
    cta = next(b for b in c.get(url(site, f"page/?path={other['path']}")).json()["blocks"] if b["id"] == "bcta00001")
    assert cta["href"] == home["path"]
    content = c.get(f"/api/sites/{site.pk}/content/").json()["pages"]
    assert gone["path"] not in {p["path"] for p in content}, "out of Content's list"
    assert c.put(url(site, f"page/?path={gone['path']}"), {
        "document": c.get(url(site, f"page/?path={gone['path']}")).json(), "base": None}, format="json"
    ).status_code == 400  # fmt: skip
    publish(c, site)
    release = SiteRelease.objects.filter(run=ai_run, status=SiteRelease.Status.DEPLOYED).first()
    assert gone["logical_id"] not in {p["logical_id"] for p in release.manifest["pages"]}
    assert any(x["why"] == "archived" for x in release.manifest["excluded"])

    assert act(c, site, "restore", gone["path"]).status_code == 200
    assert not listing(c, site)[gone["path"]]["archived"]
    assert act(c, site, "restore", gone["path"]).status_code == 400, "not archived any more"
    assert GeneratedPage.objects.filter(run=ai_run, archived_at__isnull=False).count() == 0
    assert c.post(url(site, "pages/nosuch/?path=/"), {}, format="json").status_code == 404


def test_the_canvas_shows_a_page_qa_keeps_out_of_the_release(ai_run, admin):
    """A page is written on the canvas: one that QA does not pass yet (a new one, one edited into a blocker) is
    there, while a release leaves it out."""
    from apps.aigen import services as aigen
    from apps.cms.ai import AiSource, preview_root

    site = ai_run.site
    c = api(admin)
    path = c.post(url(site, "pages/"), {"title": "Draft page", "page_type": "custom", "slug": "draft"},
                  format="json").json()["path"]  # fmt: skip
    page = GeneratedPage.objects.get(run=ai_run, slug="draft")
    assert any(i["severity"] == "blocker" for i in page.qa["issues"])
    assert page.logical_id not in {p["logical_id"] for p in aigen.release_manifest(ai_run)["pages"]}
    build = AiSource(site)._preview(editor=True, serve=lambda _site, name: name)  # the canvas's build, by name
    assert (preview_root(site) / build / path.strip("/") / "index.html").is_file(), "on the canvas, to be written"
