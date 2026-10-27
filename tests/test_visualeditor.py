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
    r = put({"accent_color": "#0a7f5a", "radius": "14", "primary_color": "#1a1a1a", "background_color": "#ffffff"},
            d["revision"])  # fmt: skip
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


def test_a_spacing_step_and_a_shadow_follow_the_sites_tokens():
    styled = {"id": "bsp00001", "style": {"base": {"margin_top": "s3", "padding_left": "s8", "box_shadow": "md"},
                                          "hover": {"box_shadow": "lg"}}}  # fmt: skip
    assert blockstyle.check(styled["style"]) == []
    assert blockstyle.check({"base": {"gap": "s2"}}, layout=True) == []
    for bad in ("s0", "s9", "s", "s1px", "3s"):
        assert blockstyle.check({"base": {"margin_top": bad}}), bad
    assert blockstyle.check({"base": {"max_width": "s3"}}), "a step is spacing's: margins, paddings and gap only"

    # a site without the tokens: a step on the 8 px unit, shadows as they always were
    css = blockstyle.css([styled], "seed", editor=True)
    assert "margin-top:24px" in css and "padding-left:128px" in css
    assert "box-shadow:0 4px 14px rgba(0,0,0,.14)" in css and "box-shadow:0 14px 36px rgba(0,0,0,.18)" in css
    # its tokens set: the same block follows them
    css = blockstyle.css([styled], "seed", editor=True, unit=6, shadow="strong")
    assert "margin-top:18px" in css and "padding-left:96px" in css
    assert blockstyle.SHADOWS["strong"]["md"] in css and blockstyle.SHADOWS["strong"]["lg"] in css
    assert "margin-top:24px" in blockstyle.css([styled], "seed", unit=99), "an unknown unit: the default"
    from apps.aigen.validation import design_schema

    generator = design_schema()
    assert not {"spacing", "shadow"} & (set(generator["properties"]) | set(generator["required"])), (
        "the AI Generator's design is not asked for the editor's tokens: a new site starts with its Look's own"
    )


def test_the_spacing_and_shadow_tokens_reach_the_built_site(ai_run, admin, settings):
    site = ai_run.site
    c = api(admin)
    path = article_path(c, site)
    doc = c.get(url(site, f"page/?path={path}")).json()
    first = {**doc["blocks"][0], "style": {"base": {"margin_top": "s4", "box_shadow": "sm"}}}
    r = c.put(url(site, f"page/?path={path}"), {"document": {**doc, "blocks": [first, *doc["blocks"][1:]]},
                                                "base": doc["revision"]}, format="json")  # fmt: skip
    assert r.status_code == 200, r.json()
    d = c.get(url(site, "design/")).json()
    assert d["shown"]["spacing"] == 8 and d["shown"]["shadow"] == "medium", "the Look's own: as blocks were before"
    assert c.put(url(site, "design/"), {"changes": {"spacing": "5"}, "base": d["revision"]},
                 format="json").status_code == 400  # fmt: skip
    r = c.put(url(site, "design/"), {"changes": {"spacing": "4", "shadow": "soft"}, "base": d["revision"]},
              format="json")  # fmt: skip
    assert r.status_code == 200 and r.json()["set"]["spacing"] == 4, r.json()

    # the canvas follows the design at once
    canvas = c.post(url(site, "render/"), {"blocks": [first]}, format="json").json()["css"]
    assert "margin-top:16px" in canvas and blockstyle.SHADOWS["soft"]["sm"] in canvas

    published = c.post(f"/api/sites/{site.pk}/content/publish/", {}, format="json").json()
    assert Job.objects.get(pk=published["job"]).status == Job.Status.SUCCEEDED
    site.refresh_from_db()
    built = cms.node_file(settings, site, path.lstrip("/") + "index.html")
    css = cms.node_file(settings, site, re.search(r'<link rel="stylesheet" href="/?([^"?]+)', built).group(1))
    cls = blockstyle.class_of(_seed(site), first["id"])
    assert f".{cls}{{box-shadow:{blockstyle.SHADOWS['soft']['sm']};margin-top:16px}}" in css


# --- reusable components ----------------------------------------------------------------------------------------
def test_an_instance_overrides_what_it_changed_and_keeps_it_through_a_new_master():
    from apps.visualeditor import components as comps

    master = {"type": "callout", "text": "Free shipping", "style": {"base": {"margin_top": "8px"}}}
    style = {"base": {"margin_top": "8px"}, "mobile_p": {"hidden": True}}
    inst = {**master, "id": "binst0001", "component": {"ref": "cabcdefgh", "version": 1},
            "text": "Free shipping in Kyiv", "style": style}  # fmt: skip
    assert comps.overrides(inst, master) == ["text", "style.mobile_p"]
    new = {"type": "callout", "text": "Free shipping over 500", "style": {"base": {"margin_top": "24px"}}}
    out = comps.apply(new, inst, comps.overrides(inst, master), {"binst0001"})
    assert out["text"] == "Free shipping in Kyiv" and out["style"] == {"base": {"margin_top": "24px"},
                                                                       "mobile_p": {"hidden": True}}  # fmt: skip
    assert out["id"] == "binst0001" and comps.strip(out) == {**new, "text": "Free shipping in Kyiv",
                                                             "style": out["style"]}  # fmt: skip

    # a section: its blocks by place keep their ids; one the master added gets a new one; changed ones: a whole
    sec = {"type": "section", "children": [{"type": "paragraph", "text": "A"}]}
    mine = {**sec, "id": "bsec00001", "component": {"ref": "cabcdefgh", "version": 1},
            "children": [{"type": "paragraph", "text": "A", "id": "bkid00001"}]}  # fmt: skip
    assert comps.overrides(mine, sec) == []
    two = {"type": "section", "children": [{"type": "paragraph", "text": "A2"}, {"type": "paragraph", "text": "B"}]}
    taken = {"bsec00001", "bkid00001"}
    out = comps.apply(two, mine, [], taken)
    assert [c["text"] for c in out["children"]] == ["A2", "B"] and out["children"][0]["id"] == "bkid00001"
    assert out["children"][1]["id"] in taken and blockstyle.ID.match(out["children"][1]["id"])
    mine["children"][0]["text"] = "Mine"
    assert comps.overrides(mine, sec) == ["children"]
    assert comps.apply(two, mine, ["children"], taken)["children"] == mine["children"]


