"""Visual Editor in the browser, on kava.test (written and deployed by test_ai_generator.py, which runs first): the
whole slice — pick a heading on the canvas, change its text and spacing, see it per breakpoint, undo and redo, add a
block, move it, delete another, save, reload the editor, see the preview, restore the earlier revision."""

import re

from playwright.sync_api import expect


def box_of(page, locator):
    """Where a canvas block is once it stands still: the canvas swaps a block's HTML for the live render after it
    loads, and a block being swapped has no box for a moment."""
    for _ in range(100):
        box = locator.bounding_box()
        if box:
            return box
        page.wait_for_timeout(100)
    raise AssertionError(f"{locator} has no box")


def test_a_page_is_edited_on_the_canvas_saved_reloaded_previewed_and_restored(page):
    found = page.request.get("/api/sites/?q=kava.test").json()["results"]
    site = next(s for s in found if s["domain_name"] == "kava.test")
    api = f"/api/sites/{site['id']}"
    info = page.request.get(f"{api}/visual-editor/").json()
    assert info["support"]["level"] == "native", info["support"]
    path = next(p["path"] for p in info["pages"] if p["page_type"] == "article")
    before = page.request.get(f"{api}/visual-editor/page/?path={path}").json()
    page.goto(f"/sites/{site['id']}/visual?path={path}")
    canvas = page.frame_locator("iframe[title='Canvas']")
    blocks = canvas.locator("[data-ve]")
    heading = canvas.locator("[data-ve-type='heading']").first
    expect(heading).to_be_visible(timeout=30_000)
    expect(blocks).to_have_count(len(before["blocks"]))
    page.get_by_role("switch", name="Autosave").uncheck()  # saved by hand here: autosave has its own test

    # select on the canvas (where the heading is), change its text and its spacing
    box = box_of(page, heading)
    page.mouse.click(box["x"] + 10, box["y"] + box["height"] / 2)
    expect(page.get_by_text("Style · Desktop")).to_be_visible()
    page.get_by_label("Text", exact=True).fill("Edited on the canvas")
    expect(canvas.get_by_text("Edited on the canvas")).to_be_visible()
    expect(page.get_by_text(re.compile(r"^Unsaved"))).to_be_visible()
    page.get_by_placeholder("e.g. 24px").first.fill("48px")  # margin top, desktop
    first = canvas.locator("[data-ve-type='heading'] > *").first
    expect(first).to_have_css("margin-top", "48px")

    # breakpoints: the canvas narrows, the desktop value is inherited
    page.get_by_text("Mobile portrait", exact=True).click()
    expect(page.locator("iframe[title='Canvas']")).to_have_attribute("style", re.compile(r"width: 375px"))
    expect(page.get_by_text("from Desktop").first).to_be_visible()
    page.get_by_text("Desktop", exact=True).click()

    page.get_by_role("button", name="Undo").click()
    expect(first).not_to_have_css("margin-top", "48px")
    page.get_by_role("button", name="Redo").click()
    expect(first).to_have_css("margin-top", "48px")

    # add a block after the heading, move it to the top, delete the last block
    page.get_by_role("tab", name="Add").click()
    page.get_by_role("button", name="Call to action").click()
    expect(blocks).to_have_count(len(before["blocks"]) + 1)
    expect(canvas.get_by_text("Learn more")).to_be_visible()
    nav = page.get_by_role("tabpanel")
    cta = nav.locator("[data-testid^='nav-']").filter(has_text="Learn more")
    items = nav.locator("[data-testid^='nav-']")
    at = next(i for i in range(items.count()) if "Learn more" in items.nth(i).inner_text())

    def menu_item(row, name):  # a menu closing still fades out for a moment: opened once none is left
        expect(page.get_by_role("menu")).to_have_count(0)
        row.get_by_role("button", name="Block actions").click()
        item = page.get_by_role("menuitem", name=name)
        expect(item).to_have_count(1)
        return item

    for _ in range(at):  # up to the top, one step at a time
        menu_item(cta, "Move up").click()
    expect(items.first).to_contain_text("Learn more")
    nav.get_by_text("Page", exact=True).click()  # nothing selected: the page's own fields
    menu_item(nav.locator("[data-testid^='nav-']").last, "Delete").click()
    expect(blocks).to_have_count(len(before["blocks"]))

    page.get_by_role("button", name="Save draft").click()
    expect(page.get_by_text("Saved", exact=True)).to_be_visible(timeout=20_000)
    saved = page.request.get(f"{api}/visual-editor/page/?path={path}").json()
    texts = [b.get("text") for b in saved["blocks"]]
    assert "Edited on the canvas" in texts and "Learn more" in texts and saved["revision"] != before["revision"]
    assert texts.index("Learn more") == 0, "moved to the top"
    edited = next(b for b in saved["blocks"] if b.get("text") == "Edited on the canvas")
    assert edited["style"]["base"] == {"margin_top": "48px"}
    kept = {b["id"] for b in before["blocks"]} & {b["id"] for b in saved["blocks"]}
    assert len(kept) == len(before["blocks"]) - 1, "every block kept its id but the deleted one"

    # a reload opens what was saved
    page.reload()
    expect(canvas.get_by_text("Edited on the canvas")).to_be_visible(timeout=30_000)
    expect(page.get_by_text("Saved", exact=True)).to_be_visible()

    # the preview (the next release, built from the saved revision) shows it, with no trace of the editor
    with page.expect_popup() as opened:
        page.get_by_role("button", name="Preview").click()
    preview = opened.value
    preview.wait_for_load_state()
    shown = preview.content()
    assert "Edited on the canvas" in shown and "Learn more" in shown and "data-ve" not in shown
    preview.close()

    page.get_by_role("button", name="History").click()
    # the earlier revision against the page as saved, in the editor
    expect(page.get_by_text("against the page as it is now")).to_be_visible()
    expect(page.locator(".cm-mergeView").get_by_text("Edited on the canvas").first).to_be_visible()
    page.get_by_role("button", name="Restore").first.click()
    expect(page.get_by_text("Restored as a new revision")).to_be_visible(timeout=20_000)
    expect(canvas.get_by_text("Edited on the canvas")).to_have_count(0)


def test_a_block_is_dragged_on_the_canvas_and_the_page_panned(page):
    found = page.request.get("/api/sites/?q=kava.test").json()["results"]
    site = next(s for s in found if s["domain_name"] == "kava.test")
    api = f"/api/sites/{site['id']}"
    info = page.request.get(f"{api}/visual-editor/").json()
    path = next(p["path"] for p in info["pages"] if p["page_type"] == "article")
    first, second = page.request.get(f"{api}/visual-editor/page/?path={path}").json()["blocks"][:2]
    page.goto(f"/sites/{site['id']}/visual?path={path}")
    canvas = page.frame_locator("iframe[title='Canvas']")
    top = canvas.locator("[data-ve]").first
    expect(top).to_have_attribute("data-ve", first["id"], timeout=30_000)
    page.get_by_role("switch", name="Autosave").uncheck()

    # the second block dragged onto the top of the first: before it
    a = box_of(page, canvas.locator(f"[data-ve='{second['id']}']"))
    b = box_of(page, canvas.locator(f"[data-ve='{first['id']}']"))
    page.mouse.move(a["x"] + 20, a["y"] + a["height"] / 2)
    page.mouse.down()
    page.mouse.move(b["x"] + 20, b["y"] + 4, steps=8)
    expect(page.get_by_test_id("canvas-drop")).to_have_attribute("data-where", "before")
    page.mouse.up()
    expect(page.get_by_test_id("canvas-drop")).to_have_count(0)
    expect(top).to_have_attribute("data-ve", second["id"])
    expect(page.get_by_text(re.compile(r"^Unsaved"))).to_be_visible()
    expect(page.get_by_text("Style · Desktop")).to_be_visible()  # the moved block is selected, not the one under it
    page.get_by_role("button", name="Undo").click()
    expect(top).to_have_attribute("data-ve", first["id"])

    # Space and a drag pan the page: the canvas sideways (it is wider than its place here), the page in it down
    layer = page.get_by_test_id("canvas-layer")
    frame = "e.parentElement.querySelector('iframe[title=Canvas]')"
    panned = f"e => e.parentElement.parentElement.scrollLeft + {frame}.contentWindow.scrollY"
    at = layer.evaluate(panned)
    box = layer.bounding_box()
    page.mouse.move(box["x"] + 400, box["y"] + 300)
    page.keyboard.down(" ")
    page.mouse.down()
    page.mouse.move(box["x"] + 200, box["y"] + 100, steps=5)
    page.mouse.up()
    page.keyboard.up(" ")
    for _ in range(50):
        if layer.evaluate(panned) > at:
            break
        page.wait_for_timeout(100)
    else:
        raise AssertionError("the canvas was not panned")
    expect(top).to_have_attribute("data-ve", first["id"])  # a pan moves nothing


