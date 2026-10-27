"""The Visual Editor's own elements (a button, a card, a divider, a table) and its wider styles (borders, shadows,
gradients, fonts, wrapping, height): checked like every block and style, built in the site's own markup and classes,
read by QA, kept by the Content editor; a site that uses none of them is built as it was."""

import re

import pytest

from apps.aigen.builder import button_classes
from apps.builder import blockstyle
from apps.cms.blocks import from_html, to_html
from apps.core.models import Job
from apps.visualeditor.assistant import contract

from . import test_cms as cms

pytestmark = pytest.mark.django_db
admin, ai_run = cms.admin, cms.ai_run
api = cms.api

ELEMENTS = [
    {"id": "bbtn00001", "type": "button", "text": "Book a visit", "href": "/", "variant": "secondary"},
    {"id": "bcard0001", "type": "card", "heading": "Dry hair", "text": "What helps it.", "href": "/",
     "link_text": "Read"},
    {"id": "bdiv00001", "type": "divider", "line": True},
    {"id": "bspc00001", "type": "divider", "line": False, "style": {"base": {"min_height": "48px"}}},
    {"id": "btab00001", "type": "table", "text": "Prices", "header": True,
     "rows": [["Service", "Price"], ["Cut", "300 UAH"]]},
]  # fmt: skip


def url(site, what=""):
    return f"/api/sites/{site.pk}/visual-editor/{what}"


def test_wider_styles_are_presets_or_checked_values():
    good = {"base": {"border_width": "2px", "border_style": "dashed", "border_color": "var(--accent)",
                     "box_shadow": "lg", "opacity": "0.85", "font_family": "heading", "text_wrap": "balance",
                     "text_decoration": "underline", "min_height": "120px",
                     "background_gradient": "linear-gradient(90deg, #ffffff, var(--primary))"}}  # fmt: skip
    assert blockstyle.check(good) == []
    css = blockstyle.css([{"id": "b1234567", "style": good}], "seed1")
    assert "box-shadow:0 14px 36px rgba(0,0,0,.18)" in css and "font-family:var(--font-heading)" in css
    assert "background-image:linear-gradient(90deg, #ffffff, var(--primary))" in css
    for prop, bad in (("box_shadow", "0 0 9999px red"), ("font_family", "Comic Sans"), ("opacity", "2"),
                      ("border_width", "99px"), ("background_gradient", "url(https://x.example/a.png)"),
                      ("background_gradient", "linear-gradient(90deg, red, #000)"), ("text_wrap", "anywhere"),
                      ("background_gradient", "linear-gradient(90deg, #fff, #000), url(x)")):  # fmt: skip
        assert blockstyle.check({"base": {prop: bad}}), (prop, bad)
    assert blockstyle.check({"base": {"justify_content": "center"}}), "a section's only"
    assert blockstyle.check({"base": {"justify_content": "center"}}, layout=True) == []


def test_the_content_editor_keeps_every_element_whole():
    plain = [{k: v for k, v in b.items() if k not in ("id", "style")} for b in ELEMENTS]
    assert from_html(to_html(plain)) == plain