def test_a_component_used_on_two_pages_updated_once_overrides_kept_and_undone(ai_run, admin):
    from apps.core.models import AuditLog

    site = ai_run.site
    c = api(admin)
    paths = [p["path"] for p in c.get(url(site)).json()["pages"] if p["page_type"] == "article"]
    if len(paths) < 2:
        paths = [p["path"] for p in c.get(url(site)).json()["pages"]][:2]
    a, b = paths[:2]

    def open_(path):
        return c.get(url(site, f"page/?path={path}")).json()

    def save(path, doc, blocks):
        r = c.put(url(site, f"page/?path={path}"), {"document": {**doc, "blocks": blocks}, "base": doc["revision"]},
                  format="json")  # fmt: skip
        return r

    # page A: a callout, saved, then a component of it
    doc = open_(a)
    note = {"id": "bnote0001", "type": "callout", "text": "Free shipping", "style": {"base": {"margin_top": "8px"}}}
    doc = save(a, doc, [*doc["blocks"], note]).json()
    r = c.post(url(site, f"components/?path={a}"), {"block": "bnote0001", "name": "Shipping note",
                                                    "base": doc["revision"]}, format="json")  # fmt: skip
    assert r.status_code == 200, r.json()
    ref = r.json()["ref"]
    doc = r.json()["page"]
    assert next(x for x in doc["blocks"] if x["id"] == "bnote0001")["component"] == {"ref": ref, "version": 1}
    assert doc["instances"]["bnote0001"]["name"] == "Shipping note"
    assert (
        c.post(
            url(site, f"components/?path={a}"),
            {"block": "bnote0001", "name": "Again", "base": doc["revision"]},
            format="json",
        ).status_code
        == 400
    )

    # page B: an instance of it, with its own text (an override)
    listed = c.get(url(site, "components/")).json()["components"]
    assert [x["name"] for x in listed] == ["Shipping note"] and listed[0]["uses"] == 1
    other = open_(b)
    inst = {**listed[0]["block"], "id": "binst0001", "component": {"ref": ref, "version": 1},
            "text": "Free shipping in Kyiv"}  # fmt: skip
    r = save(b, other, [*other["blocks"], inst])
    assert r.status_code == 200, r.json()
    other = r.json()
    assert other["instances"]["binst0001"]["overrides"] == ["text"]
    for bad in ({"ref": "cnosuch00", "version": 1}, {"ref": ref, "version": 9}, {"ref": "x", "version": 1}):
        assert save(b, other, [*other["blocks"][:-1], {**inst, "component": bad}]).status_code == 400, bad

    # page A changes its instance; what the update would do is shown first, nothing saved
    doc_blocks = [{**x, "text": "Free shipping over 500", "style": {"base": {"margin_top": "24px"}}}
                  if x["id"] == "bnote0001" else x for x in doc["blocks"]]  # fmt: skip
    doc = save(a, doc, doc_blocks).json()
    assert doc["instances"]["bnote0001"]["overrides"] == ["text", "style.base"]
    push = url(site, f"components/{ref}/push/?path={a}")
    dry = c.post(push, {"block": "bnote0001", "base": doc["revision"], "dry_run": True}, format="json").json()
    assert dry["version"] == 2 and dry["instances"] == 2 and not dry["blocked"]
    on_b = next(p for p in dry["pages"] if p["path"] == b)["instances"][0]
    assert on_b["kept"] == ["text"] and [x["key"] for x in on_b["changes"]] == ["style.base"]
    on_a = next(p for p in dry["pages"] if p["path"] == a)["instances"][0]
    assert on_a["kept"] == [] and on_a["changes"] == [], "the instance the master is made from: the master itself"
    assert open_(b)["revision"] == other["revision"], "a dry run saves nothing"

    r = c.post(push, {"block": "bnote0001", "base": doc["revision"]}, format="json")
    assert r.status_code == 200, r.json()
    assert r.json()["version"] == 2 and r.json()["pages"] == 2
    after_b = open_(b)
    mine = next(x for x in after_b["blocks"] if x["id"] == "binst0001")
    assert mine["text"] == "Free shipping in Kyiv", "the override is kept"
    assert mine["style"] == {"base": {"margin_top": "24px"}} and mine["component"]["version"] == 2
    assert after_b["revision"] != other["revision"]
    assert AuditLog.objects.filter(details__action="visual_component_updated").count() == 1

    # the global change undone: version 1 back as version 3, everywhere, overrides still kept
    rev = url(site, f"components/{ref}/revert/")
    assert c.post(rev, {"version": 1, "dry_run": True}, format="json").json()["instances"] == 2
    r = c.post(rev, {"version": 1}, format="json")
    assert r.status_code == 200 and r.json()["version"] == 3
    mine = next(x for x in open_(b)["blocks"] if x["id"] == "binst0001")
    assert mine["text"] == "Free shipping in Kyiv" and mine["style"] == {"base": {"margin_top": "8px"}}
    assert next(x for x in open_(a)["blocks"] if x["id"] == "bnote0001")["text"] == "Free shipping"

    # deleted only when unused: detached (the mark removed) on both pages first
    assert c.delete(url(site, f"components/{ref}/")).status_code == 400
    for path in (a, b):
        d = open_(path)
        assert save(path, d, [{k: v for k, v in x.items() if k != "component"} for x in d["blocks"]]).status_code == 200
    assert c.patch(url(site, f"components/{ref}/"), {"description": "A line"}, format="json").status_code == 200
    assert c.delete(url(site, f"components/{ref}/")).status_code == 204
    assert c.get(url(site, "components/")).json()["components"] == []


