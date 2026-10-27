"""Visual Editor (apps.visualeditor): an AI page as typed blocks with stable ids and their own responsive style,
saved as the page's next revision; built into the site's stylesheet with no trace of the editor."""

import re

import pytest

from apps.builder import blockstyle
from apps.cms.ai import AiSource
from apps.core.models import Job

from . import test_cms as cms

pytestmark = pytest.mark.django_db
admin, operator, restored, ai_run = cms.admin, cms.operator, cms.restored, cms.ai_run
api = cms.api


def url(site, what=""):
    return f"/api/sites/{site.pk}/visual-editor/{what}"


def article_path(c, site):
    return next(p for p in c.get(url(site)).json()["pages"] if p["page_type"] == "article")["path"]


# --- the style model -----------------------------------------------------------------------------------------
def test_only_checked_values_of_known_properties_reach_the_css():
    good = {"base": {"margin_top": "32px", "color": "#1a2b3c", "font_weight": "700", "line_height": "1.6"},
            "mobile_p": {"text_align": "center", "hidden": True, "color": "var(--accent)"}}  # fmt: skip
    assert blockstyle.check(good) == []
    for bad in (
        {"base": {"color": "red;}body{display:none"}},
        {"base": {"margin_top": "expression(alert(1))"}},
        {"base": {"background_color": "url(http://evil/x.png)"}},
        {"base": {"color": "var(--bg)"}},  # not every site has it
        {"base": {"position": "fixed"}},
        {"phone": {"margin_top": "1px"}},
        {"base": {"font_size": "9999px"}},
        {"base": {"hidden": "yes"}},
        "base",
    ):
        assert blockstyle.check(bad), bad
    css = blockstyle.css([{"id": "b1234567", "style": good}, {"id": "bad id!", "style": good},
                          {"id": "b7654321", "style": {"base": {"color": "red;}"}}}], "seed1")  # fmt: skip
    cls = blockstyle.class_of("seed1", "b1234567")
    assert re.fullmatch(r"[a-z]{2,3}[0-9a-f]{6}", cls) and cls == blockstyle.class_of("seed1", "b1234567")
    narrow = f"@media (max-width:479px){{.{cls}{{color:var(--accent);display:none;text-align:center}}}}"
    assert css == f".{cls}{{color:#1a2b3c;font-weight:700;line-height:1.6;margin-top:32px}}\n{narrow}"
    editor = blockstyle.css([{"id": "b1234567", "style": good}], "seed1", editor=True)
    assert '[data-ve="b1234567"]>*{' in editor and "display:none" not in editor and "opacity:.35" in editor


def test_responsive_inheritance_narrower_wins_and_wider_never_overwrites():
    style = {"base": {"margin_top": "40px", "text_align": "left"}, "tablet": {"margin_top": "24px"},
             "mobile_p": {"text_align": "center"}}  # fmt: skip
    assert blockstyle.effective(style, "base") == {"margin_top": ("40px", "base"), "text_align": ("left", "base")}
    assert blockstyle.effective(style, "tablet")["margin_top"] == ("24px", "tablet")
    assert blockstyle.effective(style, "mobile_l") == {"margin_top": ("24px", "tablet"),
                                                       "text_align": ("left", "base")}  # fmt: skip
    assert blockstyle.effective(style, "mobile_p")["text_align"] == ("center", "mobile_p")
    style["base"]["margin_top"] = "64px"  # a desktop change: the tablet's own value stays
    assert blockstyle.effective(style, "mobile_p")["margin_top"] == ("24px", "tablet")
    css = blockstyle.css([{"id": "b1234567", "style": style}], "s")
    assert css.index("max-width:991px") < css.index("max-width:479px"), "narrower media queries come last"


