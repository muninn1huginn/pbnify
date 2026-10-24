"""The Redirects page: a rule is a draft until it is deployed; a CSV is shown before it is applied; a loop is caught."""

from playwright.sync_api import Page, expect

CSV = (
    b"source_url,destination_url,status_code\n"
    b"/e2e-a/,/e2e-b/,301\n"
    b"javascript:alert(1),/x/,301\n"
    b"/e2e-c/,/e2e-d/,301\n"
    b"/e2e-d/,/e2e-c/,301\n"
)


def _site(page: Page, domain: str):
    page.goto("/")
    page.get_by_role("link", name="Redirects", exact=True).click()
    expect(page.get_by_role("heading", name="Redirects")).to_be_visible()
    page.get_by_placeholder("Search a live site").fill(domain)
    page.get_by_role("option", name=domain, exact=True).click()


def _verify_after_deploy(page: Page, on: bool):
    page.get_by_role("tab", name="Settings").click()
    switch = page.get_by_label("Ask every rule on the live site after a deploy")
    if switch.is_checked() != on:
        switch.click(force=True)  # Mantine's switch: the input sits under its track
        expect(page.get_by_text("Settings saved")).to_be_visible()
    expect(switch).to_be_checked(checked=on)


def test_a_rule_is_a_draft_until_deployed_then_active_with_a_revision(page: Page):
    _site(page, "three.test")
    # the stand's domains do not resolve: the check on the live site would roll every deploy back
    _verify_after_deploy(page, False)
    try:
        page.get_by_role("tab", name="Rules").click()
        page.get_by_role("button", name="New redirect").click()
        modal = page.get_by_role("dialog")
        modal.get_by_label("Source").fill("/e2e-old/")
        modal.get_by_label("Destination").fill("/e2e-new/")
        modal.get_by_role("button", name="Save").click()
        expect(page.get_by_text("Saved as a draft: validate and deploy to put it live")).to_be_visible()
        row = page.get_by_role("row").filter(has_text="/e2e-old/")
        expect(row.get_by_text("Draft")).to_be_visible()

        page.get_by_role("button", name="Validate").click()
        expect(page.get_by_text("Validated:")).to_be_visible()
        page.get_by_role("button", name="Deploy to the site").click()
        expect(row.get_by_text("Active")).to_be_visible()  # the stand runs its jobs at once

        page.get_by_role("tab", name="History").click()
        expect(page.get_by_role("cell", name="1 rule(s)").first).to_be_visible()  # the newest first

        # taken out again: deleted at the next deploy, not before
        page.get_by_role("tab", name="Rules").click()
        page.once("dialog", lambda d: d.accept())  # "Delete /e2e-old/? The site serves it until the next deploy."
        row.get_by_label("Delete /e2e-old/").click()
        expect(page.get_by_text("Marked for removal: the site serves it until you deploy")).to_be_visible()
        expect(row.get_by_text("Deleted at deploy")).to_be_visible()
        expect(page.get_by_text("1 change not on the site yet")).to_be_visible()  # said above the list
        page.get_by_role("button", name="Deploy to the site").click()
        expect(page.get_by_text("No redirects yet.")).to_be_visible()
        expect(page.get_by_text("not on the site yet")).to_have_count(0)
    finally:
        _verify_after_deploy(page, True)


def test_a_csv_is_shown_first_and_a_loop_is_caught(page: Page):
    _site(page, "one.test")
    page.get_by_role("tab", name="Import").click()
    page.locator("input[type=file]").set_input_files({"name": "e2e.csv", "mimeType": "text/csv", "buffer": CSV})
    expect(page.get_by_text("e2e.csv: 4 rows, 1 to apply, 3 invalid")).to_be_visible()
    for line in (3, 4, 5):  # javascript:, and the two rows that send to each other
        expect(page.get_by_label(f"Apply line {line}")).to_be_disabled()
    expect(page.get_by_role("row").filter(has_text="/e2e-c/").get_by_text("A loop").first).to_be_visible()
    page.get_by_role("button", name="Apply 1 row(s)").click()
    expect(page.get_by_text("1 applied as drafts")).to_be_visible()

    # the way back, written by hand: saved as a draft with its error, shown in Issues, refused by a deploy
    page.get_by_role("tab", name="Rules").click()
    page.get_by_role("button", name="New redirect").click()
    modal = page.get_by_role("dialog")
    modal.get_by_label("Source").fill("/e2e-b/")
    modal.get_by_label("Destination").fill("/e2e-a/")
    modal.get_by_role("button", name="Save").click()
    expect(page.get_by_text("Saved as a draft: it has errors to fix")).to_be_visible()
    page.get_by_role("tab", name="Issues").click()
    expect(page.get_by_text("/e2e-b/ → /e2e-a/", exact=True)).to_be_visible()
    expect(page.get_by_text("A loop").first).to_be_visible()
    page.get_by_role("button", name="Deploy to the site").click()
    expect(page.get_by_text("A loop:").last).to_be_visible()

    page.get_by_role("tab", name="Rules").click()
    page.get_by_label("Select all").check()
    page.get_by_role("button", name="2 selected").click()
    page.get_by_role("menuitem", name="Delete").click()
    expect(page.get_by_text("No redirects yet.")).to_be_visible()  # drafts never deployed: gone at once