def test_a_change_one_page_would_refuse_changes_no_page(ai_run, admin, monkeypatch):
    from apps.visualeditor import components as comps

    site = ai_run.site
    c = api(admin)
    pages = [p["path"] for p in c.get(url(site)).json()["pages"]][:2]
    refs = {}
    for i, path in enumerate(pages):
        doc = c.get(url(site, f"page/?path={path}")).json()
        block = {"id": f"bcta0000{i}", "type": "cta", "text": "Go", "href": "/"}
        if refs:
            block["component"] = {"ref": refs["ref"], "version": 1}
        doc = c.put(url(site, f"page/?path={path}"), {"document": {**doc, "blocks": [*doc["blocks"], block]},
                                                      "base": doc["revision"]}, format="json").json()  # fmt: skip
        if not refs:
            made = {"block": block["id"], "name": "Go", "base": doc["revision"]}
            refs = c.post(url(site, f"components/?path={path}"), made, format="json").json()
    before = {p: c.get(url(site, f"page/?path={p}")).json()["revision"] for p in pages}
    calls = []
    real = comps._plan

    def refusing(comp, new, version, **kw):  # the second page's checks refuse what the update makes of it
        plan = real(comp, new, version, **kw)
        calls.append(len(plan))
        page, content, report = plan[-1]
        content["blocks"][-1]["href"] = "https://elsewhere.example/"
        return plan

    monkeypatch.setattr(comps, "_plan", refusing)
    first = c.get(url(site, f"page/?path={pages[0]}")).json()
    blocks = [{**x, "text": "Go now"} if x["id"] == "bcta00000" else x for x in first["blocks"]]
    first = c.put(url(site, f"page/?path={pages[0]}"), {"document": {**first, "blocks": blocks},
                                                        "base": first["revision"]}, format="json").json()  # fmt: skip
    before[pages[0]] = first["revision"]
    r = c.post(url(site, f"components/{refs['ref']}/push/?path={pages[0]}"),
               {"block": "bcta00000", "base": first["revision"]}, format="json")  # fmt: skip
    assert r.status_code == 400 and calls == [2]
    assert {p: c.get(url(site, f"page/?path={p}")).json()["revision"] for p in pages} == before
    assert c.get(url(site, "components/")).json()["components"][0]["version"] == 1, "no new version either"


