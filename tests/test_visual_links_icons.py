"""The Visual Editor's link (to a page of the site or another site, its rel chosen), icon (one of a fixed set, drawn
inline, with its words) and navigation (links to pages of the site), and the wider styles of a block's place (height,
overflow, a relative or sticky position and its layer) and of a section (a row or a column instead of columns):
checked, built in the site's own markup and classes, read by QA, kept by the Content editor and the assistant."""

import re

import pytest

from apps.aigen.builder import element_classes
from apps.aigen.validation import check_content
from apps.builder import blockstyle
from apps.cms.blocks import from_html, to_html
from apps.core.models import Job
from apps.visualeditor.assistant import contract

from . import test_cms as cms

pytestmark = pytest.mark.django_db
admin, ai_run = cms.admin, cms.ai_run
api = cms.api

BLOCKS = [
    {"id": "blink0001", "type": "link", "text": "The study", "href": "https://example.org/study", "rel": "nofollow"},
    {"id": "blink0002", "type": "link", "text": "About us", "href": "/", "rel": ""},
    {"id": "bicon0001", "type": "icon", "icon": "truck", "text": "Delivery in two days", "size": "lg"},
    {"id": "bnav00001", "type": "navigation", "text": "On this page",
     "links": [{"text": "Home", "href": "/"}, {"text": "Start", "href": "/"}]},
]  # fmt: skip


def url(site, what=""):
    return f"/api/sites/{site.pk}/visual-editor/{what}"


def test_they_are_checked_by_their_fields():
    assert check_content({"title": "T", "blocks": [dict(b) for b in BLOCKS]}) == []
    for bad in ({**BLOCKS[0], "href": "http://example.org/"}, {**BLOCKS[0], "href": "javascript:alert(1)"},
                {**BLOCKS[0], "rel": "noreferrer"}, {**BLOCKS[0], "text": ""}, {**BLOCKS[2], "icon": "skull"},
                {**BLOCKS[2], "size": "xl"}, {**BLOCKS[3], "links": []},
                {**BLOCKS[3], "links": [{"text": "Out", "href": "https://example.org/"}]},
                {**BLOCKS[3], "links": [{"text": "A", "href": "/"}] * 13}):  # fmt: skip
        assert check_content({"title": "T", "blocks": [bad]}), bad


def test_the_new_styles_are_checked_and_written():
    good = {"base": {"height": "320px", "overflow": "hidden", "position": "sticky", "top": "0", "z_index": "10"}}
    assert blockstyle.check(good) == []
    css = blockstyle.css([{"id": "b1234567", "style": good}], "s")
    assert "height:320px" in css and "position:sticky" in css and "z-index:10" in css and "top:0" in css
    for bad in ({"base": {"position": "fixed"}}, {"base": {"position": "absolute"}}, {"base": {"z_index": "9999"}},
                {"base": {"overflow": "scroll"}}, {"base": {"direction": "row"}}):  # fmt: skip
        assert blockstyle.check(bad), bad
    row = {"base": {"columns": "3", "direction": "row", "wrap": "wrap"}, "mobile_p": {"direction": "column"}}
    assert blockstyle.check(row, layout=True) == []
    css = blockstyle.css([{"id": "b7654321", "type": "section", "style": row}], "s")
    assert "display:grid;grid-template-columns:repeat(3,minmax(0,1fr));display:flex;flex-direction:row" in css
    assert "@media (max-width:479px){" in css and "display:flex;flex-direction:column" in css


def test_the_content_editor_keeps_them_whole():
    plain = [{k: v for k, v in b.items() if k != "id"} for b in BLOCKS]
    assert from_html(to_html(plain)) == plain
    assert from_html('<p data-block="icon" data-icon="skull">x</p>') == [], "an icon not of the set is dropped"


def test_they_are_built_in_the_sites_markup_and_their_links_checked(ai_run, admin, settings):
    site = ai_run.site
    c = api(admin)
    path = next(p for p in c.get(url(site)).json()["pages"] if p["page_type"] == "article")["path"]
    doc = c.get(url(site, f"page/?path={path}")).json()
    r = c.put(url(site, f"page/?path={path}"), {"document": {**doc, "blocks": [*doc["blocks"], *BLOCKS]},
                                                 "base": doc["revision"]}, format="json")  # fmt: skip
    assert r.status_code == 200, r.json()
    published = c.post(f"/api/sites/{site.pk}/content/publish/", {}, format="json").json()
    assert Job.objects.get(pk=published["job"]).status == Job.Status.SUCCEEDED, published
    site.refresh_from_db()
    built = cms.node_file(settings, site, path.strip("/") + "/index.html")
    assert '<p><a href="https://example.org/study" rel="nofollow">The study</a></p>' in built
    icon, nav = element_classes(ai_run.snapshot["look_seed"])
    assert re.search(rf'<p class="{icon}"><svg [^>]*aria-hidden="true"[^>]*><path d="[^"]+"/>', built)
    assert "<span>Delivery in two days</span>" in built and 'width="48"' in built
    assert f'<nav class="{nav}" aria-label="On this page"><ul><li><a href="/">Home</a></li>' in built
    css = cms.node_file(settings, site, re.search(r'<link rel="stylesheet" href="/?([^"?]+)', built).group(1))
    assert f".{nav}>ul{{display:flex" in css and f".{icon}{{display:flex" in css

    # a navigation's link to a page that is not there: QA's broken link
    doc = c.get(url(site, f"page/?path={path}")).json()
    broken = [{**b, "links": [{"text": "Gone", "href": "/nosuch/"}]} if b["id"] == "bnav00001" else b
              for b in doc["blocks"]]  # fmt: skip
    c.put(url(site, f"page/?path={path}"), {"document": {**doc, "blocks": broken}, "base": doc["revision"]},
          format="json")  # fmt: skip
    from apps.cms.ai import AiSource

    page = AiSource(site)._find(path)
    assert any(i["code"] == "broken_link" and "/nosuch/" in i["message"] for i in page.qa["issues"])
    assert not any("example.org" in i["message"] for i in page.qa["issues"]), "another site's link is not checked"


def test_the_assistant_sets_them_by_their_rules():
    doc = {"schema_version": 1, "title": "T", "description": "", "summary": "", "blocks": [dict(b) for b in BLOCKS]}
    ctx = contract.Context(scope={"level": "page"}, properties={}, seed="s")

    def plan(*ops):
        return {"summary": "", "operations": list(ops), "warnings": [], "clarification": ""}

    ok = contract.check(plan(
        {"op": "set_fields", "target": "blink0001", "fields": {"href": "https://example.org/b", "rel": "sponsored"}},
        {"op": "set_fields", "target": "bicon0001", "fields": {"icon": "clock", "size": "sm"}},
        {"op": "set_fields", "target": "bnav00001", "fields": {"links": [{"text": "Home", "href": "/"}]}},
    ), doc, ctx)  # fmt: skip
    assert not ok.problems, ok.problems
    for bad in ({"op": "set_fields", "target": "blink0001", "fields": {"href": "ftp://example.org/"}},
                {"op": "set_fields", "target": "bicon0001", "fields": {"icon": "skull"}},
                {"op": "set_fields", "target": "bnav00001", "fields": {"links": [{"text": "X", "href": "https://a.b/"}]}},
                {"op": "set_style", "target": "bicon0001", "breakpoint": "base", "property": "direction",
                 "value": "row"}):  # fmt: skip
        assert contract.check(plan(bad), doc, ctx).problems, bad
