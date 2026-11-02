"""AI Generator in a real browser: create a site, its settings, keywords and design, the draft, editing with a
diff, approvals, the sandboxed preview, release approval and deploy; the prompt admin; an operator without the
approve permission.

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


def png(path, width=64, height=48, rgb=(120, 80, 40)):
    """A small solid-colour PNG to upload (any real image would do)."""
    import struct
    import zlib

    def chunk(kind, body):
        return struct.pack(">I", len(body)) + kind + body + struct.pack(">I", zlib.crc32(kind + body) & 0xFFFFFFFF)

    raw = b"".join(b"\x00" + bytes(rgb) * width for _ in range(height))
    ihdr = struct.pack(">IIBBBBB", width, height, 8, 2, 0, 0, 0)
    body = chunk(b"IHDR", ihdr) + chunk(b"IDAT", zlib.compress(raw)) + chunk(b"IEND", b"")
    path.write_bytes(b"\x89PNG\r\n\x1a\n" + body)
    return str(path)


def test_create_an_ai_site_write_review_approve_preview_and_deploy(admin: Page):
    """Run once per fresh stand (reset.sh): the second deploy of kava.test is a redeploy and takes the same path."""
    page = admin
    page.on("dialog", lambda d: d.accept())
    page.goto("/sites")
    page.get_by_role("button", name="New site").click()
    dialog = page.get_by_role("dialog")
    expect(dialog.get_by_role("radio", name="AI Generator")).to_be_checked()  # the default way to make a site
    dialog.get_by_placeholder("example.com").fill(f"ai{STAMP}.test")
    dialog.get_by_role("textbox", name="Registrar").click()
    page.get_by_role("option", name="fr").click()
    dialog.get_by_role("button", name="Create").click()
    page.wait_for_url(re.compile(r"/sites/\d+\?tab=ai"))
    expect(page.get_by_text("Describe the site")).to_be_visible()
    expect(page.get_by_role("tab", name="Content")).to_be_disabled()  # nothing to do before the settings

    # the whole cycle on the seeded site, whose domain is in the (fake) registrar account and can launch
    site = next(
        s for s in page.request.get("/api/sites/?q=kava.test").json()["results"] if s["domain_name"] == "kava.test"
    )
    page.goto(f"/sites/{site['id']}?tab=ai&step=settings")

    # Settings: the main fields, the rest folded away; saving generates nothing
    field(page, "Site name").fill("Kava Lab")
    field(page, "Topic").fill("кава вдома")
    field(page, "Language").fill("uk-UA")  # the form starts from "en"
    page.get_by_label("Audience").fill("дорослі, що варять каву вдома")
    countries = page.get_by_role("textbox", name=re.compile("^Countries"))
    countries.fill("UA")
    countries.press("Enter")
    languages = page.get_by_role("textbox", name=re.compile("^More languages"))
    languages.fill("en-US")
    languages.press("Enter")
    pages = page.get_by_role("textbox", name=re.compile("^Pages"))
    pages.fill("6")
    pages.blur()
    page.get_by_role("button", name="More settings").click()
    page.get_by_label("Never claim").fill("лікує тиск")
    page.get_by_role("button", name="Save settings").click()
    # the first save of a site's settings moves on to its keywords (an edit later stays and shows "Saved")
    expect(page).to_have_url(re.compile(r"step=seo"))

    # Keywords, pasted as keyword;volume
    page.get_by_role("tab", name=re.compile("Keywords")).click()
    page.get_by_label("Paste a list").fill("кава вдома;1300\nяк зварити каву;480")
    page.get_by_role("button", name="Add the pasted keywords").click()
    expect(page.get_by_text("2 keywords").first).to_be_visible()

    # Design: the look in words and the header buttons with their own links
    page.get_by_role("tab", name=re.compile("Design")).click()
    style = page.get_by_placeholder(re.compile("^Casino style"))
    style.fill("Спокійний світлий дизайн, кавово-коричневий основний колір")
    page.get_by_role("button", name="Add", exact=True).click()  # not the header's "Add tags"
    page.get_by_placeholder("Sign up").fill("Замовити")
    page.get_by_placeholder("https://…").fill("https://kava.example/order")
    page.get_by_role("button", name=re.compile("^(Save|Generate design)$")).click()

    # Content: the estimate, then the draft (a new one when an earlier pass left one)
    page.get_by_role("tab", name=re.compile("Content")).click()
    if page.get_by_role("button", name="More").is_visible():
        page.get_by_role("button", name="More").click()
        page.get_by_role("menuitem", name=re.compile("Generate a new draft")).click()
    page.get_by_role("button", name="Estimate the cost").click()
    expect(page.get_by_text("6 pages", exact=True)).to_be_visible()
    expect(page.get_by_text(re.compile(r"12 URLs · uk-UA, en-US"))).to_be_visible()
    page.get_by_role("button", name=re.compile("^Generate (the site|a new draft)$")).click()
    # the stand writes the whole draft inside the request (eager tasks): seconds on a slower runner
    expect(page.get_by_text(re.compile(r"^Draft #\d+$"))).to_be_visible(timeout=30_000)
    expect(page.get_by_text("draft ready", exact=True).first).to_be_visible(timeout=30_000)
    expect(page.get_by_text("12 / 12").first).to_be_visible(timeout=30_000)

    # open the about page in Ukrainian, edit it, see the diff
    page.get_by_role("tab", name=re.compile("Content")).click()  # the pages table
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
    page.get_by_role("button", name=re.compile(r"Approve \d+ ready pages")).click()
    expect(page.get_by_role("button", name=re.compile(r"Approve \d+ ready pages"))).to_have_count(0)

    # the header button is on the site, as the operator set it
    page.get_by_role("tab", name=re.compile("Publish")).click()
    page.get_by_role("button", name="Build preview").click()
    expect(page.get_by_text("built", exact=True)).to_be_visible()
    with page.context.expect_page() as popup:
        page.get_by_role("link", name="Open preview").click()
    preview = popup.value
    preview.wait_for_load_state()
    expect(preview.locator("html")).to_have_attribute("lang", "uk-UA")
    expect(preview.locator('link[hreflang="en-US"]')).to_have_count(1)
    expect(preview.get_by_role("heading", level=1)).to_be_visible()
    expect(preview.get_by_role("link", name="Замовити")).to_have_attribute("href", "https://kava.example/order")
    preview.close()
    page.get_by_role("tab", name=re.compile("Design")).click()
    expect(page.frame_locator('iframe[title="Site preview"]').get_by_role("heading", level=1)).to_be_visible()

    # approve exactly this release, deploy through the platform's own pipeline
    page.get_by_role("tab", name=re.compile("Publish")).click()
    expect(page.get_by_role("button", name=re.compile("Approve release"))).to_be_disabled()
    page.get_by_label("I opened the preview and checked this exact release").check()
    page.get_by_role("button", name=re.compile("Approve release")).click()
    expect(page.get_by_text("approved", exact=True).first).to_be_visible()
    page.get_by_role("button", name="Deploy", exact=True).click()
    expect(page.get_by_text("deployed", exact=True).first).to_be_visible(timeout=30_000)


def test_prompts_are_edited_in_place_and_restored(admin: Page):
    page = admin
    page.goto("/ai-prompts")
    page.get_by_role("tab", name="Page text").click()
    message = page.get_by_label("Message")
    message.fill(message.input_value() + f"\nKeep it short ({STAMP}).")
    page.get_by_role("button", name="Save", exact=True).click()
    expect(page.get_by_role("button", name="Saved")).to_be_disabled()
    page.reload()
    page.get_by_role("tab", name="Page text").click()
    expect(page.get_by_label("Message")).to_have_value(re.compile(f"Keep it short \\({STAMP}\\)"))
    page.get_by_role("button", name="Restore the built-in text").click()
    page.get_by_role("button", name="Save", exact=True).click()
    expect(page.get_by_role("button", name="Restore the built-in text")).to_be_disabled()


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
    page.goto("/sites")
    page.get_by_role("button", name="Import from CSV").click()
    header = "domain,brand_name,topic,primary_locale,extra_locales,page_target,budget_cap_usd\n"
    box = page.locator("textarea").first
    box.fill(header + "chai.test,Chai,чай,uk-UA,en-US,5,10\nsik.test,Sik,соки,uk-UA,,2,10\n")
    page.get_by_role("button", name="Check").click()
    expect(page.get_by_text("1 rows with errors")).to_be_visible()
    expect(page.get_by_text(re.compile("line 3 sik.test: page_target"))).to_be_visible()
    expect(page.get_by_role("button", name=re.compile("Save"))).to_be_disabled()
    box.fill(header + "chai.test,Chai,чай,uk-UA,en-US,5,10\nsik.test,Sik,соки,uk-UA,,5,10\n")
    page.get_by_role("button", name="Check").click()
    page.get_by_role("button", name="Save 2 specs").click()
    expect(page.get_by_role("checkbox", name="chai.test", exact=True)).to_be_visible()
    page.get_by_role("checkbox", name="chai.test", exact=True).check()
    page.get_by_role("checkbox", name="sik.test", exact=True).check()
    expect(page.get_by_role("button", name="Generate drafts")).to_be_disabled()  # an estimate first
    page.get_by_role("button", name="Estimate 2 sites").click()
    expect(page.get_by_text(re.compile(r"chai.test: \$[\d.]+ · 10 URLs"))).to_be_visible()
    page.get_by_role("button", name="Generate drafts").click()
    # the stand runs jobs inside the request (eager): both drafts are written before the answer comes
    expect(page.get_by_text("2 runs started")).to_be_visible(timeout=30_000)

    page.keyboard.press("Escape")

    # each draft is on its site; stopped again so the next pass starts clean
    for name in ("chai.test", "sik.test"):
        site = next(s for s in page.request.get(f"/api/sites/?q={name}").json()["results"] if s["domain_name"] == name)
        page.goto(f"/sites/{site['id']}?tab=ai&step=content")
        expect(page.get_by_text("draft ready", exact=True).first).to_be_visible(timeout=30_000)
        page.get_by_role("button", name="More").click()
        page.get_by_role("menuitem", name="Stop generating").click()
        expect(page.get_by_text("cancelled", exact=True).first).to_be_visible()


def test_media_library_rights_and_an_image_on_a_page(admin: Page, tmp_path):
    """After the first test: kava.test has a run. Upload, confirm rights, put the image on a page."""
    page = admin
    page.on("dialog", lambda d: d.accept())
    found = page.request.get("/api/sites/?q=kava.test").json()["results"]
    site = next(s for s in found if s["domain_name"] == "kava.test")
    page.goto(f"/sites/{site['id']}?tab=ai&step=media")
    library = page.locator(".mantine-Card-root").filter(has_text="Media library")
    library.get_by_role("textbox", name="Licence", exact=True).click()
    page.get_by_role("option", name="Our own work").click()
    image = os.environ.get("AIGEN_E2E_IMAGE") or png(tmp_path / "cup.png")
    library.locator('input[type="file"]').set_input_files(image)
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
    page.get_by_role("tab", name=re.compile("Content")).click()  # the pages table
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