def test_variants_of_a_component_each_its_own_master(ai_run, admin):
    site = ai_run.site
    c = api(admin)
    a, b = [p["path"] for p in c.get(url(site)).json()["pages"]][:2]

    def open_(path):
        return c.get(url(site, f"page/?path={path}")).json()

    def save(path, doc, blocks):
        return c.put(url(site, f"page/?path={path}"), {"document": {**doc, "blocks": blocks}, "base": doc["revision"]},
                     format="json")  # fmt: skip

    def inst(path):
        return next(x for x in open_(path)["blocks"] if x.get("component"))

    doc = open_(a)
    doc = save(a, doc, [*doc["blocks"], {"id": "bnote0001", "type": "callout", "text": "Note"}]).json()
    ref = c.post(url(site, f"components/?path={a}"), {"block": "bnote0001", "name": "Note", "base": doc["revision"]},
                 format="json").json()["ref"]  # fmt: skip
    master = c.get(url(site, "components/")).json()["components"][0]["block"]
    other = open_(b)
    dark = {**master, "id": "bdark0001", "component": {"ref": ref, "version": 1},
            "style": {"base": {"background_color": "#111111", "color": "#ffffff"}}}  # fmt: skip
    other = save(b, other, [*other["blocks"], dark]).json()

    # B's instance as a new variant: B's instance is of it now; A's, of the default, is not touched
    a_rev = open_(a)["revision"]
    variants = url(site, f"components/{ref}/variants/?path={b}")
    for bad in ("Dark!", "default", ""):
        assert c.post(variants, {"block": "bdark0001", "name": bad, "base": other["revision"]},
                      format="json").status_code == 400, bad  # fmt: skip
    r = c.post(variants, {"block": "bdark0001", "name": "dark", "base": other["revision"]}, format="json")
    assert r.status_code == 200, r.json()
    assert r.json()["version"] == 2
    page_b = r.json()["page"]
    assert page_b["instances"]["bdark0001"]["variant"] == "dark" and page_b["instances"]["bdark0001"]["overrides"] == []
    assert open_(a)["revision"] == a_rev and inst(a)["component"] == {"ref": ref, "version": 1}
    assert not open_(a)["instances"]["bnote0001"]["stale"], "its variant did not change: nothing to update"
    listed = c.get(url(site, "components/")).json()["components"][0]
    assert set(listed["variants"]) == {"default", "dark"}
    named_default = [{**x, "component": {**x["component"], "variant": "default"}} if x.get("component") else x
                     for x in page_b["blocks"]]  # fmt: skip
    assert save(b, page_b, named_default).status_code == 400, "the default is no variant's name"

    # the default's master updated from A: B (dark) unchanged, and the other way round
    doc = open_(a)
    doc = save(a, doc, [{**x, "text": "Note, v3"} if x["id"] == "bnote0001" else x for x in doc["blocks"]]).json()
    r = c.post(url(site, f"components/{ref}/push/?path={a}"), {"block": "bnote0001", "base": doc["revision"]},
               format="json")  # fmt: skip
    assert r.status_code == 200 and r.json()["pages"] == 1, r.json()
    assert inst(b)["text"] == "Note" and open_(b)["revision"] == page_b["revision"]
    page_b = open_(b)
    page_b = save(b, page_b, [{**x, "text": "Dark note"} if x["id"] == "bdark0001" else x
                              for x in page_b["blocks"]]).json()  # fmt: skip
    a_rev = open_(a)["revision"]
    r = c.post(url(site, f"components/{ref}/push/?path={b}"), {"block": "bdark0001", "base": page_b["revision"]},
               format="json")  # fmt: skip
    assert r.status_code == 200 and r.json()["pages"] == 1
    assert open_(a)["revision"] == a_rev and inst(a)["text"] == "Note, v3"
    assert c.get(url(site, "components/")).json()["components"][0]["variants"]["dark"]["text"] == "Dark note"

    # a variant out: not while a page shows it, never the default; then the next version without it
    gone = url(site, f"components/{ref}/variants/dark/")
    r = c.delete(gone)
    assert r.status_code == 400 and "switch or detach" in r.json()["detail"]
    assert c.delete(url(site, f"components/{ref}/variants/default/")).status_code == 400
    page_b = open_(b)
    detached = [{k: v for k, v in x.items() if k != "component"} if x["id"] == "bdark0001" else x
                for x in page_b["blocks"]]  # fmt: skip
    assert save(b, page_b, detached).status_code == 200
    r = c.delete(gone)
    assert r.status_code == 200, r.json()
    listed = c.get(url(site, "components/")).json()["components"][0]
    assert set(listed["variants"]) == {"default"} and listed["version"] == r.json()["version"]
    assert inst(a)["text"] == "Note, v3", "the default's instances unchanged"


def test_properties_say_what_an_instance_may_change_and_a_slot_is_a_sections_blocks(ai_run, admin):
    site = ai_run.site
    c = api(admin)
    a, b = [p["path"] for p in c.get(url(site)).json()["pages"]][:2]

    def open_(path):
        return c.get(url(site, f"page/?path={path}")).json()

    def save(path, doc, blocks):
        return c.put(url(site, f"page/?path={path}"), {"document": {**doc, "blocks": blocks}, "base": doc["revision"]},
                     format="json")  # fmt: skip

    def edit(blocks, block_id, **fields):
        return [{**x, **fields} if x["id"] == block_id else x for x in blocks]

    doc = open_(a)
    doc = save(a, doc, [*doc["blocks"], {"id": "bnote0001", "type": "callout", "text": "Note"}]).json()
    ref = c.post(url(site, f"components/?path={a}"), {"block": "bnote0001", "name": "Note", "base": doc["revision"]},
                 format="json").json()["ref"]  # fmt: skip
    other = open_(b)
    styled = {"id": "binst0001", "type": "callout", "text": "Note", "component": {"ref": ref, "version": 1},
              "style": {"base": {"margin_top": "40px"}}}  # fmt: skip
    other = save(b, other, [*other["blocks"], styled]).json()  # a style of its own while everything is open

    comp = url(site, f"components/{ref}/")
    assert c.patch(comp, {"properties": ["href"]}, format="json").status_code == 400, "a callout has no link"
    assert c.patch(comp, {"properties": ["text"]}, format="json").json()["properties"] == ["text"]
    props = c.get(url(site, "components/")).json()["components"][0]["properties"]
    assert props == [{"name": "text", "kind": "text", "open": True}, {"name": "style", "kind": "style", "open": False}]
    other = open_(b)
    assert other["instances"]["binst0001"]["locked"] == ["style"]

    # its own text: open; a new style of its own: refused; the style it had: left to the next master
    r = save(b, other, edit(other["blocks"], "binst0001", style={"base": {"margin_top": "8px"}}))
    assert r.status_code == 400 and "style is the component's own" in str(r.json())
    r = save(b, other, edit(other["blocks"], "binst0001", text="Its own words"))
    assert r.status_code == 200, r.json()
    doc = open_(a)
    doc = save(a, doc, edit(doc["blocks"], "bnote0001", text="Master words")).json()
    dry = c.post(url(site, f"components/{ref}/push/?path={a}"),
                 {"block": "bnote0001", "base": doc["revision"], "dry_run": True}, format="json").json()  # fmt: skip
    on_b = next(p for p in dry["pages"] if p["path"] == b)["instances"][0]
    assert on_b["kept"] == ["text"] and [x["key"] for x in on_b["changes"]] == ["style.base"]
    c.post(url(site, f"components/{ref}/push/?path={a}"), {"block": "bnote0001", "base": doc["revision"]},
           format="json")  # fmt: skip
    mine = next(x for x in open_(b)["blocks"] if x["id"] == "binst0001")
    assert mine["text"] == "Its own words" and "style" not in mine, "a locked property is the master's again"

    # a section's slot: its blocks are the instance's own only while "children" is open
    doc = open_(a)
    sec = {"id": "bsec00001", "type": "section", "style": {"base": {"columns": "2"}},
           "children": [{"id": "bkid00001", "type": "paragraph", "text": "One"}]}  # fmt: skip
    doc = save(a, doc, [*doc["blocks"], sec]).json()
    sref = c.post(url(site, f"components/?path={a}"), {"block": "bsec00001", "name": "Pair", "base": doc["revision"]},
                  format="json").json()["ref"]  # fmt: skip
    assert c.patch(url(site, f"components/{sref}/"), {"properties": ["style"]}, format="json").status_code == 200
    doc = open_(a)
    two = [{"id": "bkid00001", "type": "paragraph", "text": "One"}, {"id": "bkid00002", "type": "paragraph",
                                                                      "text": "Two"}]  # fmt: skip
    assert save(a, doc, edit(doc["blocks"], "bsec00001", children=two)).status_code == 400
    assert c.patch(url(site, f"components/{sref}/"), {"properties": ["style", "children"]},
                   format="json").status_code == 200  # fmt: skip
    assert save(a, doc, edit(doc["blocks"], "bsec00001", children=two)).status_code == 200