# --- a native (AI) site ----------------------------------------------------------------------------------------
def test_open_edit_style_save_and_restore_an_ai_page(ai_run, admin, client):
    site = ai_run.site
    c = api(admin)
    info = c.get(url(site)).json()
    assert info["support"]["level"] == "native" and info["can_publish"]
    assert [b["key"] for b in info["schema"]["breakpoints"]] == ["base", "tablet", "mobile_l", "mobile_p"]
    path = article_path(c, site)
    doc = c.get(url(site, f"page/?path={path}")).json()
    assert doc["schema_version"] == 1 and doc == c.get(url(site, f"page/?path={path}")).json(), "the same ids"
    ids = [b["id"] for b in doc["blocks"]]
    assert len(set(ids)) == len(ids) and all(blockstyle.ID.match(i) for i in ids)
    first = next(i for i, b in enumerate(doc["blocks"]) if b["type"] == "heading")
    before = doc["revision"]
    unsaved = client.get(c.post(url(site, "canvas/")).json()["url"] + path.lstrip("/")).content.decode()
    assert re.findall(r'data-ve="([^"]+)"', unsaved) == ids, "the canvas's blocks are the document's, ids and order"

    edited = {**doc, "blocks": [dict(b) for b in doc["blocks"]]}
    edited["blocks"][first].update(
        text="A new heading", style={"base": {"margin_top": "48px"}, "mobile_p": {"text_align": "center"}}
    )
    saved = c.put(url(site, f"page/?path={path}"), {"document": edited, "base": before}, format="json")
    assert saved.status_code == 200, saved.json()
    page = saved.json()
    assert page["revision"] != before and page["blocks"][first]["style"]["mobile_p"] == {"text_align": "center"}
    assert [b["id"] for b in page["blocks"]] == ids, "ids kept"
    again = c.put(url(site, f"page/?path={path}"), {"document": page, "base": page["revision"]}, format="json")
    assert again.json()["revision"] == page["revision"], "saving what is saved makes no revision"
    stale = c.put(url(site, f"page/?path={path}"), {"document": edited, "base": before}, format="json")
    assert stale.status_code == 400 and "reload" in stale.json()["detail"], "the other session's save is kept"

    # live canvas: the block in its wrapper, its rules for the wrapper's elements
    live = c.post(url(site, "render/"), {"blocks": page["blocks"]}, format="json").json()
    bid = ids[first]
    assert (
        f'<div data-ve="{bid}" data-ve-type="heading">' in live["blocks"][bid]
        and "A new heading" in live["blocks"][bid]
    )
    assert f'[data-ve="{bid}"]>*{{margin-top:48px}}' in live["css"] and "max-width:479px" in live["css"]
    canvas = c.post(url(site, "canvas/")).json()["url"]
    response = client.get(canvas + path.lstrip("/"))
    shown = response.content.decode()
    csp = response["Content-Security-Policy"]
    assert "sandbox allow-same-origin;" in csp and "script-src 'none'" in csp and "allow-scripts" not in csp, (
        "the console reaches into the canvas, so nothing in it runs"
    )
    preview = c.post(f"/api/sites/{site.pk}/content/preview/").json()["url"]
    assert "allow-same-origin" not in client.get(preview)["Content-Security-Policy"], "a preview stays opaque"
    assert f'data-ve="{bid}"' in shown and "A new heading" in shown

    # history is the Content editor's: the version before comes back as a new revision, styles with it
    back = c.post(f"/api/sites/{site.pk}/content/restore/", {"path": path, "revision": before}, format="json")
    assert back.status_code == 200
    restored_doc = c.get(url(site, f"page/?path={path}")).json()
    assert "style" not in restored_doc["blocks"][first] and restored_doc["blocks"][first]["text"] != "A new heading"


def test_refused_documents_change_nothing(ai_run, admin):
    site = ai_run.site
    c = api(admin)
    path = article_path(c, site)
    doc = c.get(url(site, f"page/?path={path}")).json()

    def put(blocks, **extra):
        return c.put(url(site, f"page/?path={path}"), {"document": {**doc, "blocks": blocks, **extra},
                                                       "base": doc["revision"]}, format="json")  # fmt: skip

    b0 = doc["blocks"][0]
    for bad in (
        [{**b0, "style": {"base": {"color": "red;}body{x"}}}],
        [{**b0, "onclick": "x()"}],
        [{**b0, "type": "script"}],
        [{**b0, "id": "1;drop"}],
        [b0, dict(b0)],  # two blocks, one id
        [],
    ):
        r = put(bad)
        assert r.status_code == 400, (bad, r.json())
    assert put(doc["blocks"], schema_version=2).status_code == 400
    assert c.get(url(site, f"page/?path={path}")).json()["revision"] == doc["revision"]
    r = c.post(url(site, "render/"), {"blocks": [{**b0, "style": {"base": {"margin_top": "1px;}"}}}]}, format="json")
    assert r.status_code == 400


