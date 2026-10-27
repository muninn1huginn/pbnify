"""AI Editor in the browser: ask in words, wait for the proposal, preview it, apply it as a draft of the page."""

import re

from playwright.sync_api import expect


def test_a_page_is_changed_by_asking_reviewed_and_applied(page):
    sites = page.request.get("/api/sites/?q=old.test").json()["results"]
    site = next(s for s in sites if s["domain_name"] == "old.test")
    page.goto(f"/sites/{site['id']}/content?path=/&ai=1")
    drawer = page.get_by_role("dialog")
    expect(drawer.get_by_text("Changes this page only")).to_be_visible()
    drawer.get_by_placeholder("What should change on this page?").fill("Rewrite the lead paragraph")
    drawer.get_by_role("button", name="Propose", exact=True).click()
    expect(drawer.get_by_text("Proposed", exact=True)).to_be_visible(timeout=20_000)
    expect(drawer.get_by_text("Rewritten by AI.").first).to_be_visible()

    drawer.get_by_role("button", name="Preview").click()
    frame = page.frame_locator("iframe[title='Proposal preview']")
    expect(frame.get_by_text("Rewritten by AI.").first).to_be_visible(timeout=20_000)
    page.get_by_text("Mobile", exact=True).click()
    expect(page.locator("iframe[title='Proposal preview']")).to_have_attribute("style", re.compile(r"width: 390px"))
    page.keyboard.press("Escape")

    page.get_by_role("button", name="Apply changes").click()
    expect(page.get_by_text(re.compile(r"AI edit #\d+ saved as a draft"))).to_be_visible(timeout=20_000)
    expect(page.get_by_text("Applied by")).to_be_visible()


def test_a_restored_site_gets_its_own_css(page):
    sites = page.request.get("/api/sites/?q=old.test").json()["results"]
    site = next(s for s in sites if s["domain_name"] == "old.test")
    page.goto(f"/sites/{site['id']}/content")
    page.get_by_role("button", name="Site CSS").click()
    drawer = page.get_by_role("dialog")
    css = drawer.get_by_role("textbox", name="CSS")
    css.fill("body { background: url(https://elsewhere.example/a.png) }")
    drawer.get_by_role("button", name="Save draft").click()
    expect(drawer.get_by_text("Not saved")).to_be_visible()
    expect(drawer.get_by_text("url() is not allowed", exact=False)).to_be_visible()
    css.fill("body { font-family: Georgia, serif; line-height: 1.6 }")
    drawer.get_by_role("button", name="Save draft").click()
    expect(drawer.get_by_text("draft", exact=True)).to_be_visible()
    saved = page.request.get(f"/api/sites/{site['id']}/content/css/").json()
    assert saved["css"] == "body{font-family:Georgia, serif;line-height:1.6}\n" and saved["status"] == "draft"

    # the AI Editor's design edit: a proposal of the CSS, put in the draft
    drawer.get_by_label("Ask AI").fill("Make the text easier to read")
    drawer.get_by_role("button", name="Propose").click()
    expect(drawer.get_by_test_id("css-diff")).to_contain_text("+body{line-height:1.6", timeout=30_000)
    drawer.get_by_role("button", name="Put it in the draft").click()
    expect(css).to_have_value(re.compile(r"max-width:46rem"))


def test_a_restored_sites_pages_are_asked_about_at_once(page):
    sites = page.request.get("/api/sites/?q=old.test").json()["results"]
    site = next(s for s in sites if s["domain_name"] == "old.test")
    page.goto(f"/sites/{site['id']}/content?path=/")
    paths = ["/", "/about/"]
    for p in paths:
        page.get_by_role("checkbox", name=f"Ask about {p}", exact=True).check()
    page.get_by_role("button", name="Ask AI about 2 page(s)…").click()
    dialog = page.get_by_role("dialog")
    expect(dialog.get_by_test_id("batch-estimate")).to_contain_text("About $")
    dialog.get_by_label("Ask").fill("Change the title")
    dialog.get_by_role("button", name="Ask about 2 page(s)").click()
    for p in paths:
        expect(dialog.get_by_test_id(f"batch-{p}")).to_contain_text("Proposed", timeout=30_000)
    dialog.get_by_role("button", name="Apply 2 page(s)").click()
    for p in paths:
        expect(dialog.get_by_test_id(f"batch-{p}")).to_contain_text("applied", timeout=20_000)
    for p in paths:
        shown = page.request.get(f"/api/sites/{site['id']}/content/page/?path={p}").json()
        assert shown["document"]["title"] == "Edited title" and shown["status"] == "draft", (p, shown["status"])
