"""The Indexing page: the live sites, the warning while DataForSEO is not set up, the admins' schedule."""

from playwright.sync_api import Page, expect


def test_the_live_sites_and_the_schedule(page: Page):
    page.goto("/")
    page.get_by_role("link", name="Indexing").click()
    expect(page.get_by_role("heading", name="Indexing")).to_be_visible()
    expect(page.get_by_text("DataForSEO is not set up")).to_be_visible()  # the stand has no account
    for site in ("one.test", "two.test", "three.test"):
        expect(page.get_by_role("link", name=site, exact=True)).to_be_visible()

    expect(page.get_by_text("Runs every day at 03:00 (Europe/Kyiv)")).to_be_visible()
    expect(page.get_by_role("button", name="Run now")).to_be_disabled()  # nothing to run with
    page.locator("label", has_text="Sun").click()  # every day by default: Sunday off
    page.get_by_role("button", name="Save").click()
    expect(page.get_by_text("Runs on Mon, Tue, Wed, Thu, Fri, Sat at 03:00")).to_be_visible()
    expect(page.get_by_text("Next run")).to_be_visible()
    page.reload()
    expect(page.get_by_text("Runs on Mon, Tue, Wed, Thu, Fri, Sat at 03:00")).to_be_visible()
    expect(page.get_by_role("button", name="Save")).to_be_disabled()
    page.locator("label", has_text="Mon").click()
    page.locator("label", has_text="Mon").click()  # the same days again: nothing to save
    expect(page.get_by_role("button", name="Save")).to_be_disabled()
    page.locator("label", has_text="Sun").click()
    page.get_by_role("button", name="Save").click()
    expect(page.get_by_text("Runs every day at 03:00")).to_be_visible()