def test_a_section_lays_blocks_out_in_columns_per_breakpoint(page):
    found = page.request.get("/api/sites/?q=kava.test").json()["results"]
    site = next(s for s in found if s["domain_name"] == "kava.test")
    api = f"/api/sites/{site['id']}"
    info = page.request.get(f"{api}/visual-editor/").json()
    path = [p["path"] for p in info["pages"] if p["page_type"] == "article"][-1]
    page.goto(f"/sites/{site['id']}/visual?path={path}")
    canvas = page.frame_locator("iframe[title='Canvas']")
    expect(canvas.locator("[data-ve]").first).to_be_visible(timeout=30_000)

    # a section at the end, two paragraphs into it (Add puts blocks into the selected section)
    page.get_by_role("tab", name="Navigator").click()
    page.get_by_role("tabpanel").get_by_text("Page", exact=True).click()
    page.get_by_role("tab", name="Add").click()
    page.get_by_role("button", name="Section (columns)").click()
    section = canvas.locator("[data-ve-type='section']")
    expect(section).to_have_count(1)
    for _ in range(2):
        page.get_by_role("tab", name="Navigator").click()
        page.get_by_role("tabpanel").locator("[data-testid^='nav-']").filter(has_text="drop blocks here").locator(
            "button"
        ).first.click()
        page.get_by_role("tab", name="Add").click()
        page.get_by_role("button", name="Paragraph").click()
    expect(section.locator("[data-ve-type='paragraph']")).to_have_count(2)
    grid = section.locator("section").first
    expect(grid).to_have_css("display", "grid")  # two columns on desktop, from the new section's default
    one_column, two_columns = re.compile(r"^\S+$"), re.compile(r"^\S+ \S+$")
    expect(grid).to_have_css("grid-template-columns", two_columns)

    # one column on phones: set on mobile portrait, desktop keeps two
    page.get_by_role("tab", name="Navigator").click()
    page.get_by_role("tabpanel").locator("[data-testid^='nav-']").filter(has_text="drop blocks here").locator(
        "button"
    ).first.click()
    page.get_by_text("Mobile portrait", exact=True).click()
    page.get_by_role("textbox", name="Columns").click()
    page.get_by_role("option", name="1", exact=True).click()
    expect(page.locator("iframe[title='Canvas']")).to_have_attribute("style", re.compile(r"width: 375px"))
    expect(grid).to_have_css("grid-template-columns", one_column)
    page.get_by_text("Desktop", exact=True).click()
    expect(grid).to_have_css("grid-template-columns", two_columns)

    page.get_by_role("button", name="Save draft").click()
    expect(page.get_by_text("Saved", exact=True)).to_be_visible(timeout=20_000)
    page.reload()
    expect(canvas.locator("[data-ve-type='section'] [data-ve-type='paragraph']")).to_have_count(2, timeout=30_000)
    saved = page.request.get(f"{api}/visual-editor/page/?path={path}").json()
    sec = next(b for b in saved["blocks"] if b["type"] == "section")
    assert len(sec["children"]) == 2 and sec["style"]["mobile_p"] == {"columns": "1"}
    assert sec["style"]["base"]["columns"] == "2"


def test_the_sites_design_tokens_change_every_page(page):
    found = page.request.get("/api/sites/?q=kava.test").json()["results"]
    site = next(s for s in found if s["domain_name"] == "kava.test")
    api = f"/api/sites/{site['id']}"
    info = page.request.get(f"{api}/visual-editor/").json()
    path = next(p["path"] for p in info["pages"] if p["page_type"] == "article")
    page.goto(f"/sites/{site['id']}/visual?path={path}")
    canvas = page.frame_locator("iframe[title='Canvas']")
    heading = canvas.locator("[data-ve-type='heading'] h2").first
    expect(heading).to_be_visible(timeout=30_000)
    before = heading.evaluate("e => getComputedStyle(e).color")

    page.get_by_role("tab", name="Design").click()
    expect(page.get_by_text(re.compile(r"every one of its \d+ pages"))).to_be_visible()
    primary = page.get_by_role("textbox", name="Primary colour (headings, links)")
    primary.fill("#1a4d8f")
    primary.press("Enter")
    page.once("dialog", lambda d: d.accept())
    page.get_by_role("button", name=re.compile(r"Apply to all \d+ pages")).click()
    expect(page.get_by_text("Design applied to every page")).to_be_visible(timeout=20_000)
    expect(heading).to_have_css("color", "rgb(26, 77, 143)", timeout=30_000)  # the canvas is built again

    design = page.request.get(f"{api}/visual-editor/design/").json()
    assert design["set"]["primary_color"] == "#1a4d8f" and design["history"][0]["author"] == "operator"
    page.once("dialog", lambda d: d.accept())
    page.get_by_role("button", name="Restore").first.click()
    expect(page.get_by_text("The earlier design is back")).to_be_visible(timeout=20_000)
    expect(heading).to_have_css("color", before, timeout=30_000)

    # the assistant on the design system: a proposal of tokens, applied by the operator
    prior = page.request.get(f"{api}/visual-editor/design/").json()["set"]
    ai = page.get_by_test_id("design-ai")
    ai.get_by_label("Ask AI about the design").fill("Rounder cards with softer shadows")
    ai.get_by_role("button", name="Propose").click()
    changes = page.get_by_test_id("design-changes")
    expect(changes).to_contain_text("soft", timeout=20_000)
    page.once("dialog", lambda d: d.accept())
    ai.get_by_role("button", name=re.compile(r"Apply to all \d+ pages")).click()
    expect(page.get_by_test_id("design-changes")).to_have_count(0, timeout=20_000)  # applied: the proposal is gone
    design = page.request.get(f"{api}/visual-editor/design/").json()
    assert design["set"]["shadow"] == "soft"
    # the site's shadows back as they were, for the tests after this one
    back = {"changes": {"shadow": prior.get("shadow"), "radius": prior.get("radius")}, "base": design["revision"]}
    csrf = {"X-CSRFToken": next(c["value"] for c in page.context.cookies() if c["name"] == "csrftoken")}
    assert page.request.put(f"{api}/visual-editor/design/", data=back, headers=csrf).ok


