"""AI Generator in a real browser: create a site, the wizard, the draft, editing with a diff, approvals, the
sandboxed preview, release approval and deploy; the prompt admin; an operator without the approve permission.

Needs a stand with AIGEN_PROVIDER=fake (no Claude calls) and the users below (see the release report for the
seed): an admin, an editor with aigen.approve_content and a plain operator.
"""

import os
import re
import time

import pytest
from playwright.sync_api import Page, expect

STAMP = str(int(time.time()))[-6:]
ADMIN = (os.environ.get("AIGEN_E2E_ADMIN", "aiadmin"), os.environ.get("AIGEN_E2E_ADMIN_PASSWORD", "ai-admin-pass-1"))
OPERATOR = (os.environ.get("AIGEN_E2E_OPERATOR", "aiop"), os.environ.get("AIGEN_E2E_OPERATOR_PASSWORD", "ai-op-pass-1"))


def sign_in(browser, user) -> Page:
    ctx = browser.new_context(viewport={"width": 1440, "height": 900}, base_url=os.environ["PBNIFY_E2E_URL"])
    pg = ctx.new_page()
    pg.goto("/login")
    pg.get_by_label("Username").fill(user[0])
    pg.get_by_label("Password").fill(user[1])
    pg.get_by_role("button", name="Sign in").click()
    pg.wait_for_url(lambda url: "/login" not in url)
    errors = []
    pg.on("pageerror", lambda e: errors.append(str(e)))
    pg.errors = errors
    return pg


@pytest.fixture
def admin(browser):
    pg = sign_in(browser, ADMIN)
    yield pg
    assert not pg.errors, f"JavaScript errors: {pg.errors}"
    pg.context.close()


def field(page: Page, label: str):
    return page.get_by_role("textbox", name=re.compile(f"^{re.escape(label)}"))