def test_a_component_in_a_components_section_follows_its_own_master_everywhere(ai_run, admin):
    site = ai_run.site
    c = api(admin)
    a, b = [p["path"] for p in c.get(url(site)).json()["pages"]][:2]

    def open_(path):
        return c.get(url(site, f"page/?path={path}")).json()

    def save(path, doc, blocks):
        return c.put(url(site, f"page/?path={path}"), {"document": {**doc, "blocks": blocks}, "base": doc["revision"]},
                     format="json")  # fmt: skip

    def make(path, block, name):
        doc = open_(path)
        r = c.post(url(site, f"components/?path={path}"), {"block": block, "name": name, "base": doc["revision"]},
                   format="json")  # fmt: skip
        assert r.status_code == 200, r.json()
        return r.json()["ref"]

    # a button made a component, then the section that holds it: the master keeps the button's mark
    doc = open_(a)
    sec = {"id": "bsec00001", "type": "section", "children": [
        {"id": "btxt00001", "type": "paragraph", "text": "Ready?"},
        {"id": "bbtn00001", "type": "button", "text": "Buy", "href": "/"}]}  # fmt: skip
    assert save(a, doc, [*doc["blocks"], sec]).status_code == 200
    button = make(a, "bbtn00001", "Buy button")
    banner = make(a, "bsec00001", "Banner")
    listed = {x["ref"]: x for x in c.get(url(site, "components/")).json()["components"]}
    assert listed[banner]["block"]["children"][1]["component"] == {"ref": button, "version": 1}
    assert open_(a)["instances"]["bsec00001"]["overrides"] == []

    # page B: an instance of the banner, with the button inside it as an instance of its own
    other = open_(b)
    kids = [{**x, "id": f"bkid0000{j}"} for j, x in enumerate(listed[banner]["block"]["children"])]
    inst = {"id": "bsec00002", "type": "section", "component": {"ref": banner, "version": 1}, "children": kids}
    other = save(b, other, [*other["blocks"], inst]).json()
    assert {"bsec00002", "bkid00001"} <= set(other["instances"]) and other["instances"]["bsec00002"]["overrides"] == []

    # the button's new master: the banner's next version holds it, and both reach both pages
    doc = open_(a)
    doc = save(a, doc, [{**x, "children": [{**k, "text": "Buy now"} if k["id"] == "bbtn00001" else k
                                           for k in x["children"]]} if x["id"] == "bsec00001" else x
                        for x in doc["blocks"]]).json()  # fmt: skip
    push = url(site, f"components/{button}/push/?path={a}")
    dry = c.post(push, {"block": "bbtn00001", "base": doc["revision"], "dry_run": True}, format="json").json()
    assert dry["holders"] == ["Banner"] and dry["instances"] == 2
    assert c.post(push, {"block": "bbtn00001", "base": doc["revision"]}, format="json").status_code == 200
    listed = {x["ref"]: x for x in c.get(url(site, "components/")).json()["components"]}
    assert listed[button]["version"] == 2 and listed[banner]["version"] == 2
    inner = listed[banner]["block"]["children"][1]
    assert inner["text"] == "Buy now" and inner["component"] == {"ref": button, "version": 2}
    for path, sid, bid in ((a, "bsec00001", "bbtn00001"), (b, "bsec00002", "bkid00001")):
        page = open_(path)
        section = next(x for x in page["blocks"] if x["id"] == sid)
        assert section["component"]["version"] == 2 and section["children"][1]["text"] == "Buy now"
        assert page["instances"][sid]["overrides"] == [] and not page["instances"][sid]["stale"]
        assert page["instances"][bid]["version"] == 2

    # a slot locked keeps the button the master's
    def inner_as(path, sid, bid, **fields):
        page = open_(path)
        return page, [{**x, "children": [({k: v for k, v in {**y, **fields}.items() if v is not None})
                                         if y["id"] == bid else y for y in x["children"]]} if x["id"] == sid else x
                      for x in page["blocks"]]  # fmt: skip

    assert c.patch(url(site, f"components/{banner}/"), {"properties": ["style"]}, format="json").status_code == 200
    r = save(b, *inner_as(b, "bsec00002", "bkid00001", text="Mine"))
    assert r.status_code == 400 and "children is the component's own" in str(r.json())

    # the inner component stays while a master shows it, even with no page showing it any more
    assert c.patch(url(site, f"components/{banner}/"), {"properties": None}, format="json").status_code == 200
    for path, sid, bid in ((a, "bsec00001", "bbtn00001"), (b, "bsec00002", "bkid00001")):
        assert save(path, *inner_as(path, sid, bid, component=None)).status_code == 200
    r = c.delete(url(site, f"components/{button}/"))
    assert r.status_code == 400 and "«Banner» shows this component" in str(r.json())