def test_autosave_saves_a_while_after_the_last_change(page):
    found = page.request.get("/api/sites/?q=kava.test").json()["results"]
    site = next(s for s in found if s["domain_name"] == "kava.test")
    api = f"/api/sites/{site['id']}"
    info = page.request.get(f"{api}/visual-editor/").json()
    path = [p["path"] for p in info["pages"] if p["page_type"] == "article"][0]
    before = page.request.get(f"{api}/visual-editor/page/?path={path}").json()
    page.goto(f"/sites/{site['id']}/visual?path={path}")
    canvas = page.frame_locator("iframe[title='Canvas']")
    expect(canvas.locator("[data-ve]").first).to_be_visible(timeout=30_000)
    page.get_by_role("tabpanel").locator("[data-testid^='nav-']").first.locator("button").first.click()
    box = page.get_by_label("Text", exact=True)
    box.fill(box.input_value() + " — autosaved")
    expect(page.get_by_text("Unsaved · autosave")).to_be_visible()
    expect(page.get_by_text("Saved", exact=True)).to_be_visible(timeout=25_000)  # no click: saved by itself
    after = page.request.get(f"{api}/visual-editor/page/?path={path}").json()
    assert after["revision"] != before["revision"]
    assert any((b.get("text") or "").endswith(" — autosaved") for b in after["blocks"])


def test_a_component_on_two_pages_its_master_updated_with_the_override_kept_then_undone(page):
    found = page.request.get("/api/sites/?q=kava.test").json()["results"]
    site = next(s for s in found if s["domain_name"] == "kava.test")
    api = f"/api/sites/{site['id']}"
    info = page.request.get(f"{api}/visual-editor/").json()
    a, b = [p["path"] for p in info["pages"] if p["page_type"] == "article"][:2]
    canvas = page.frame_locator("iframe[title='Canvas']")

    def open_(path):
        page.goto(f"/sites/{site['id']}/visual?path={path}")
        expect(canvas.locator("[data-ve]").first).to_be_visible(timeout=30_000)
        page.get_by_role("switch", name="Autosave").uncheck()
        return page.request.get(f"{api}/visual-editor/page/?path={path}").json()

    def select(block_id):
        page.get_by_role("tab", name="Navigator").click()
        page.get_by_test_id(f"nav-{block_id}").locator("button").first.click()

    def save():
        page.get_by_role("button", name="Save draft").click()
        expect(page.get_by_text("Saved", exact=True)).to_be_visible(timeout=20_000)

    # page A: a paragraph made a component
    doc = open_(a)
    para = next(x for x in doc["blocks"] if x["type"] == "paragraph")
    select(para["id"])
    page.get_by_role("button", name="Make a component…").click()
    page.get_by_label("Name").fill("Lead paragraph")
    page.get_by_role("button", name="Create from this block").click()
    expect(page.get_by_text("A component now")).to_be_visible(timeout=20_000)
    expect(page.get_by_test_id("instance-box")).to_contain_text("Lead paragraph")

    # page B: inserted from Components, its text its own (an override)
    open_(b)
    page.get_by_role("tab", name="Components").click()
    page.get_by_role("button", name="Insert").first.click()
    box = page.get_by_label("Text", exact=True)
    box.fill("Only on page B")
    expect(canvas.get_by_text("Only on page B")).to_be_visible()
    save()
    expect(page.get_by_test_id("instance-box")).to_contain_text("Overrides (as saved): text")

    # page A: its instance changed and the master updated from it, shown first
    open_(a)
    select(para["id"])
    page.get_by_label("Text", exact=True).fill("The master, version two")
    save()
    page.get_by_role("button", name="Update component…").click()
    dialog = page.get_by_role("dialog")
    expect(dialog.get_by_test_id("impact-page")).to_have_count(2)
    on_b = dialog.get_by_test_id("impact-page").filter(has_text=b)
    expect(on_b.get_by_text("kept: text")).to_be_visible()  # B's own text stays; A's is the new master
    expect(dialog.get_by_test_id("impact-page").filter(has_text=a).get_by_text("kept: text")).to_have_count(0)
    dialog.get_by_role("button", name=re.compile(r"Apply to 2 page")).click()
    expect(page.get_by_text("Component updated to version 2 on 2 page(s)")).to_be_visible(timeout=30_000)

    def instance_on(path):
        blocks = page.request.get(f"{api}/visual-editor/page/?path={path}").json()["blocks"]
        return next(x for x in blocks if x.get("component"))

    assert instance_on(a)["text"] == "The master, version two"
    assert instance_on(b)["text"] == "Only on page B" and instance_on(b)["component"]["version"] == 2

    # the global change undone: version 1 back (as 3) on both pages, B's own text still its own
    page.get_by_role("tab", name="Components").click()
    page.get_by_role("button", name="Lead paragraph actions").click()
    page.get_by_role("menuitem", name=re.compile(r"Back to v1")).click()
    page.get_by_role("dialog").get_by_role("button", name=re.compile(r"Apply to 2 page")).click()
    expect(page.get_by_text(re.compile(r"Version 1 back as version 3"))).to_be_visible(timeout=30_000)
    assert instance_on(a)["text"] == para["text"] and instance_on(a)["component"]["version"] == 3
    assert instance_on(b)["text"] == "Only on page B"
    expect(canvas.get_by_text(para["text"][:40])).to_be_visible(timeout=30_000)


def test_a_variant_of_a_component_and_its_locked_properties(page):
    found = page.request.get("/api/sites/?q=kava.test").json()["results"]
    site = next(s for s in found if s["domain_name"] == "kava.test")
    api = f"/api/sites/{site['id']}"
    info = page.request.get(f"{api}/visual-editor/").json()
    b = [p["path"] for p in info["pages"] if p["page_type"] == "article"][1]  # the last test's page B
    page.goto(f"/sites/{site['id']}/visual?path={b}")
    canvas = page.frame_locator("iframe[title='Canvas']")
    expect(canvas.locator("[data-ve]").first).to_be_visible(timeout=30_000)
    page.get_by_role("switch", name="Autosave").uncheck()
    nav = page.get_by_role("tabpanel")
    instance = nav.locator("[data-testid^='nav-']").filter(has_text="◆ Lead paragraph")
    expect(instance).to_have_count(1)

    # its own spacing, saved, then saved as the variant "spaced"
    instance.locator("button").first.click()
    page.get_by_role("textbox", name="Margin top", exact=True).fill("40px")
    page.get_by_role("button", name="Save draft").click()
    expect(page.get_by_text("Saved", exact=True)).to_be_visible(timeout=20_000)
    page.once("dialog", lambda d: d.accept("spaced"))
    page.get_by_role("button", name="Save as a variant…").click()
    expect(page.get_by_text(re.compile(r"^A new variant: this instance is of it now"))).to_be_visible(timeout=20_000)
    nav.locator("[data-testid^='nav-']").filter(has_text="◆ Lead paragraph").locator("button").first.click()
    expect(page.get_by_role("textbox", name="Variant")).to_have_value("spaced")

    # the component keeps its style its own: locked in the Inspector, the text still the instance's
    page.get_by_role("tab", name="Components").click()
    page.get_by_role("button", name="Lead paragraph actions").click()
    page.get_by_role("menuitem", name="Properties…").click()
    page.get_by_role("checkbox", name="Style (every breakpoint)").uncheck()
    page.get_by_role("dialog").get_by_role("button", name="Save").click()
    expect(page.get_by_text("The component's settings are saved")).to_be_visible(timeout=20_000)
    page.get_by_role("tab", name="Navigator").click()
    nav.locator("[data-testid^='nav-']").filter(has_text="◆ Lead paragraph").locator("button").first.click()
    expect(page.get_by_role("textbox", name="Margin top", exact=True)).to_be_disabled()
    expect(page.get_by_label("Text", exact=True)).to_be_enabled()

    # the variant inserted from Components: its own master, spacing and all
    page.get_by_role("tab", name="Components").click()
    page.get_by_role("button", name="Insert").first.click()
    page.get_by_role("menuitem", name="spaced").click()
    expect(nav.locator("[data-testid^='nav-']").filter(has_text="◆ Lead paragraph")).to_have_count(2)
    page.get_by_role("button", name="Save draft").click()
    expect(page.get_by_text("Saved", exact=True)).to_be_visible(timeout=20_000)
    blocks = page.request.get(f"{api}/visual-editor/page/?path={b}").json()["blocks"]
    spaced = [x for x in blocks if (x.get("component") or {}).get("variant") == "spaced"]
    assert len(spaced) == 2 and all(x["style"]["base"]["margin_top"] == "40px" for x in spaced)