def test_the_content_and_ai_editors_keep_what_the_visual_editor_set(ai_run, admin):
    site = ai_run.site
    c = api(admin)
    path = article_path(c, site)
    doc = c.get(url(site, f"page/?path={path}")).json()
    para = next(i for i, b in enumerate(doc["blocks"]) if b["type"] == "paragraph")
    doc["blocks"][para]["style"] = {"base": {"padding_left": "12px"}}
    doc = c.put(url(site, f"page/?path={path}"), {"document": doc, "base": doc["revision"]}, format="json").json()
    styled_id = doc["blocks"][para]["id"]

    # the Content editor: its HTML has no ids or styles, the blocks it saves get them back from the page
    page = c.get(cms.page_url(site, path)).json()
    body = page["document"]["body"].replace("</h2>", " (edited)</h2>", 1)
    saved = c.put(cms.page_url(site, path), {"document": {**page["document"], "body": body},
                                             "base": page["revision"]["id"]}, format="json")  # fmt: skip
    assert saved.status_code == 200, saved.json()
    after = c.get(url(site, f"page/?path={path}")).json()
    kept = next(b for b in after["blocks"] if b["id"] == styled_id)
    assert kept["style"] == {"base": {"padding_left": "12px"}} and "(edited)" in str(after["blocks"])


def test_published_styles_are_the_sites_own_css_with_no_trace_of_the_editor(ai_run, admin, settings):
    site = ai_run.site
    c = api(admin)
    path = article_path(c, site)
    doc = c.get(url(site, f"page/?path={path}")).json()
    new_faq = next(b["new"] for b in c.get(url(site)).json()["schema"]["blocks"] if b["type"] == "faq")
    doc["blocks"].append({**new_faq, "id": "bfaq0001", "style": {"base": {"background_color": "#f5f5f0"},
                                                                 "tablet": {"padding_top": "8px"}}})  # fmt: skip
    i = len(doc["blocks"]) - 1
    c.put(url(site, f"page/?path={path}"), {"document": doc, "base": doc["revision"]}, format="json")
    r = c.post(f"/api/sites/{site.pk}/content/publish/", {}, format="json").json()
    assert Job.objects.get(pk=r["job"]).status == Job.Status.SUCCEEDED
    site.refresh_from_db()
    page = cms.node_file(settings, site, path.lstrip("/") + "index.html")
    cls = blockstyle.class_of(_seed(site), doc["blocks"][i]["id"])
    assert page.count(f'class="{cls}"') >= 2, "the FAQ's question and answer both carry it"
    css_name = re.search(r'<link rel="stylesheet" href="/?([^"?]+)', page).group(1)
    css = cms.node_file(settings, site, css_name)
    assert (
        f".{cls}{{background-color:#f5f5f0}}" in css and f"@media (max-width:991px){{.{cls}{{padding-top:8px}}}}" in css
    )
    assert "data-ve" not in page and not cms.FOOTPRINTS.search(page)


def _seed(site):
    from apps.aigen import services as aigen

    return aigen.release_manifest(AiSource(site).run)["look_seed"]


def test_sites_it_cannot_edit_say_why(restored, make_site, admin):
    c = api(admin)
    limited = c.get(url(restored)).json()
    assert limited["support"]["level"] == "limited" and "Content" in limited["support"]["reason"]
    assert c.get(url(restored, "page/?path=/")).status_code == 409
    template = make_site("tpl.test")
    assert c.get(url(template)).json()["support"]["level"] == "unsupported"
    assert c.post(url(template, "canvas/")).status_code == 409


def test_only_those_who_see_the_site(ai_run, operator):
    site = ai_run.site
    c = api(operator)
    assert c.get(url(site)).status_code == 404
    assert c.put(url(site, "page/?path=/"), {"document": {}, "base": 1}, format="json").status_code == 404
    assert c.post(url(site, "render/"), {"blocks": []}, format="json").status_code == 404