def test_create_an_ai_site_write_review_approve_preview_and_deploy(admin: Page):
    """Run once per fresh stand (reset.sh): the second deploy of kava.test is a redeploy and takes the same path."""
    page = admin
    page.on("dialog", lambda d: d.accept())
    page.goto("/sites")
    page.get_by_role("button", name="New site").click()
    dialog = page.get_by_role("dialog")
    dialog.get_by_placeholder("example.com").fill(f"ai{STAMP}.test")
    dialog.get_by_role("textbox", name="Registrar").click()
    page.get_by_role("option", name="fr").click()
    expect(dialog.get_by_text("AI Generator", exact=True)).to_be_visible()
    expect(dialog.get_by_role("radio", name="AI Generator")).to_be_checked()  # the default way to make a site
    dialog.get_by_role("button", name="Create").click()
    page.wait_for_url(re.compile(r"/sites/\d+\?tab=ai"))
    expect(page.get_by_role("tab", name="AI Generator")).to_have_attribute("aria-selected", "true")
    expect(page.get_by_role("button", name="Basics")).to_be_visible()

    # the whole cycle on the seeded site, whose domain is in the (fake) registrar account and can launch
    site = next(
        s for s in page.request.get("/api/sites/?q=kava.test").json()["results"] if s["domain_name"] == "kava.test"
    )
    page.goto(f"/sites/{site['id']}?tab=ai")
    again = page.get_by_role("button", name="Settings and a new run")
    expect(again.or_(page.get_by_role("button", name="Basics"))).to_be_visible()
    if again.is_visible():  # a run from an earlier pass: start a new one with the same wizard
        again.click()

    # 1 Basics
    field(page, "Site or brand name").fill("Kava Lab")
    field(page, "Topic").fill("кава вдома")
    page.get_by_label("Audience").fill("дорослі, що варять каву вдома")
    page.get_by_label("Forbidden claims").fill("лікує тиск")
    page.get_by_role("button", name="Next").click()
    # 2 Market: countries and locales
    tags_c = page.get_by_role("textbox", name=re.compile("^Countries"))
    tags_c.fill("UA")
    tags_c.press("Enter")
    tags = page.get_by_role("textbox", name=re.compile("^More locales"))
    tags.fill("en-US")
    tags.press("Enter")
    expect(page.get_by_text("/en-us/…")).to_be_visible()
    page.get_by_role("button", name="Next").click()
    # Keywords (after the market: Google's results are read for its country), pasted as keyword;volume
    page.get_by_label("Paste a list").fill("кава вдома;1300\nяк зварити каву;480")
    page.get_by_role("button", name="Add the pasted keywords").click()
    expect(page.get_by_text("2 keywords")).to_be_visible()
    page.get_by_role("button", name="Next").click()
    # 3 Structure: 6 logical pages × 2 locales
    pages = page.get_by_role("textbox", name=re.compile("^Logical pages"))
    pages.fill("6")
    pages.blur()
    expect(page.get_by_text("12 localized URLs (2 locales)")).to_be_visible()
    page.get_by_role("button", name="Next").click()
    # 4 Design: one field of instructions
    page.get_by_label("Design instructions").fill("Спокійний світлий дизайн, кавово-коричневий основний колір")
    page.get_by_role("button", name="Next").click()
    expect(page.get_by_text("Media library")).to_be_visible()
    page.get_by_role("button", name="Next").click()
    expect(page.get_by_role("textbox", name=re.compile("^Model"))).to_be_visible()
    page.get_by_role("button", name="Next").click()
    # 7 Review & Run: an estimate first, then a draft (never "Publish")
    expect(page.get_by_role("button", name="Generate draft")).to_be_disabled()
    page.get_by_role("button", name="Save and estimate").click()
    expect(page.get_by_text("6 logical pages")).to_be_visible()
    expect(page.get_by_text(re.compile(r"12 URLs · uk-UA, en-US"))).to_be_visible()
    page.get_by_role("button", name="Generate draft").click()

    # workbench
    expect(page.get_by_text(re.compile(r"^Run #\d+$"))).to_be_visible()
    expect(page.get_by_text("draft ready", exact=True).first).to_be_visible(timeout=30_000)
    expect(page.get_by_text("12 / 12")).to_be_visible()

    # open the about page in Ukrainian, edit it, see the diff
    page.get_by_role("button", name="Open about uk-UA").click()
    drawer = page.get_by_role("dialog")
    expect(drawer.get_by_text(re.compile("^QA score"))).to_be_visible()
    drawer.get_by_role("tab", name="Edit").click()
    drawer.get_by_role("textbox", name="Summary").fill(f"Відредаговано редактором {STAMP}")
    drawer.get_by_role("button", name="Save as a new revision").click()
    expect(drawer.get_by_text(re.compile("revision 2 ·"))).to_be_visible()
    drawer.get_by_role("tab", name=re.compile("Revisions")).click()
    expect(drawer.locator(".cm-mergeView, .cm-merge-a, .cm-changedLine").first).to_be_visible()
    drawer.get_by_role("button", name=re.compile("Approve revision 2")).click()
    expect(drawer.get_by_text("approved at this revision")).to_be_visible()
    page.keyboard.press("Escape")

    # approve the rest, build the preview, look at it
    page.get_by_role("button", name=re.compile(r"Approve \d+ pages without blockers")).click()
    expect(page.get_by_role("button", name=re.compile(r"Approve \d+ pages without blockers"))).to_have_count(0)
    page.get_by_role("button", name="Build preview").click()
    expect(page.get_by_text("built", exact=True)).to_be_visible()
    with page.context.expect_page() as popup:
        page.get_by_role("link", name="Open preview").click()
    preview = popup.value
    preview.wait_for_load_state()
    expect(preview.locator("html")).to_have_attribute("lang", "uk-UA")
    expect(preview.locator('link[hreflang="en-US"]')).to_have_count(1)
    expect(preview.get_by_role("heading", level=1)).to_be_visible()
    preview.close()

    # approve exactly this release, deploy through the platform's own pipeline
    expect(page.get_by_role("button", name=re.compile("Approve release"))).to_be_disabled()
    page.get_by_label("I opened the preview and checked this exact release").check()
    page.get_by_role("button", name=re.compile("Approve release")).click()
    expect(page.get_by_text("approved", exact=True).first).to_be_visible()
    page.get_by_role("button", name="Deploy").click()
    expect(page.get_by_text("deployed", exact=True).first).to_be_visible(timeout=30_000)