def test_the_assistant_proposes_within_the_scope_tried_on_canvas_discarded_then_kept(page):
    found = page.request.get("/api/sites/?q=kava.test").json()["results"]
    site = next(s for s in found if s["domain_name"] == "kava.test")
    api = f"/api/sites/{site['id']}"
    info = page.request.get(f"{api}/visual-editor/").json()
    paths = [p["path"] for p in info["pages"] if p["page_type"] == "article"]
    docs = {p: page.request.get(f"{api}/visual-editor/page/?path={p}").json() for p in paths}
    path = next(p for p in paths if not any(b.get("component") for b in docs[p]["blocks"]))
    para = next(b for b in docs[path]["blocks"] if b["type"] == "paragraph")
    page.goto(f"/sites/{site['id']}/visual?path={path}")
    canvas = page.frame_locator("iframe[title='Canvas']")
    expect(canvas.locator("[data-ve]").first).to_be_visible(timeout=30_000)
    page.get_by_role("switch", name="Autosave").uncheck()
    page.get_by_test_id(f"nav-{para['id']}").locator("button").first.click()
    first = canvas.locator(f"[data-ve='{para['id']}'] > *").first
    for _ in range(50):  # the frame's styles may still be loading: no computed margin yet
        before = first.evaluate("e => getComputedStyle(e).marginTop")
        if before:
            break
        page.wait_for_timeout(100)

    # asked about the selected block only; a change outside it is refused and said
    page.get_by_role("tab", name="Assistant").click()
    expect(page.get_by_text(re.compile(r"^Block: "))).to_be_visible()
    page.get_by_label("Ask").fill("Change something outside")
    page.get_by_role("button", name=re.compile(r"^Ask about block ")).click()
    run = page.get_by_test_id("assistant-run")
    expect(run).to_contain_text("Failed", timeout=30_000)
    expect(run).to_contain_text("outside the part of the page")

    # a proposal: its changes shown, tried on the canvas as one step, discarded
    page.get_by_label("Ask").fill("Give it some style")
    page.get_by_role("button", name=re.compile(r"^Ask about block ")).click()
    expect(run).to_contain_text("Proposed", timeout=30_000)
    expect(run).to_contain_text("base.margin_top")
    run.get_by_role("button", name="Try on canvas").click()
    expect(page.get_by_test_id("tried")).to_be_visible()
    expect(first).to_have_css("margin-top", "32px")
    expect(page.get_by_role("button", name="Save draft")).to_be_disabled()  # kept or discarded first
    page.get_by_test_id("tried").get_by_role("button", name="Discard").click()
    expect(first).to_have_css("margin-top", before)

    # asked again, tried and kept: then saved as any change
    page.get_by_label("Ask").fill("Give it some style")
    page.get_by_role("button", name=re.compile(r"^Ask about block ")).click()
    expect(run).to_contain_text("Proposed", timeout=30_000)
    run.get_by_role("button", name="Try on canvas").click()
    page.get_by_test_id("tried").get_by_role("button", name="Keep").click()
    expect(page.get_by_test_id("tried")).to_have_count(0)
    page.get_by_role("button", name="Save draft").click()
    expect(page.get_by_text("Saved", exact=True)).to_be_visible(timeout=20_000)
    saved = page.request.get(f"{api}/visual-editor/page/?path={path}").json()
    mine = next(b for b in saved["blocks"] if b["id"] == para["id"])
    assert mine["style"]["base"]["margin_top"] == "32px" and saved["revision"] != docs[path]["revision"]
    others = [b for b in saved["blocks"] if b["id"] != para["id"]]
    assert others == [b for b in docs[path]["blocks"] if b["id"] != para["id"]], "nothing outside the block"


def test_the_page_manager_makes_moves_copies_archives_and_restores_a_page(page):
    found = page.request.get("/api/sites/?q=kava.test").json()["results"]
    site = next(s for s in found if s["domain_name"] == "kava.test")
    api = f"/api/sites/{site['id']}"
    page.goto(f"/sites/{site['id']}/visual?path=/")
    canvas = page.frame_locator("iframe[title='Canvas']")
    expect(canvas.locator("[data-ve]").first).to_be_visible(timeout=30_000)
    page.get_by_role("tab", name="Pages").click()

    # a new page in the main menu: opened in the editor, a draft to write
    page.get_by_role("button", name="New", exact=True).click()
    dialog = page.get_by_role("dialog")
    dialog.get_by_label("Title").fill("Our services")
    dialog.get_by_label("In the main menu").check()
    dialog.get_by_role("button", name="Create").click()
    expect(page).to_have_url(re.compile(r"path=%2Four-services%2F|path=/our-services/"), timeout=20_000)
    expect(canvas.get_by_text("Write this page.")).to_be_visible(timeout=30_000)  # on the canvas, to be written
    page.get_by_role("tab", name="Pages").click()  # another page opened: the editor starts on its Navigator
    row = page.get_by_test_id("page-/our-services/")
    expect(row).to_contain_text("menu")

    # another address: the editor follows it
    page.get_by_role("button", name="Our services page actions").click()
    page.get_by_role("menuitem", name="Address…").click()
    page.get_by_role("dialog").get_by_label("Address").fill("services")
    page.get_by_role("dialog").get_by_role("button", name="Change the address").click()
    expect(page.get_by_text("A new address")).to_be_visible(timeout=20_000)
    expect(page).to_have_url(re.compile(r"services"))
    page.get_by_role("tab", name="Pages").click()
    expect(page.get_by_test_id("page-/services/")).to_be_visible()

    # a copy, archived and restored
    page.get_by_role("button", name="Our services page actions").click()
    page.get_by_role("menuitem", name="Duplicate").click()
    expect(page.get_by_text("A copy, as a draft of its own")).to_be_visible(timeout=20_000)
    page.get_by_role("tab", name="Pages").click()
    expect(page.get_by_test_id("page-/services-copy/")).to_be_visible(timeout=20_000)
    page.get_by_role("button", name="Our services (copy) page actions").first.click()
    page.get_by_role("menuitem", name="Archive…").click()
    page.get_by_role("dialog").get_by_role("button", name="Archive").click()
    expect(page.get_by_text(re.compile(r"^Archived"))).to_be_visible(timeout=20_000)
    expect(page).to_have_url(re.compile(r"path=%2F$|path=/$"))  # the page open was archived: the editor goes home
    page.get_by_role("tab", name="Pages").click()
    expect(page.get_by_text("Archived (out of the site")).to_be_visible(timeout=20_000)
    pages = {p["path"]: p for p in page.request.get(f"{api}/visual-editor/pages/").json()["pages"]}
    assert pages["/services-copy/"]["archived"] and pages["/services/"]["in_menu"]
    page.get_by_role("button", name="Our services (copy) page actions").first.click()
    page.get_by_role("menuitem", name="Restore").click()
    expect(page.get_by_text("Back, as it was")).to_be_visible(timeout=20_000)
    pages = {p["path"]: p for p in page.request.get(f"{api}/visual-editor/pages/").json()["pages"]}
    assert not pages["/services-copy/"]["archived"]


