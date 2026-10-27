"""Visual Editor in the browser, on kava.test (written and deployed by test_ai_generator.py, which runs first): the
whole slice — pick a heading on the canvas, change its text and spacing, see it per breakpoint, undo and redo, add a
block, move it, delete another, save, reload the editor, see the preview, restore the earlier revision."""

import re

from playwright.sync_api import expect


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

    # select on the canvas (where the heading is), change its text and its spacing
    box = heading.bounding_box()
    page.mouse.click(box["x"] + 10, box["y"] + box["height"] / 2)
    expect(page.get_by_text("Style · Desktop")).to_be_visible()
    page.get_by_label("Text").fill("Edited on the canvas")
    expect(canvas.get_by_text("Edited on the canvas")).to_be_visible()
    expect(page.get_by_text("Unsaved", exact=True)).to_be_visible()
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

    def menu_item(name):  # the menu just opened: a menu closing still fades out for a moment
        item = page.get_by_role("menuitem", name=name)
        expect(item).to_have_count(1)
        return item

    for _ in range(at):  # up to the top, one step at a time
        cta.get_by_role("button", name="Block actions").click()
        menu_item("Move up").click()
    expect(items.first).to_contain_text("Learn more")
    nav.get_by_text("Page", exact=True).click()  # nothing selected: the page's own fields
    nav.locator("[data-testid^='nav-']").last.get_by_role("button", name="Block actions").click()
    menu_item("Delete").click()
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
    page.get_by_role("button", name="Restore").first.click()
    expect(page.get_by_text("Restored as a new revision")).to_be_visible(timeout=20_000)
    expect(canvas.get_by_text("Edited on the canvas")).to_have_count(0)
