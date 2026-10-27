"""The Visual Editor's interactions, all without a script: a block's hover / focus state (its own few properties, a
transition a visitor who asks for reduced motion never gets), a collapsible FAQ (<details>, one open at a time or
each on its own) and tabs (a radio button per tab, every panel's text in the page). Checked like every block and
style, built in the site's own classes, read by QA, kept by the Content editor and the assistant; a site that uses
none of them is built as it was."""

import re

import pytest

from apps.aigen.builder import interaction_classes
from apps.builder import blockstyle
from apps.cms.blocks import from_html, to_html
from apps.core.models import Job
from apps.visualeditor.assistant import contract

from . import test_cms as cms

pytestmark = pytest.mark.django_db
admin, ai_run = cms.admin, cms.ai_run
api = cms.api

HOVER = {"base": {"color": "#222222"}, "hover": {"color": "var(--accent)", "box_shadow": "md", "transition": "fast"}}
BLOCKS = [
    {"id": "bfaq00001", "type": "faq", "text": "Questions", "collapse": "one",
     "qa": [{"q": "How long?", "a": "An hour."}, {"q": "How much?", "a": "300 UAH."}]},
    {"id": "btabs0001", "type": "tabs", "tabs": [{"label": "Cut", "text": "A short cut.\n\nWashed first."},
                                                 {"label": "Colour", "text": "Any colour."}]},
    {"id": "bhov00001", "type": "paragraph", "text": "Pointed at.", "style": HOVER},
]  # fmt: skip


def url(site, what=""):
    return f"/api/sites/{site.pk}/visual-editor/{what}"


def test_the_hover_state_takes_its_own_properties_and_respects_reduced_motion():
    assert blockstyle.check(HOVER) == []
    for bad in (
        {"hover": {"margin_top": "4px"}},
        {"hover": {"hidden": True}},
        {"base": {"transition": "fast"}},
        {"hover": {"transition": "1s linear"}},
        {"hover": {"color": "red"}},
        {"focus": {"color": "#fff"}},
    ):
        assert blockstyle.check(bad), bad
    css = blockstyle.css([{"id": "b1234567", "style": HOVER}], "seed1")
    cls = blockstyle.class_of("seed1", "b1234567")
    rule = f".{cls}:hover,.{cls}:focus-visible,.{cls}:has(:focus-visible){{"
    assert rule + "box-shadow:0 4px 14px rgba(0,0,0,.14);color:var(--accent)}" in css
    assert css.index(rule) > css.index(f".{cls}{{color:#222222}}"), "over what the widths show"
    assert re.search(rf"@media \(prefers-reduced-motion:no-preference\)\{{\.{cls}\{{transition:color \.15s", css)
    assert "transition" not in css.split(rule)[1].split("}")[0], "the preset is not a declaration of the state"

    editor = blockstyle.css([{"id": "b1234567", "style": HOVER}], "seed1", editor=True)
    assert '[data-ve="b1234567"][data-ve-state="hover"]>*{' in editor, "the canvas shows it when asked"
    assert ":hover" not in editor and "prefers-reduced-motion" not in editor


def test_collapse_is_an_faqs_and_tabs_are_two_to_six():
    from apps.aigen.validation import check_content

    base = {"title": "T", "blocks": []}
    assert not check_content({**base, "blocks": [dict(BLOCKS[0]), dict(BLOCKS[1])]})
    for bad in (
        {**BLOCKS[0], "collapse": "some"},
        {"type": "paragraph", "text": "x", "collapse": "all"},
        {**BLOCKS[1], "tabs": BLOCKS[1]["tabs"][:1]},
        {**BLOCKS[1], "tabs": BLOCKS[1]["tabs"] * 4},
        {**BLOCKS[1], "tabs": [{"label": "", "text": "x"}, {"label": "B", "text": "y"}]},
        {**BLOCKS[1], "tabs": [{"label": "A", "text": "x", "html": "<b>"}, {"label": "B", "text": "y"}]},
    ):
        assert check_content({**base, "blocks": [bad]}), bad


def test_the_content_editor_keeps_them_whole():
    plain = [{k: v for k, v in b.items() if k not in ("id", "style")} for b in BLOCKS]
    assert from_html(to_html(plain)) == plain
    assert from_html('<section data-block="tabs"><h3>Only one</h3><p>x</p></section>') == [], "one tab is not tabs"
    assert from_html('<section data-block="faq" data-collapse="sideways"><h3>Q</h3><p>A</p></section>') == [
        {"type": "faq", "text": "", "qa": [{"q": "Q", "a": "A"}]}
    ]