def _png() -> bytes:
    """A small real PNG (the library reads an image by its bytes)."""
    import struct
    import zlib

    def chunk(kind: bytes, data: bytes) -> bytes:
        return struct.pack(">I", len(data)) + kind + data + struct.pack(">I", zlib.crc32(kind + data))

    raw = b"".join(b"\x00" + bytes((200, 120, 40)) * 16 for _ in range(16))
    ihdr = struct.pack(">IIBBBBB", 16, 16, 8, 2, 0, 0, 0)
    return b"\x89PNG\r\n\x1a\n" + chunk(b"IHDR", ihdr) + chunk(b"IDAT", zlib.compress(raw)) + chunk(b"IEND", b"")


def test_an_image_of_the_library_is_put_on_the_page_and_kept_by_the_content_editor(page):
    found = page.request.get("/api/sites/?q=kava.test").json()["results"]
    site = next(s for s in found if s["domain_name"] == "kava.test")
    api = f"/api/sites/{site['id']}"
    csrf = {"X-CSRFToken": next(c["value"] for c in page.context.cookies() if c["name"] == "csrftoken")}
    uploaded = page.request.post(f"/api/ai-generator/sites/{site['id']}/media/", headers=csrf, multipart={
        "file": {"name": "comb.png", "mimeType": "image/png", "buffer": _png()}, "license": "own"})  # fmt: skip
    assert uploaded.status == 201, uploaded.text()
    asset = uploaded.json()["id"]
    assert page.request.post(f"/api/ai-generator/media/{asset}/approve/", headers=csrf).ok

    info = page.request.get(f"{api}/visual-editor/").json()
    paths = [p["path"] for p in info["pages"] if p["page_type"] == "article"]
    path = paths[-2] if len(paths) > 1 else paths[0]
    before = page.request.get(f"{api}/visual-editor/page/?path={path}").json()
    para = next(b for b in before["blocks"] if b["type"] == "paragraph")
    page.goto(f"/sites/{site['id']}/visual?path={path}")
    canvas = page.frame_locator("iframe[title='Canvas']")
    expect(canvas.locator("[data-ve]").first).to_be_visible(timeout=30_000)
    page.get_by_role("switch", name="Autosave").uncheck()
    page.get_by_test_id(f"nav-{para['id']}").locator("button").first.click()

    page.get_by_role("tab", name="Assets").click()
    page.get_by_test_id(f"asset-{asset}").get_by_role("button", name="Insert").click()
    shown = canvas.locator("[data-ve-type='image'] img")
    expect(shown).to_have_attribute("src", f"/api/ai-generator/media/{asset}/file/", timeout=20_000)
    expect(page.get_by_label("Alt text")).to_be_visible()
    page.get_by_label("Alt text").fill("An orange square")
    page.get_by_label("Caption (optional)").fill("Our colour")
    expect(canvas.locator("[data-ve-type='image'] figcaption")).to_have_text("Our colour")
    page.get_by_role("button", name="Save draft").click()
    expect(page.get_by_text("Saved", exact=True)).to_be_visible(timeout=20_000)

    saved = page.request.get(f"{api}/visual-editor/page/?path={path}").json()
    blocks = [b["id"] for b in saved["blocks"]]
    image = next(b for b in saved["blocks"] if b["type"] == "image")
    assert image["asset"] == asset and image["alt"] == "An orange square" and image["caption"] == "Our colour"
    assert blocks.index(image["id"]) == blocks.index(para["id"]) + 1, "after the selected block"
    used = {a["id"]: a for a in page.request.get(f"{api}/visual-editor/assets/").json()["assets"]}
    assert used[asset]["used_on"] == [path]
    content = page.request.get(f"{api}/content/page/?path={path}").json()
    assert f'data-asset="{asset}"' in content["document"]["body"], "the Content editor has it as a block of its own"

    # the Content editor shows it, and a save there (of other text) keeps it whole
    page.goto(f"/sites/{site['id']}/content?path={path}")
    editor = page.locator(".ProseMirror")
    expect(editor.locator('figure[data-block="image"] img')).to_have_attribute(
        "src", f"/api/ai-generator/media/{asset}/file/", timeout=30_000)  # fmt: skip
    editor.locator("p").first.click()
    page.keyboard.press("End")
    page.keyboard.type(" Edited in Content.")
    page.get_by_role("button", name="Save draft").click()
    expect(page.get_by_text(re.compile(r"^Saved"))).to_be_visible(timeout=20_000)
    after = page.request.get(f"{api}/visual-editor/page/?path={path}").json()
    kept = next(b for b in after["blocks"] if b["type"] == "image")
    assert {k: kept[k] for k in ("id", "asset", "alt", "caption")} == {k: image[k] for k in ("id", "asset", "alt",
                                                                                            "caption")}  # fmt: skip
    assert "Edited in Content." in str(after["blocks"]) and after["revision"] != saved["revision"]


def test_a_button_a_card_and_a_table_are_added_and_styled_on_the_canvas(page):
    found = page.request.get("/api/sites/?q=kava.test").json()["results"]
    site = next(s for s in found if s["domain_name"] == "kava.test")
    api = f"/api/sites/{site['id']}"
    info = page.request.get(f"{api}/visual-editor/").json()
    docs = {p["path"]: page.request.get(f"{api}/visual-editor/page/?path={p['path']}").json()
            for p in info["pages"] if p["page_type"] == "article"}  # fmt: skip
    path = next(p for p, d in docs.items() if not any(b.get("component") for b in d["blocks"]))
    page.goto(f"/sites/{site['id']}/visual?path={path}")
    canvas = page.frame_locator("iframe[title='Canvas']")
    expect(canvas.locator("[data-ve]").first).to_be_visible(timeout=30_000)
    page.get_by_role("switch", name="Autosave").uncheck()

    def add(label):  # after the block selected last
        page.get_by_role("tab", name="Add").click()
        page.get_by_role("button", name=label, exact=True).click()

    # a button: the site's own button, its label and look changed
    add("Button")
    button = canvas.locator("[data-ve-type='button'] a")
    expect(button).to_have_text("Get in touch")
    page.get_by_label("Label").fill("Book a visit")
    expect(button).to_have_text("Book a visit")
    page.get_by_text("Secondary", exact=True).click()
    expect(button).to_have_attribute("class", re.compile(r"-secondary"))

    # a card with a shadow and a gradient
    add("Card")
    card = canvas.locator("[data-ve-type='card'] > *").first
    expect(card).to_contain_text("A card")
    page.get_by_role("textbox", name="Shadow").click()
    page.get_by_role("option", name="md", exact=True).click()
    expect(card).to_have_css("box-shadow", re.compile(r"rgba\(0, 0, 0, 0\.14\)"))
    page.get_by_role("button", name="Add a gradient").click()
    expect(card).to_have_css("background-image", re.compile(r"^linear-gradient\(135deg"))

    # a table: a cell, a row
    add("Table")
    table = canvas.locator("[data-ve-type='table'] table")
    expect(table.locator("th")).to_have_count(2)
    page.get_by_label("Row 2, column 1").fill("Cut")
    page.get_by_role("button", name="Add a row").click()
    expect(table.locator("td")).to_have_count(4)
    expect(table.locator("td").first).to_have_text("Cut")

    page.get_by_role("button", name="Save draft").click()
    expect(page.get_by_text("Saved", exact=True)).to_be_visible(timeout=20_000)
    saved = page.request.get(f"{api}/visual-editor/page/?path={path}").json()
    kinds = {b["type"]: b for b in saved["blocks"]}
    assert kinds["button"]["text"] == "Book a visit" and kinds["button"]["variant"] == "secondary"
    assert kinds["card"]["style"]["base"]["box_shadow"] == "md"
    assert kinds["card"]["style"]["base"]["background_gradient"].startswith("linear-gradient(135deg")
    assert kinds["table"]["rows"][1][0] == "Cut" and len(kinds["table"]["rows"]) == 3