def test_prompt_versions_test_publish_and_roll_back(admin: Page):
    page = admin
    page.on("dialog", lambda d: d.accept())
    page.goto("/ai-prompts")
    page.get_by_role("tab", name=re.compile("page-content")).click()
    rows = page.locator("tbody tr")
    first = rows.filter(has_text="v1")
    first.get_by_role("button", name="Test").click()
    expect(page.get_by_text("Test result")).to_be_visible()
    first.get_by_role("button", name="New version from this").click()
    page.get_by_label("Changelog").fill(f"e2e {STAMP}")
    page.get_by_role("button", name="Save as a draft").click()
    newest = rows.filter(has_text=f"e2e {STAMP}")
    expect(newest.get_by_text("draft")).to_be_visible()
    newest.get_by_role("button", name="Publish").click()
    expect(newest.get_by_text("published")).to_be_visible()
    # roll back: a new version with v1's text, published
    first.get_by_role("button", name="New version from this").click()
    page.get_by_label("Changelog").fill(f"rollback {STAMP}")
    page.get_by_role("button", name="Save as a draft").click()
    back = rows.filter(has_text=f"rollback {STAMP}")
    back.get_by_role("button", name="Publish").click()
    expect(back.get_by_text("published")).to_be_visible()
    expect(newest.get_by_text("retired")).to_be_visible()


def test_an_operator_without_the_permission_cannot_approve(browser, admin: Page):
    """The operator shares the admin's project (an AI site exists from the first test or is made here)."""
    op = sign_in(browser, OPERATOR)
    try:
        op.goto("/sites")
        expect(op.get_by_text("No sites", exact=False).or_(op.locator("table"))).to_be_visible()
        op.goto("/ai-prompts")
        expect(op).not_to_have_url(re.compile("/ai-prompts"))  # admin-only page
        r = op.request.get("/api/ai-generator/prompts/")
        assert r.status == 403
        meta = op.request.get("/api/ai-generator/meta/").json()
        assert meta["can_approve"] is False
    finally:
        op.context.close()


def test_many_sites_from_a_csv_estimate_start_and_cancel_as_a_group(admin: Page):
    page = admin
    page.on("dialog", lambda d: d.accept())
    page.goto("/ai-generator")
    page.get_by_role("tab", name="Many sites").click()
    header = "domain,brand_name,topic,primary_locale,extra_locales,page_target,budget_cap_usd\n"
    box = page.locator("textarea").first
    box.fill(header + "chai.test,Chai,чай,uk-UA,en-US,5,10\nsik.test,Sik,соки,uk-UA,,4,10\n")
    page.get_by_role("button", name="Check").click()
    expect(page.get_by_text("1 rows with errors")).to_be_visible()
    expect(page.get_by_text(re.compile("line 3 sik.test: page_target"))).to_be_visible()
    expect(page.get_by_role("button", name=re.compile("Save"))).to_be_disabled()
    box.fill(header + "chai.test,Chai,чай,uk-UA,en-US,5,10\nsik.test,Sik,соки,uk-UA,,5,10\n")
    page.get_by_role("button", name="Check").click()
    page.get_by_role("button", name="Save 2 specs").click()
    expect(page.get_by_role("checkbox", name="chai.test")).to_be_visible()
    page.get_by_role("checkbox", name="chai.test").check()
    page.get_by_role("checkbox", name="sik.test").check()
    expect(page.get_by_role("button", name="Generate drafts")).to_be_disabled()  # an estimate first
    page.get_by_role("button", name="Estimate 2 sites").click()
    expect(page.get_by_text(re.compile(r"chai.test: \$[\d.]+ · 10 URLs"))).to_be_visible()
    page.get_by_role("button", name="Generate drafts").click()
    expect(page.get_by_text("2 runs started")).to_be_visible()

    page.get_by_role("tab", name="Runs").click()
    panel = page.get_by_role("tabpanel")
    rows = panel.locator("tbody tr").filter(has_text=re.compile("chai.test|sik.test")).filter(has_text="draft ready")
    expect(rows).to_have_count(2)  # this pass's runs (earlier passes left theirs cancelled)
    for name in ("chai.test", "sik.test"):
        rows.filter(has_text=name).get_by_role("checkbox").check()
    page.get_by_role("button", name="cancel").click()
    expect(rows).to_have_count(0)