def test_a_page_saved_as_a_template_starts_a_page_and_remakes_another(ai_run, admin):
    from apps.aigen import media

    site = ai_run.site
    c = api(admin)
    a, b = [p["path"] for p in c.get(url(site)).json()["pages"]][:2]

    def open_(path):
        return c.get(url(site, f"page/?path={path}")).json()

    # page A: a section with an image, and a callout made a component; saved as a template
    asset = media.ingest(site, media._png(8, 8, (1, 2, 3)), "a.png", admin, source_kind="upload", license="own")
    doc = open_(a)
    text = {"id": "btxt00001", "type": "paragraph", "text": "Beside it", "style": {"base": {"color": "#112233"}}}
    image = {"id": "bimg00001", "type": "image", "asset": asset.pk, "alt": "A", "caption": ""}
    sec = {"id": "bsec00001", "type": "section", "children": [image, text]}
    note = {"id": "bnote0001", "type": "callout", "text": "Note"}
    doc = c.put(url(site, f"page/?path={a}"), {"document": {**doc, "blocks": [sec, note]}, "base": doc["revision"]},
                format="json").json()  # fmt: skip
    ref = c.post(url(site, f"components/?path={a}"), {"block": "bnote0001", "name": "Note", "base": doc["revision"]},
                 format="json").json()["ref"]  # fmt: skip
    doc = open_(a)
    stale = c.post(url(site, f"templates/?path={a}"), {"name": "Feature", "base": doc["revision"] - 1}, format="json")
    assert stale.status_code == 400
    r = c.post(url(site, f"templates/?path={a}"), {"name": " Feature ", "description": "Image + note",
                                                   "base": doc["revision"]}, format="json")  # fmt: skip
    assert r.status_code == 201, r.json()
    tid = r.json()["id"]
    assert r.json()["name"] == "Feature" and r.json()["blocks"] == 4 and r.json()["types"] == ["section", "callout"]
    again = c.post(url(site, f"templates/?path={a}"), {"name": "Feature", "base": doc["revision"]}, format="json")
    assert again.status_code == 400 and "already" in str(again.json())

    # page B remade with it: first what changes, nothing saved; then its next revision, new ids, its title kept
    other = open_(b)
    apply = url(site, f"templates/{tid}/apply/?path={b}")
    dry = c.post(apply, {"base": other["revision"], "dry_run": True}, format="json").json()
    assert dry["added"] == 4 and dry["removed"] == len(list(blockstyle.walk(other["blocks"])))
    assert {x["kind"] for x in dry["changes"]} == {"added", "removed"} and dry["notes"] == []
    assert open_(b)["revision"] == other["revision"]
    r = c.post(apply, {"base": other["revision"]}, format="json")
    assert r.status_code == 200, r.json()
    made = r.json()["page"]
    assert made["title"] == other["title"] and [x["type"] for x in made["blocks"]] == ["section", "callout"]
    ids = {x["id"] for x in blockstyle.walk(made["blocks"])}
    assert not ids & {"bsec00001", "bimg00001", "btxt00001", "bnote0001"}, "a template's blocks get new ids"
    assert made["blocks"][0]["children"][1]["style"] == {"base": {"color": "#112233"}}
    assert made["blocks"][1]["component"] == {"ref": ref, "version": 1}
    assert made["instances"][made["blocks"][1]["id"]]["name"] == "Note"
    assert c.post(apply, {"base": other["revision"]}, format="json").status_code == 400, "the page changed since"

    # a new page made of it; what the site no longer has is left out and said
    detach = open_(a)
    blocks = [{k: v for k, v in x.items() if k != "component"} for x in detach["blocks"]]
    c.put(url(site, f"page/?path={a}"), {"document": {**detach, "blocks": blocks}, "base": detach["revision"]},
          format="json")  # fmt: skip
    detach = open_(b)
    blocks = [{k: v for k, v in x.items() if k != "component"} for x in detach["blocks"]]
    c.put(url(site, f"page/?path={b}"), {"document": {**detach, "blocks": blocks}, "base": detach["revision"]},
          format="json")  # fmt: skip
    assert c.delete(url(site, f"components/{ref}/")).status_code == 204
    r = c.post(url(site, "pages/"), {"title": "Feature two", "page_type": "custom", "template": tid}, format="json")
    assert r.status_code == 201, r.json()
    new = open_(r.json()["path"])
    assert [x["type"] for x in new["blocks"]] == ["section", "callout"] and "component" not in new["blocks"][1]
    third = open_(a)
    dry = c.post(url(site, f"templates/{tid}/apply/?path={a}"), {"base": third["revision"], "dry_run": True},
                 format="json").json()  # fmt: skip
    assert any("no longer a component" in n for n in dry["notes"])

    listed = c.get(url(site, "templates/")).json()["templates"]
    assert [t["name"] for t in listed] == ["Feature"] and listed[0]["source"] == a
    assert c.delete(url(site, f"templates/{tid}/")).status_code == 204
    assert c.get(url(site, "templates/")).json()["templates"] == []
    assert c.post(url(site, "pages/"), {"title": "X", "page_type": "custom", "template": tid},
                  format="json").status_code == 400  # fmt: skip