def test_the_assistant_on_two_pages_estimated_proposed_and_applied(page):
    found = page.request.get("/api/sites/?q=kava.test").json()["results"]
    site = next(s for s in found if s["domain_name"] == "kava.test")
    api = f"/api/sites/{site['id']}"
    info = page.request.get(f"{api}/visual-editor/").json()
    docs = {p["path"]: page.request.get(f"{api}/visual-editor/page/?path={p['path']}").json()
            for p in info["pages"] if p["page_type"] == "article"}  # fmt: skip

    def fresh(d):  # the fake plan rewrites the first heading or paragraph: one not rewritten yet changes
        first = next((b for b in d["blocks"] if b["type"] in ("paragraph", "heading")), None)
        return first is not None and not (first.get("text") or "").startswith("Rewritten by AI") and not any(
            b.get("component") for b in d["blocks"])  # fmt: skip

    paths = [p for p, d in docs.items() if fresh(d)][:2]
    assert len(paths) == 2
    page.goto(f"/sites/{site['id']}/visual?path=/")
    canvas = page.frame_locator("iframe[title='Canvas']")
    expect(canvas.locator("[data-ve]").first).to_be_visible(timeout=30_000)
    # wider than a page, from the assistant: the whole site (a request on every page), the design system
    page.get_by_role("tab", name="Assistant").click()
    page.get_by_role("button", name="The whole site…").click()
    dialog = page.get_by_role("dialog")
    expect(dialog).to_contain_text(f"The assistant on {len(info['pages'])} page(s)")
    expect(dialog.get_by_test_id("batch-estimate")).to_contain_text("About $")
    page.keyboard.press("Escape")
    expect(dialog).to_have_count(0)
    page.get_by_role("button", name="The design system…").click()
    expect(page.get_by_test_id("design-ai")).to_be_visible()

    page.get_by_role("tab", name="Pages").click()
    for p in paths:
        page.get_by_role("checkbox", name=f"Ask about {p}").check()
    page.get_by_role("button", name="Ask the assistant about 2 page(s)…").click()
    dialog = page.get_by_role("dialog")
    expect(dialog.get_by_test_id("batch-estimate")).to_contain_text("About $")
    dialog.get_by_label("Ask").fill("Make the opening clearer")
    dialog.get_by_role("button", name="Ask about 2 page(s)").click()
    for p in paths:
        expect(dialog.get_by_test_id(f"batch-{p}")).to_contain_text("Proposed", timeout=30_000)
    dialog.get_by_role("button", name="Apply 2 page(s)").click()
    for p in paths:
        expect(dialog.get_by_test_id(f"batch-{p}")).to_contain_text("applied", timeout=20_000)
    for p in paths:
        saved = page.request.get(f"{api}/visual-editor/page/?path={p}").json()
        assert saved["revision"] != docs[p]["revision"], p
        assert any((b.get("text") or "").startswith("Rewritten by AI") for b in saved["blocks"]), p


def test_a_hover_state_a_folded_faq_and_tabs_are_set_on_the_canvas(page):
    found = page.request.get("/api/sites/?q=kava.test").json()["results"]
    site = next(s for s in found if s["domain_name"] == "kava.test")
    api = f"/api/sites/{site['id']}"
    info = page.request.get(f"{api}/visual-editor/").json()
    docs = {p["path"]: page.request.get(f"{api}/visual-editor/page/?path={p['path']}").json()
            for p in info["pages"] if p["page_type"] == "article"}  # fmt: skip
    path = next(p for p, d in docs.items() if not any(b.get("component") for b in d["blocks"]))
    page.goto(f"/sites/{site['id']}/visual?path={path}")
    canvas = page.frame_locator("iframe[title='Canvas']")
    expect(canvas.locator("[data-ve]").first).to_be_visible(timeout=30_000)
    page.get_by_role("switch", name="Autosave").uncheck()

    def add(label):
        page.get_by_role("tab", name="Add").click()
        page.get_by_role("button", name=label, exact=True).click()

    # tabs: a third one, its label on the canvas
    add("Tabs")
    tabs = canvas.locator("[data-ve-type='tabs'] label")
    expect(tabs).to_have_count(2)
    page.get_by_role("button", name="Add a tab").click()
    page.get_by_label("Tab 3 label").fill("Prices")
    expect(tabs).to_have_count(3)
    expect(tabs.nth(2)).to_have_text("Prices")

    # an FAQ folded one at a time: shown open on the canvas
    add("FAQ")
    page.get_by_role("textbox", name="Answers").click()
    page.get_by_role("option", name="Folded: one open at a time").click()
    expect(canvas.locator("[data-ve-type='faq'] details[open] summary")).to_have_count(1)

    # its hover state: set, and seen on the canvas while chosen
    page.get_by_text("Hover & focus", exact=True).click()
    page.get_by_role("textbox", name="Opacity").fill("0.6")
    expect(canvas.locator("[data-ve-type='faq'] > *").first).to_have_css("opacity", "0.6")
    page.get_by_text("Normal", exact=True).click()
    expect(canvas.locator("[data-ve-type='faq'] > *").first).to_have_css("opacity", "1")

    page.get_by_role("button", name="Save draft").click()
    expect(page.get_by_text("Saved", exact=True)).to_be_visible(timeout=20_000)
    saved = page.request.get(f"{api}/visual-editor/page/?path={path}").json()
    kinds = {b["type"]: b for b in saved["blocks"]}
    assert [t["label"] for t in kinds["tabs"]["tabs"]] == ["First", "Second", "Prices"]
    faq = [b for b in saved["blocks"] if b["type"] == "faq" and b.get("collapse") == "one"][0]
    assert faq["style"] == {"hover": {"opacity": "0.6"}}