def test_media_library_rights_and_an_image_on_a_page(admin: Page):
    """After the first test: kava.test has a run. Upload, confirm rights, put the image on a page."""
    page = admin
    page.on("dialog", lambda d: d.accept())
    found = page.request.get("/api/sites/?q=kava.test").json()["results"]
    site = next(s for s in found if s["domain_name"] == "kava.test")
    page.goto(f"/sites/{site['id']}?tab=ai")
    library = page.locator(".mantine-Card-root").filter(has_text="Media library")
    library.get_by_role("textbox", name="Licence", exact=True).click()
    page.get_by_role("option", name="Our own work").click()
    library.locator('input[type="file"]').set_input_files(os.environ.get("AIGEN_E2E_IMAGE", "cup.png"))
    library.get_by_role("button", name="Add to the library").click()
    card = library.locator(".mantine-Card-root").filter(has_text="cup.png").first  # the newest first
    expect(card.get_by_text("pending")).to_be_visible()
    expect(card.get_by_text("rights not confirmed by an approver")).to_be_visible()
    card.get_by_role("button", name="Confirm rights").click()
    expect(card.get_by_text("approved")).to_be_visible()

    # stock and generated images arrive pending, with what their licence needs
    library.get_by_role("textbox", name="Licensed stock").fill("coffee")
    library.get_by_role("button", name="Search").click()
    library.get_by_role("button", name="Import coffee-1").click()
    expect(library.locator(".mantine-Card-root").filter(has_text="coffee-1").get_by_text("stock").first).to_be_visible()
    library.get_by_role("textbox", name="Generate an image").fill("a cup on a wooden table")
    library.get_by_role("button", name="Generate").click()
    expect(
        library.locator(".mantine-Card-root").filter(has_text="generated.png").first.get_by_text("pending")
    ).to_be_visible()

    # the image on the about page: no alt = a blocker; with alt it passes and shows in the preview
    page.get_by_role("button", name="Open about uk-UA").click()
    drawer = page.get_by_role("dialog")
    drawer.get_by_role("tab", name="Edit").click()
    drawer.get_by_role("button", name="Add an image").click()
    drawer.get_by_role("textbox", name="Image").click()
    page.get_by_role("option", name=re.compile(r"cup\.png \(approved\)")).first.click()
    drawer.get_by_role("button", name="Save as a new revision").click()
    expect(drawer.get_by_text(re.compile("alt text is required"))).to_be_visible()
    drawer.get_by_role("tab", name="Edit").click()
    drawer.get_by_role("textbox", name="Alt text").fill("Чашка кави на столі")
    drawer.get_by_role("button", name="Save as a new revision").click()
    expect(drawer.get_by_text(re.compile("alt text is required"))).to_have_count(0)
    drawer.get_by_role("tab", name="Preview").click()
    expect(drawer.get_by_role("img", name="Чашка кави на столі")).to_be_visible()