def test_a_designed_page_is_translated_text_by_text_keeping_its_layout(ai_run, admin):
    from apps.aigen import services as aigen
    from apps.aigen.models import GeneratedPage

    site = ai_run.site
    aigen.add_locale(ai_run, "pl-PL", admin)
    c = api(admin)
    a = next(p["path"] for p in c.get(url(site, "pages/")).json()["pages"] if p["primary"] and p["status"] != "planned")
    doc = c.get(url(site, f"page/?path={a}")).json()
    text = {"id": "btxt00001", "type": "paragraph", "text": "Read our menu today",
            "html": 'Read <a href="/">our <strong>menu</strong></a> today'}  # fmt: skip
    button = {"id": "bbtn00001", "type": "button", "text": "Order", "href": "/", "style": {"base": {"color": "#123"}}}
    section = {"id": "bsec00001", "type": "section", "style": {"base": {"columns": "2"}}, "children": [text, button]}
    doc = c.put(url(site, f"page/?path={a}"), {"document": {**doc, "blocks": [section]}, "base": doc["revision"]},
                format="json").json()  # fmt: skip
    saved = c.post(url(site, f"templates/?path={a}"), {"name": "Menu", "base": doc["revision"]}, format="json")
    tid = saved.json()["id"]

    # a new page from it, in Polish at once: its texts translated, its layout the source's
    pages = url(site, "pages/")
    bad = c.post(pages, {"title": "Menu", "page_type": "custom", "template": tid, "locales": ["de"]}, format="json")
    assert bad.status_code == 400 and not GeneratedPage.objects.filter(title="Menu").exists(), "no page made half"
    r = c.post(pages, {"title": "Menu", "page_type": "custom", "template": tid, "locales": ["pl-PL"]}, format="json")
    assert r.status_code == 201, r.json()
    assert r.json()["translating"] == ["pl-PL"]
    uk = GeneratedPage.objects.get(run=ai_run, title="Menu", locale="uk-UA")
    pl = GeneratedPage.objects.get(run=ai_run, logical_id=uk.logical_id, locale="pl-PL")
    src, out = uk.current_revision.content, pl.current_revision.content
    assert out["title"] == "[pl-PL] Menu" and out["slug"].startswith("pl-pl-")
    sec = out["blocks"][0]
    assert sec["type"] == "section" and sec["style"] == {"base": {"columns": "2"}}
    para, button = sec["children"]
    assert para["html"] == '[pl-PL] Read <a href="/">our <strong>menu</strong></a> today'
    assert para["text"] == "[pl-PL] Read our menu today"
    assert button == {**src["blocks"][0]["children"][1], "id": button["id"], "text": "[pl-PL] Order"}
    ids = {b["id"] for b in [sec, para, button]}
    assert not ids & {b["id"] for b in [src["blocks"][0], *src["blocks"][0]["children"]]}, "new ids: own classes"
    assert pl.current_revision.prompt_version.preset.purpose == "migration_translate"

    # a page made in the main language only, translated later from the Page Manager
    r = c.post(pages, {"title": "Later", "page_type": "custom", "template": tid}, format="json").json()
    listed = {p["path"]: p for p in c.get(pages).json()["pages"]}
    assert listed[r["path"]]["untranslated"] == ["pl-PL"] and listed[a]["untranslated"] == []
    translate = url(site, f"pages/translate/?path={r['path']}")
    est = c.post(translate, {"locales": ["pl-PL"], "dry_run": True}, format="json").json()
    assert est["problems"] == [] and est["missing"] == ["pl-PL"] and float(est["usd"]) > 0
    assert c.post(translate, {"locales": ["pl-PL"]}, format="json").status_code == 200
    assert {p["path"]: p for p in c.get(pages).json()["pages"]}[r["path"]]["untranslated"] == []
    again = c.post(translate, {"locales": ["pl-PL"], "dry_run": True}, format="json").json()
    assert any("Not a language this page lacks" in p for p in again["problems"])