def test_ready_sections_the_navigators_search_and_names_and_editing_on_the_canvas(page):
    found = page.request.get("/api/sites/?q=kava.test").json()["results"]
    site = next(s for s in found if s["domain_name"] == "kava.test")
    api = f"/api/sites/{site['id']}"
    info = page.request.get(f"{api}/visual-editor/").json()
    docs = {p["path"]: page.request.get(f"{api}/visual-editor/page/?path={p['path']}").json()
            for p in info["pages"] if p["page_type"] == "article"}  # fmt: skip
    path = next(p for p, d in docs.items() if not any(b.get("component") for b in d["blocks"]))
    before = sum(1 for b in docs[path]["blocks"] if b.get("text") == "Edited in place")
    page.goto(f"/sites/{site['id']}/visual?path={path}")
    canvas = page.frame_locator("iframe[title='Canvas']")
    expect(canvas.locator("[data-ve]").first).to_be_visible(timeout=30_000)
    page.get_by_role("switch", name="Autosave").uncheck()

    # a ready section: a section of three cards, named, its blocks in the Navigator
    page.get_by_role("tab", name="Add").click()
    page.get_by_role("button", name="Features (3 columns)").click()
    features = canvas.locator("[data-ve-type='section']").filter(has_text="Feature 1")
    expect(features.locator("[data-ve-type='card']")).to_have_count(3)
    expect(page.get_by_test_id("breadcrumb")).to_contain_text("Features")

    # the Navigator: found by a word, its section folded, renamed
    page.get_by_role("tab", name="Navigator").click()
    page.get_by_label("Find a block", exact=True).fill("Feature 2")
    expect(page.locator("[data-testid^='nav-']")).to_have_count(2)  # the section and its matching card
    page.get_by_label("Find a block", exact=True).fill("")
    page.get_by_text("Features", exact=True).first.click()
    page.on("dialog", lambda d: d.accept("Our strengths"))
    page.locator("[data-testid^='nav-']").filter(has_text="Features").first.get_by_label("Block actions").click()
    page.get_by_role("menuitem", name="Rename…").click()
    expect(page.get_by_text("Our strengths", exact=True).first).to_be_visible()

    # a heading's words changed in place: a double click on the canvas
    heading = canvas.locator("[data-ve-type='heading']").first
    heading.scroll_into_view_if_needed()
    box = heading.bounding_box()
    page.mouse.dblclick(box["x"] + 10, box["y"] + box["height"] / 2)
    field = page.get_by_label("Text in place")
    field.fill("Edited in place")
    field.press("Enter")
    expect(canvas.locator("[data-ve-type='heading']").first).to_have_text("Edited in place")

    # a right click: the block's menu
    page.mouse.click(box["x"] + 10, box["y"] + box["height"] / 2, button="right")
    expect(page.get_by_test_id("canvas-menu")).to_be_visible()
    page.get_by_role("menuitem", name="Duplicate").click()
    expect(canvas.get_by_text("Edited in place")).to_have_count(before + 2)

    page.get_by_role("button", name="Save draft").click()
    expect(page.get_by_text("Saved", exact=True)).to_be_visible(timeout=20_000)
    saved = page.request.get(f"{api}/visual-editor/page/?path={path}").json()
    section = next(b for b in saved["blocks"] if b.get("name") == "Our strengths")
    assert [c["type"] for c in section["children"]] == ["card", "card", "card"]
    assert sum(1 for b in saved["blocks"] if b.get("text") == "Edited in place") == before + 2


def test_a_link_an_icon_and_a_navigation_are_added_on_the_canvas(page):
    found = page.request.get("/api/sites/?q=kava.test").json()["results"]
    site = next(s for s in found if s["domain_name"] == "kava.test")
    api = f"/api/sites/{site['id']}"
    info = page.request.get(f"{api}/visual-editor/").json()
    docs = {p["path"]: page.request.get(f"{api}/visual-editor/page/?path={p['path']}").json()
            for p in info["pages"] if p["page_type"] == "article"}  # fmt: skip
    path = next(p for p, d in docs.items() if not any(b.get("component") for b in d["blocks"]))
    page.goto(f"/sites/{site['id']}/visual?path={path}")
    canvas = page.frame_locator("iframe[title='Canvas']")
    expect(canvas.locator("[data-ve]").first).to_be_visible(timeout=30_000)
    page.get_by_role("switch", name="Autosave").uncheck()

    def add(label):
        page.get_by_role("tab", name="Add").click()
        page.get_by_role("button", name=label, exact=True).click()

    add("Link")
    page.get_by_label("Link", exact=True).fill("https://example.org/study")
    page.get_by_role("textbox", name="Rel").click()
    page.get_by_role("option", name="nofollow", exact=True).click()
    expect(canvas.locator("[data-ve-type='link'] a")).to_have_attribute("rel", "nofollow")

    add("Icon")
    page.get_by_role("textbox", name="Icon").click()
    page.get_by_role("option", name="truck", exact=True).click()
    expect(canvas.locator("[data-ve-type='icon'] svg")).to_have_count(1)
    page.get_by_role("textbox", name="Position").click()
    page.get_by_role("option", name="sticky", exact=True).click()
    expect(canvas.locator("[data-ve-type='icon'] > *").first).to_have_css("position", "sticky")

    add("Navigation (links)")
    page.get_by_role("button", name="Add a link").click()
    page.get_by_label("Link 2 label").fill("Start")
    expect(canvas.locator("[data-ve-type='navigation'] nav a")).to_have_count(2)

    page.get_by_role("button", name="Save draft").click()
    expect(page.get_by_text("Saved", exact=True)).to_be_visible(timeout=20_000)
    saved = page.request.get(f"{api}/visual-editor/page/?path={path}").json()
    kinds = {b["type"]: b for b in saved["blocks"]}
    assert kinds["link"]["rel"] == "nofollow" and kinds["link"]["href"] == "https://example.org/study"
    assert kinds["icon"]["icon"] == "truck" and kinds["icon"]["style"]["base"]["position"] == "sticky"
    assert [x["text"] for x in kinds["navigation"]["links"]] == ["Home", "Start"]


def test_the_assistant_offers_three_versions_and_one_is_kept(page):
    found = page.request.get("/api/sites/?q=kava.test").json()["results"]
    site = next(s for s in found if s["domain_name"] == "kava.test")
    api = f"/api/sites/{site['id']}"
    info = page.request.get(f"{api}/visual-editor/").json()
    paths = [p["path"] for p in info["pages"] if p["page_type"] == "article"]
    docs = {p: page.request.get(f"{api}/visual-editor/page/?path={p}").json() for p in paths}
    path, para = next((p, b) for p in paths if not any(x.get("component") for x in docs[p]["blocks"])
                      for b in docs[p]["blocks"] if b["type"] == "paragraph" and not b.get("style"))  # fmt: skip
    page.goto(f"/sites/{site['id']}/visual?path={path}")
    canvas = page.frame_locator("iframe[title='Canvas']")
    expect(canvas.locator("[data-ve]").first).to_be_visible(timeout=30_000)
    page.get_by_role("switch", name="Autosave").uncheck()
    page.get_by_test_id(f"nav-{para['id']}").locator("button").first.click()
    page.get_by_role("tab", name="Assistant").click()
    page.get_by_label("Ask").fill("Give it some style")
    page.get_by_role("button", name="Three versions side by side").click()
    versions = page.get_by_test_id("versions")
    for n in (1, 2, 3):
        expect(versions.get_by_test_id(f"version-{n}")).to_contain_text("Proposed", timeout=30_000)
    versions.get_by_test_id("version-2").get_by_role("button", name="Try on canvas").click()
    page.get_by_test_id("tried").get_by_role("button", name="Keep").click()
    expect(page.get_by_test_id("tried")).to_have_count(0)
    runs = page.request.get(f"{api}/visual-editor/assistant/?path={path}").json()["runs"][:3]
    assert sorted(r["status"] for r in runs) == ["applied", "discarded", "discarded"]
    assert next(r for r in runs if r["status"] == "applied")["scope"]["variant"] == 2


