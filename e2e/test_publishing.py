"""The Publishing page: the live sites and their plans; a plan switched on plans its first posts."""

from playwright.sync_api import Page, expect


def test_a_plan_switched_on_plans_its_first_posts(page: Page):
    page.goto("/")
    page.get_by_role("link", name="Publishing", exact=True).click()
    expect(page.get_by_role("heading", name="Publishing")).to_be_visible()
    row = page.get_by_role("row").filter(has_text="two.test")
    expect(row.get_by_text("off")).to_be_visible()
    row.get_by_text("off").click()

    drawer = page.get_by_role("dialog")
    drawer.get_by_label("Publish new articles on this site").check()
    drawer.get_by_label("Topics from").click()
    page.get_by_role("option", name="Claude only (no DataForSEO)").click()
    drawer.get_by_role("button", name="Save").click()
    expect(page.get_by_text("Plan saved")).to_be_visible()
    expect(drawer.get_by_text("Planned")).to_have_count(2)  # the first two, dated ahead
    expect(drawer.get_by_role("button", name="Write now")).to_have_count(2)