# --- sections: blocks laid out in columns ---------------------------------------------------------------------
def test_a_sections_layout_its_children_and_their_ids():
    children = [{"type": "paragraph", "text": "a"}, {"type": "heading", "level": 2, "text": "b"}]
    section = {"type": "section", "id": "bsec0001", "children": children,
               "style": {"base": {"columns": "3", "gap": "24px"}, "mobile_p": {"columns": "1"}}}  # fmt: skip
    assert blockstyle.check(section["style"], layout=True) == []
    assert blockstyle.check({"base": {"columns": "2"}}), "columns are a section's, not a paragraph's"
    assert blockstyle.check({"base": {"columns": "5"}}, layout=True), "1 to 4 columns"
    css = blockstyle.css([section], "seed", editor=True)
    assert '[data-ve="bsec0001"]>*{display:grid;grid-template-columns:repeat(3,minmax(0,1fr));gap:24px}' in css
    assert "@media (max-width:479px){" in css and "repeat(1,minmax(0,1fr))" in css
    ided = blockstyle.with_ids([section, {"type": "paragraph", "text": "c"}], 7)
    again = blockstyle.with_ids([section, {"type": "paragraph", "text": "c"}], 7)
    assert ided == again, "the same ids every time the page opens"
    ids = [b["id"] for b in blockstyle.walk(ided)]
    assert len(ids) == len(set(ids)) == 4 and ids[0] == "bsec0001"
    assert [b["text"] for b in blockstyle.flat(ided)] == ["a", "b", "c"], "content in reading order"


def test_a_section_is_saved_published_as_a_grid_and_kept_by_the_content_editor(ai_run, admin, client, settings):
    site = ai_run.site
    c = api(admin)
    path = article_path(c, site)
    doc = c.get(url(site, f"page/?path={path}")).json()
    info = c.get(url(site)).json()
    new = next(b["new"] for b in info["schema"]["blocks"] if b["type"] == "section")
    section = {**new, "id": "bsec0001", "children": [
        {"type": "paragraph", "id": "bcell0001", "text": "Left cell", "style": {"base": {"padding_top": "8px"}}},
        {"type": "paragraph", "id": "bcell0002", "text": "Right cell"},
    ]}  # fmt: skip
    section["style"] = {"base": {"columns": "2", "gap": "24px"}, "mobile_p": {"columns": "1"}}
    doc["blocks"].insert(1, section)
    saved = c.put(url(site, f"page/?path={path}"), {"document": doc, "base": doc["revision"]}, format="json")
    assert saved.status_code == 200, saved.json()
    page = saved.json()
    assert page["blocks"][1]["children"][0]["style"] == {"base": {"padding_top": "8px"}}

    live = c.post(url(site, "render/"), {"blocks": page["blocks"]}, format="json").json()
    html = live["blocks"]["bsec0001"]
    assert '<div data-ve="bsec0001" data-ve-type="section"><section>' in html and 'data-ve="bcell0001"' in html

    for bad in (
        {**section, "children": [{**section, "id": "bsec0002"}]},  # a section in a section
        {**section, "style": {"base": {"columns": "9"}}},
        {
            **section,
            "children": [{"type": "paragraph", "id": "bcell0001", "text": "x", "style": {"base": {"columns": "2"}}}],
        },
    ):
        broken = [*page["blocks"][:1], bad, *page["blocks"][2:]]
        r = c.put(url(site, f"page/?path={path}"), {"document": {**page, "blocks": broken}, "base": page["revision"]},
                  format="json")  # fmt: skip
        assert r.status_code == 400, bad

    # the Content editor: text inside the section changes, the section and its styles stay
    content = c.get(cms.page_url(site, path)).json()
    assert '<section data-block="section">' in content["document"]["body"]
    body = content["document"]["body"].replace("Right cell", "Right cell, edited")
    r = c.put(cms.page_url(site, path), {"document": {**content["document"], "body": body},
                                         "base": content["revision"]["id"]}, format="json")  # fmt: skip
    assert r.status_code == 200, r.json()
    after = c.get(url(site, f"page/?path={path}")).json()["blocks"][1]
    assert after["id"] == "bsec0001" and after["style"]["mobile_p"] == {"columns": "1"}
    assert [x["text"] for x in after["children"]] == ["Left cell", "Right cell, edited"]
    assert after["children"][0]["style"] == {"base": {"padding_top": "8px"}}
    # …and an edit that would take the section apart is refused, not done silently
    content = c.get(cms.page_url(site, path)).json()
    flat_body = content["document"]["body"].replace('<section data-block="section">', "").replace("</section>", "", 1)
    r = c.put(cms.page_url(site, path), {"document": {**content["document"], "body": flat_body},
                                         "base": content["revision"]["id"]}, format="json")  # fmt: skip
    assert r.status_code == 400 and "section" in r.json()["detail"]

    published = c.post(f"/api/sites/{site.pk}/content/publish/", {}, format="json").json()
    assert Job.objects.get(pk=published["job"]).status == Job.Status.SUCCEEDED
    site.refresh_from_db()
    built = cms.node_file(settings, site, path.lstrip("/") + "index.html")
    cls = blockstyle.class_of(_seed(site), "bsec0001")
    assert re.search(rf'<section class="{cls}"><div><p class="[a-z]+[0-9a-f]{{6}}">Left cell</p></div>', built)
    assert "<div><p>Right cell, edited</p></div></section>" in built and "data-ve" not in built
    css_name = re.search(r'<link rel="stylesheet" href="/?([^"?]+)', built).group(1)
    css = cms.node_file(settings, site, css_name)
    assert f".{cls}{{display:grid;grid-template-columns:repeat(2,minmax(0,1fr));gap:24px}}" in css