def test_elements_are_built_in_the_sites_own_markup_and_read_by_qa(ai_run, admin, settings):
    site = ai_run.site
    c = api(admin)
    path = next(p for p in c.get(url(site)).json()["pages"] if p["page_type"] == "article")["path"]
    doc = c.get(url(site, f"page/?path={path}")).json()

    def save(blocks):
        return c.put(url(site, f"page/?path={path}"), {"document": {**doc, "blocks": blocks},
                                                        "base": doc["revision"]}, format="json")  # fmt: skip

    for bad in ({**ELEMENTS[0], "href": "https://elsewhere.example/"}, {**ELEMENTS[0], "text": ""},
                {**ELEMENTS[0], "variant": "huge"}, {**ELEMENTS[1], "heading": "", "text": ""},
                {**ELEMENTS[4], "rows": [["a", "b"], ["c"]]}, {**ELEMENTS[4], "rows": []},
                {**ELEMENTS[2], "line": "yes"}, {**ELEMENTS[0], "items": ["x"]}):  # fmt: skip
        assert save([*doc["blocks"], bad]).status_code == 400, bad

    live = c.post(url(site, "render/"), {"blocks": ELEMENTS}, format="json").json()["blocks"]
    actions, button = button_classes(ai_run.snapshot["look_seed"])
    assert f'class="{button} {button}-secondary" href="/"' in live["bbtn00001"]
    assert "<th>Service</th>" in live["btab00001"] and "<caption>Prices</caption>" in live["btab00001"]

    r = save([*doc["blocks"], *ELEMENTS])
    assert r.status_code == 200, r.json()
    published = c.post(f"/api/sites/{site.pk}/content/publish/", {}, format="json").json()
    assert Job.objects.get(pk=published["job"]).status == Job.Status.SUCCEEDED, published
    site.refresh_from_db()
    built = cms.node_file(settings, site, path.strip("/") + "/index.html")
    assert f'<p class="{actions}"><a class="{button} {button}-secondary' in built and "<hr>" in built
    assert re.search(r'<a class="[a-z-]+" href="/"><h3>Dry hair</h3><p>What helps it\.</p>', built)
    assert "<td>300 UAH</td>" in built
    css_name = re.search(r'<link rel="stylesheet" href="/?([^"?]+)', built).group(1)
    css = cms.node_file(settings, site, css_name)
    assert f".{button}-secondary{{" in css, "the buttons' look, since a page has a button"
    cls = blockstyle.class_of(ai_run.snapshot["look_seed"], "bspc00001")
    assert f".{cls}{{min-height:48px}}" in css

    from apps.aigen.qa import text_of
    from apps.cms.ai import AiSource

    page = AiSource(site)._find(path)
    text = text_of(page.current_revision.content)
    assert "300 UAH" in text and "Dry hair" in text, "a table's cells and a card's heading are the page's text"

    # a button to a page that is not there: QA's broken link, as for a call to action
    doc = c.get(url(site, f"page/?path={path}")).json()
    broken = [{**b, "href": "/nosuch/"} if b["id"] == "bbtn00001" else b for b in doc["blocks"]]
    c.put(url(site, f"page/?path={path}"), {"document": {**doc, "blocks": broken}, "base": doc["revision"]},
          format="json")  # fmt: skip
    page.refresh_from_db()
    assert any(i["code"] == "broken_link" and "button" in i["message"] for i in page.qa["issues"])


def test_a_site_without_buttons_gets_no_button_css(ai_run, admin, settings):
    site = ai_run.site
    c = api(admin)
    published = c.post(f"/api/sites/{site.pk}/content/publish/", {}, format="json").json()
    assert Job.objects.get(pk=published["job"]).status == Job.Status.SUCCEEDED
    site.refresh_from_db()
    home = cms.node_file(settings, site, "index.html")
    css = cms.node_file(settings, site, re.search(r'<link rel="stylesheet" href="/?([^"?]+)', home).group(1))
    _, button = button_classes(ai_run.snapshot["look_seed"])
    assert f".{button}-secondary" not in css, "nothing added to a site that uses none of it"


def test_the_assistant_works_on_the_elements_by_their_types_rules():
    doc = {"schema_version": 1, "title": "T", "description": "", "summary": "", "blocks": [dict(b) for b in ELEMENTS]}
    ctx = contract.Context(scope={"level": "page"}, properties={}, seed="s")

    def plan(*ops):
        return {"summary": "", "operations": list(ops), "warnings": [], "clarification": ""}

    ok = contract.check(plan(
        {"op": "set_fields", "target": "bbtn00001", "fields": {"text": "Book now", "variant": "primary"}},
        {"op": "set_fields", "target": "btab00001", "fields": {"rows": [["Service", "Price"], ["Cut", "350 UAH"]]}},
        {"op": "insert_block", "block": {"type": "card", "heading": "Oily hair", "text": "Less often."},
         "after": "bcard0001"},
        {"op": "set_style", "target": "bcard0001", "breakpoint": "base", "property": "box_shadow", "value": "md"},
    ), doc, ctx)  # fmt: skip
    assert not ok.problems, ok.problems
    for bad in ({"op": "set_fields", "target": "bbtn00001", "fields": {"href": "https://elsewhere.example/"}},
                {"op": "set_fields", "target": "btab00001", "fields": {"rows": [["a"], ["b", "c"]]}},
                {"op": "set_fields", "target": "bdiv00001", "fields": {"text": "x"}},
                {"op": "set_style", "target": "bcard0001", "breakpoint": "base", "property": "box_shadow",
                 "value": "0 0 1px red"}):  # fmt: skip
        assert contract.check(plan(bad), doc, ctx).problems, bad