def test_a_page_saved_as_a_template_remakes_another_and_starts_a_new_one(page):
    found = page.request.get("/api/sites/?q=kava.test").json()["results"]
    site = next(s for s in found if s["domain_name"] == "kava.test")
    api = f"/api/sites/{site['id']}"
    info = page.request.get(f"{api}/visual-editor/").json()
    source, target = [p["path"] for p in info["pages"] if p["page_type"] == "article"][:2]
    blocks = page.request.get(f"{api}/visual-editor/page/?path={source}").json()["blocks"]
    page.goto(f"/sites/{site['id']}/visual?path={source}")
    canvas = page.frame_locator("iframe[title='Canvas']")
    expect(canvas.locator("[data-ve]").first).to_be_visible(timeout=30_000)
    page.get_by_role("tab", name="Pages").click()
    page.get_by_role("button", name="Save this page as one…").click()
    dialog = page.get_by_role("dialog")
    dialog.get_by_label("Name").fill("Article layout")
    dialog.get_by_role("button", name="Save").click()
    expect(page.get_by_text("«Article layout» is a template of the site now")).to_be_visible(timeout=20_000)

    # another page: what it would change first, then its next revision
    page.goto(f"/sites/{site['id']}/visual?path={target}")
    expect(canvas.locator("[data-ve]").first).to_be_visible(timeout=30_000)
    page.get_by_role("tab", name="Pages").click()
    template = page.locator("[data-testid^='template-']").filter(has_text="Article layout")
    template.get_by_role("button", name="Apply…").click()
    dialog = page.get_by_role("dialog")
    expect(dialog.get_by_text(re.compile(r"give way to the template's \d+"))).to_be_visible(timeout=20_000)
    dialog.get_by_role("button", name="Apply to this page").click()
    expect(page.get_by_text(re.compile(r"^The page is made of the template now"))).to_be_visible(timeout=20_000)
    after = page.request.get(f"{api}/visual-editor/page/?path={target}").json()["blocks"]
    assert [b["type"] for b in after] == [b["type"] for b in blocks]
    assert not {b["id"] for b in after} & {b["id"] for b in blocks}, "a template's blocks get new ids"

    # a new page made of it
    page.get_by_role("tab", name="Pages").click()
    page.get_by_role("button", name="New", exact=True).click()
    dialog = page.get_by_role("dialog")
    dialog.get_by_label("Title").fill("From a template")
    dialog.get_by_role("textbox", name="Start from").click()
    page.get_by_role("option", name=re.compile(r"^Article layout")).click()
    dialog.get_by_role("button", name="Create").click()
    expect(page).to_have_url(re.compile(r"from-a-template"), timeout=20_000)
    made = page.request.get(f"{api}/visual-editor/page/?path=/from-a-template/").json()["blocks"]
    assert [b["type"] for b in made] == [b["type"] for b in blocks]


def test_a_restored_pages_image_is_put_from_the_sites_library_and_served_as_its_own_copy(page):
    sites = page.request.get("/api/sites/?q=old.test").json()["results"]
    site = next(s for s in sites if s["domain_name"] == "old.test")
    csrf = {"X-CSRFToken": next(c["value"] for c in page.context.cookies() if c["name"] == "csrftoken")}
    uploaded = page.request.post(f"/api/ai-generator/sites/{site['id']}/media/", headers=csrf, multipart={
        "file": {"name": "badge.png", "mimeType": "image/png", "buffer": _png()}, "license": "own"})  # fmt: skip
    assert uploaded.status == 201, uploaded.text()
    asset = uploaded.json()["id"]

    page.goto(f"/sites/{site['id']}/content?path=/about/")
    editor = page.locator(".ProseMirror")
    expect(editor).to_be_visible(timeout=30_000)
    editor.locator("p").first.click()
    page.get_by_role("button", name="Insert an image").click()
    dialog = page.get_by_role("dialog")
    dialog.get_by_label("Alternative text").fill("Our badge")
    dialog.get_by_test_id(f"site-image-{asset}").get_by_role("button", name="Insert").click()
    expect(editor.locator("img[alt='Our badge']")).to_have_attribute("src", f"/api/ai-generator/media/{asset}/file/")
    page.get_by_role("button", name="Save draft").click()
    expect(page.get_by_text(re.compile(r"^Saved"))).to_be_visible(timeout=20_000)
    saved = page.request.get(f"/api/sites/{site['id']}/content/page/?path=/about/").json()
    assert any("rights not confirmed" in n for n in saved["notes"]), "published only once its rights are shown"

    # the preview: the site's own copy, relative to the page, served
    page.get_by_role("button", name="Preview").click()
    frame = page.frame_locator("iframe[title='Preview']")
    img = frame.locator("img[alt='Our badge']")
    expect(img).to_have_attribute("src", re.compile(r"^\.\./media/[0-9a-f]{16}\.png$"), timeout=20_000)
    expect(img).to_have_js_property("naturalWidth", 16)

    # replaced: another image of the library takes the selected one's place, its alt text offered again
    second = {"file": {"name": "badge2.png", "mimeType": "image/png", "buffer": _png()}, "license": "own"}
    library = f"/api/ai-generator/sites/{site['id']}/media/"
    other = page.request.post(library, headers=csrf, multipart=second).json()["id"]
    page.keyboard.press("Escape")
    editor.locator("img[alt='Our badge']").click()
    page.get_by_role("button", name="Replace the image").click()
    dialog = page.get_by_role("dialog")
    expect(dialog.get_by_label("Alternative text")).to_have_value("Our badge")
    dialog.get_by_test_id(f"site-image-{other}").get_by_role("button", name="Use here").click()
    expect(editor.locator("img[alt='Our badge']")).to_have_attribute("src", f"/api/ai-generator/media/{other}/file/")


def test_a_page_of_the_main_language_is_translated_from_the_page_manager(page):
    found = page.request.get("/api/sites/?q=kava.test").json()["results"]
    site = next(s for s in found if s["domain_name"] == "kava.test")
    api = f"/api/sites/{site['id']}"
    csrf = {"X-CSRFToken": next(c["value"] for c in page.context.cookies() if c["name"] == "csrftoken")}
    run = page.request.get(f"/api/ai-generator/sites/{site['id']}/spec/").json()["runs"][0]
    added = page.request.post(f"/api/ai-generator/runs/{run['id']}/add-locale/", headers=csrf, data={"locale": "pl-PL"})
    assert added.ok, added.text()

    page.goto(f"/sites/{site['id']}/visual?path=/")
    canvas = page.frame_locator("iframe[title='Canvas']")
    expect(canvas.locator("[data-ve]").first).to_be_visible(timeout=30_000)
    page.get_by_role("tab", name="Pages").click()
    page.get_by_role("button", name="New", exact=True).click()
    dialog = page.get_by_role("dialog")
    dialog.get_by_label("Title").fill("Price list")
    expect(dialog.get_by_role("checkbox", name="pl-PL")).to_be_disabled()  # a page to write: translated later
    dialog.get_by_role("button", name="Create").click()
    expect(page).to_have_url(re.compile(r"price-list"), timeout=20_000)
    page.get_by_role("tab", name="Pages").click()
    page.get_by_role("button", name="Price list page actions").click()
    page.get_by_role("menuitem", name=re.compile(r"^Translate into .*pl-PL")).click()  # every language it lacks
    dialog = page.get_by_role("dialog")
    expect(dialog.get_by_text(re.compile(r"About \$\d"))).to_be_visible(timeout=20_000)
    dialog.get_by_role("button", name="Translate").click()
    expect(page.get_by_text(re.compile(r"^Being translated"))).to_be_visible(timeout=30_000)
    pages = page.request.get(f"{api}/visual-editor/pages/").json()["pages"]
    mine = next(p for p in pages if p["path"] == "/price-list/")
    assert mine["untranslated"] == [] and {p["locale"] for p in pages if p["logical_id"] == mine["logical_id"]} == {
        "uk-UA", "en-US", "pl-PL"}  # fmt: skip
