"""Internal Linking: a scan finds the page no other page links to, a proposal is previewed, approved and put into
the page as a draft, and the run is rolled back. The stand's links.test (deploy/ci/e2e-stand.sh)."""

from playwright.sync_api import Page, expect


def test_an_orphan_gets_a_link_from_the_text_and_the_run_rolls_back(page: Page):
    page.goto("/")
    page.get_by_role("link", name="Internal Linking", exact=True).click()
    expect(page.get_by_role("heading", name="Internal Linking")).to_be_visible()
    page.get_by_placeholder("Search a live site").fill("links.test")
    page.get_by_role("option", name="links.test", exact=True).click()

    page.get_by_role("button", name="Analyze").click()
    expect(page.get_by_text("Analyze run #")).to_be_visible()  # the stand runs its jobs at once
    expect(page.get_by_text("No other page links to these pages")).to_be_visible()
    expect(page.get_by_text("/night-cream/").first).to_be_visible()

    page.get_by_role("button", name="Suggest links").click()
    expect(page.get_by_text("Suggest run #")).to_be_visible()
    page.get_by_role("tab", name="Suggestions").click()
    row = page.get_by_role("row").filter(has_text="→ /night-cream/")
    expect(row.get_by_text("night cream for dry skin", exact=True).first).to_be_visible()
    expect(row.get_by_text("no other page links to it")).to_be_visible()

    row.get_by_role("button", name="Preview").click()
    dialog = page.get_by_role("dialog")
    expect(dialog.get_by_text('<a href="/night-cream/">night cream for dry skin</a>')).to_be_visible()
    dialog.get_by_role("button").first.click()  # close

    row.get_by_role("button", name="Approve").click()
    expect(page.get_by_text("Approved: 1")).to_be_visible()
    page.get_by_text("approved", exact=True).first.click()
    page.get_by_role("button", name="Apply approved").click()
    expect(page.get_by_text("Apply run #")).to_be_visible()
    page.get_by_text("applied", exact=True).first.click()
    expect(page.get_by_role("row").filter(has_text="→ /night-cream/").get_by_text("applied")).to_be_visible()

    page.get_by_role("tab", name="History").click()
    page.once("dialog", lambda d: d.accept())  # "Take the links of run #… out of their pages?"
    page.get_by_role("button", name="Roll back").first.click()
    expect(page.get_by_text("Rollback run #")).to_be_visible()
    page.get_by_role("tab", name="Suggestions").click()
    page.get_by_text("rolled back", exact=True).first.click()
    expect(page.get_by_role("row").filter(has_text="→ /night-cream/")).to_be_visible()

    # chosen with its checkbox and deleted: gone from the list at once
    row = page.get_by_role("row").filter(has_text="→ /night-cream/")
    row.get_by_role("checkbox").check()
    page.once("dialog", lambda d: d.accept())  # "Delete this proposal? …"
    page.get_by_role("button", name="Delete (1)").click()
    expect(page.get_by_text("Deleted: 1")).to_be_visible()
    expect(page.get_by_role("row").filter(has_text="→ /night-cream/")).to_have_count(0)