# --- the site's design tokens ---------------------------------------------------------------------------------
def test_design_tokens_change_every_page_as_the_designs_next_revision(ai_run, admin, settings):
    from apps.aigen.models import LookAdaptation, SiteRelease

    site = ai_run.site
    c = api(admin)
    d = c.get(url(site, "design/")).json()
    assert d["pages"] > 1 and {"accent_color", "radius", "max_width", "font_heading"} <= {
        t["name"] for t in d["tokens"]
    }
    assert d["shown"]["accent_color"].startswith("#"), "what the site shows now, set or not"

    def put(changes, base):
        return c.put(url(site, "design/"), {"changes": changes, "base": base}, format="json")

    for bad in ({"accent_color": "red"}, {"radius": "99"}, {"custom_css": "body{}"},
                {"primary_color": "#f0f0f0", "background_color": "#ffffff"}):  # fmt: skip
        assert put(bad, d["revision"]).status_code == 400, bad
    r = put({"accent_color": "#0a7f5a", "radius": "14"}, d["revision"])
    assert r.status_code == 200, r.json()
    after = r.json()
    assert after["revision"] == d["revision"] + 1 and after["set"]["radius"] == 14, "a select's '14' is the token's 14"
    assert LookAdaptation.objects.filter(run=ai_run).first().author_kind == "operator"
    assert put({"accent_color": "#111111"}, d["revision"]).status_code == 400, "a design changed meanwhile"

    published = c.post(f"/api/sites/{site.pk}/content/publish/", {}, format="json").json()
    assert Job.objects.get(pk=published["job"]).status == Job.Status.SUCCEEDED
    site.refresh_from_db()
    home = cms.node_file(settings, site, "index.html")
    css = cms.node_file(settings, site, re.search(r'<link rel="stylesheet" href="/?([^"?]+)', home).group(1))
    assert "#0a7f5a" in css and "--radius: 14px" in css

    put({"accent_color": "#123456"}, after["revision"])
    assert SiteRelease.objects.filter(run=ai_run, status=SiteRelease.Status.APPROVED).count() == 0, (
        "a design change after an approval: the release is approved again"
    )
    back = c.post(url(site, "design/restore/"), {"revision": after["revision"], "base": after["revision"] + 1},
                  format="json")  # fmt: skip
    assert back.status_code == 200 and back.json()["set"]["accent_color"] == "#0a7f5a"