def test_interactions_are_built_without_a_script_and_read_by_qa(ai_run, admin, settings):
    site = ai_run.site
    c = api(admin)
    path = next(p for p in c.get(url(site)).json()["pages"] if p["page_type"] == "article")["path"]
    doc = c.get(url(site, f"page/?path={path}")).json()
    seed = ai_run.snapshot["look_seed"]
    fold, tabs = interaction_classes(seed)

    live = c.post(url(site, "render/"), {"blocks": BLOCKS}, format="json").json()
    assert live["blocks"]["bfaq00001"].count("<details") == 2 and " open>" in live["blocks"]["bfaq00001"]
    assert " name=" not in live["blocks"]["bfaq00001"], "on the canvas every answer is shown"
    assert '[data-ve="bhov00001"][data-ve-state="hover"]' in live["css"]

    r = c.put(url(site, f"page/?path={path}"), {"document": {**doc, "blocks": [*doc["blocks"], *BLOCKS]},
                                                 "base": doc["revision"]}, format="json")  # fmt: skip
    assert r.status_code == 200, r.json()
    published = c.post(f"/api/sites/{site.pk}/content/publish/", {}, format="json").json()
    assert Job.objects.get(pk=published["job"]).status == Job.Status.SUCCEEDED, published
    site.refresh_from_db()
    built = cms.node_file(settings, site, path.strip("/") + "/index.html")
    group = blockstyle.class_of(seed, "bfaq00001")
    assert f'<details class="{fold}" name="{group}"><summary><h3>How long?</h3></summary><p>An hour.</p>' in built
    radios = blockstyle.class_of(seed, "btabs0001")
    assert f'<div class="{tabs}"><input type="radio" name="{radios}" id="{radios}-1" checked>' in built
    assert f'<label for="{radios}-2">Colour</label>' in built and "<p>Washed first.</p>" in built
    assert "<script" not in built.split("<main")[-1].split("</main>")[0]
    css = cms.node_file(settings, site, re.search(r'<link rel="stylesheet" href="/?([^"?]+)', built).group(1))
    assert f".{tabs}>input:nth-of-type(2):checked~div:nth-of-type(2)" in css and f".{fold}>summary" in css
    hov = blockstyle.class_of(seed, "bhov00001")
    assert f".{hov}:hover," in css

    from apps.aigen.qa import text_of
    from apps.cms.ai import AiSource

    text = text_of(AiSource(site)._find(path).current_revision.content)
    assert "Washed first." in text and "Colour" in text, "every tab's text is the page's"


def test_a_site_without_interactions_gets_none_of_their_css(ai_run, admin, settings):
    site = ai_run.site
    published = api(admin).post(f"/api/sites/{site.pk}/content/publish/", {}, format="json").json()
    assert Job.objects.get(pk=published["job"]).status == Job.Status.SUCCEEDED
    site.refresh_from_db()
    home = cms.node_file(settings, site, "index.html")
    css = cms.node_file(settings, site, re.search(r'<link rel="stylesheet" href="/?([^"?]+)', home).group(1))
    fold, tabs = interaction_classes(ai_run.snapshot["look_seed"])
    assert f".{tabs}>input" not in css and f".{fold}>summary" not in css


def test_the_assistant_sets_them_by_their_rules():
    doc = {"schema_version": 1, "title": "T", "description": "", "summary": "", "blocks": [dict(b) for b in BLOCKS]}
    ctx = contract.Context(scope={"level": "page"}, properties={}, seed="s")

    def plan(*ops):
        return {"summary": "", "operations": list(ops), "warnings": [], "clarification": ""}

    ok = contract.check(plan(
        {"op": "set_fields", "target": "bfaq00001", "fields": {"collapse": "open"}},
        {"op": "set_fields", "target": "btabs0001", "fields": {"tabs": [{"label": "A", "text": "x"},
                                                                         {"label": "B", "text": "y"}]}},
        {"op": "set_style", "target": "bhov00001", "breakpoint": "hover", "property": "opacity", "value": "0.8"},
        {"op": "insert_block", "block": {"type": "faq", "text": "", "qa": [{"q": "Q?", "a": "A."}], "collapse": "all"},
         "after": "end"},
    ), doc, ctx)  # fmt: skip
    assert not ok.problems, ok.problems
    faq = next(b for b in ok.document["blocks"] if b["id"] == "bfaq00001")
    assert "collapse" not in faq, "open is an FAQ as Claude writes one"
    assert ok.document["blocks"][-1]["collapse"] == "all"
    for bad in (
        {"op": "set_style", "target": "bhov00001", "breakpoint": "hover", "property": "margin_top", "value": "4px"},
        {"op": "set_fields", "target": "bfaq00001", "fields": {"collapse": "half"}},
        {"op": "set_fields", "target": "bhov00001", "fields": {"collapse": "all"}},
        {"op": "set_fields", "target": "btabs0001", "fields": {"tabs": [{"label": "A", "text": "x"}]}},
    ):
        assert contract.check(plan(bad), doc, ctx).problems, bad