def test_every_text_of_a_designed_page_is_a_segment_and_one_left_out_stays(ai_run, admin):
    from apps.aigen.services import layout

    site = ai_run.site
    c = api(admin)
    a = next(p["path"] for p in c.get(url(site, "pages/")).json()["pages"] if p["status"] != "planned")
    doc = c.get(url(site, f"page/?path={a}")).json()
    blocks = [
        {"id": "bfaq00001", "type": "faq", "text": "Questions", "collapse": "one",
         "qa": [{"q": "Why?", "a": "See the shop", "a_html": 'See <a href="/">the shop</a>'}]},
        {"id": "blst00001", "type": "list", "items": ["One", "Two"], "items_html": ["<b>One</b>", ""]},
        {"id": "btbl00001", "type": "table", "rows": [["Size", "Price"], ["S", "10"]], "header": True},
        {"id": "btab00001", "type": "tabs", "tabs": [{"label": "A", "text": "Alpha"}, {"label": "B", "text": "Beta"}]},
    ]  # fmt: skip
    doc = c.put(url(site, f"page/?path={a}"), {"document": {**doc, "blocks": blocks}, "base": doc["revision"]},
                format="json").json()  # fmt: skip
    revision = AiSource(site)._find(a).current_revision
    assert layout.designed(revision.content)
    items = layout.segments(revision.content, revision.pk, 7)
    texts = [x["text"] for x in items]
    for wanted in ("Questions", "Why?", "See <1>the shop</1>", "<1>One</1>", "Two", "Size", "10", "Alpha", "B"):
        assert wanted in texts, wanted
    assert all(x["id"].startswith(f"r{revision.pk}-v7-s") for x in items)

    def answer(x):
        if x["text"] == "Two":
            return None  # left out
        if x["text"] == "See <1>the shop</1>":
            return {"id": x["id"], "text": "Zobacz sklep"}  # the placeholder lost
        return {"id": x["id"], "text": x["text"] if x["kind"] == "slug" else f"PL {x['text']}"}

    content, _, missing = layout.content_of({"segments": [r for r in map(answer, items) if r]})
    assert sorted(missing) == ["See <1>the shop</1>", "Two"]
    faq, lst, table, tabs = content["blocks"]
    assert faq["text"] == "PL Questions" and faq["collapse"] == "one" and faq["qa"][0]["q"] == "PL Why?"
    assert faq["qa"][0]["a_html"] == 'See <a href="/">the shop</a>', "kept in the source language"
    assert lst["items_html"][0] == "PL <strong>One</strong>" and lst["items"] == ["PL One", "Two"]
    assert table["rows"] == [["PL Size", "PL Price"], ["PL S", "PL 10"]] and table["header"] is True
    assert tabs["tabs"] == [{"label": "PL A", "text": "PL Alpha"}, {"label": "PL B", "text": "PL Beta"}]
    assert layout.content_of({"segments": [{"id": "s1", "text": "x"}]})[0] is None


# --- the assistant on the design system -------------------------------------------------------------------------
def test_the_assistant_proposes_design_tokens_and_the_operator_applies_them(ai_run, admin, fake_claude):
    site = ai_run.site
    c = api(admin)
    before = c.get(url(site, "design/")).json()
    r = c.post(url(site, "design/ai/"), {"prompt": "Softer, rounder cards", "key": "d1"}, format="json")
    assert r.status_code == 202, r.json()
    run = c.get(url(site, f"design/ai/{r.json()['id']}/")).json()
    assert run["status"] == "proposed", run
    assert {x["name"]: x["after"] for x in run["changes"]}["shadow"] == "soft"
    assert next(x for x in run["changes"] if x["name"] == "shadow")["before"] == before["shown"]["shadow"]
    asked = [x for x in fake_claude.calls if x.kind == "design_edit"][0]
    assert site.domain.name in asked.prompt and '"radius"' in asked.prompt and "serif-1" in asked.prompt
    assert c.get(url(site, "design/")).json()["revision"] == before["revision"], "nothing changed until applied"

    state = c.post(url(site, f"design/ai/{run['id']}/apply/")).json()
    assert state["revision"] == before["revision"] + 1 and state["set"]["shadow"] == "soft"
    assert c.get(url(site, f"design/ai/{run['id']}/")).json()["status"] == "applied"

    # what the operator's own change may not do, Claude's may not either: refused twice, failed, nothing kept
    for prompt, why in (("Pale headings", "contrast"), ("Some css", "custom_css: not a design token")):
        bad = c.post(url(site, "design/ai/"), {"prompt": prompt, "key": prompt}, format="json").json()
        bad = c.get(url(site, f"design/ai/{bad['id']}/")).json()
        assert bad["status"] == "failed" and why in bad["error"], (prompt, bad)
    asks = c.post(url(site, "design/ai/"), {"prompt": "ask me", "key": "d4"}, format="json").json()
    assert c.get(url(site, f"design/ai/{asks['id']}/")).json()["status"] == "clarify"

    # asked on an older design: stale, asked again
    old = c.post(url(site, "design/ai/"), {"prompt": "Rounder", "key": "d5"}, format="json").json()
    c.put(url(site, "design/"), {"changes": {"radius": "2"}, "base": state["revision"]}, format="json")
    r = c.post(url(site, f"design/ai/{old['id']}/apply/"))
    assert r.status_code == 400 and "ask again" in r.json()["detail"]
    assert c.get(url(site, f"design/ai/{old['id']}/")).json()["status"] == "stale"
