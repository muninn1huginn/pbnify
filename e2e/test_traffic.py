"""Traffic in a real browser: the page, a site's tab, and no sideways scroll on a phone."""

import pytest
from playwright.sync_api import Page, expect


@pytest.mark.parametrize("width", [1440, 390])
def test_the_traffic_page_and_a_sites_tab(page: Page, width):
    page.set_viewport_size({"width": width, "height": 900})
    page.goto("/traffic")
    expect(page.get_by_role("heading", name="Traffic")).to_be_visible()
    expect(page.get_by_text("Page views").first).to_be_visible()
    expect(page.get_by_text("Visitors and bots by day")).to_be_visible()
    assert page.evaluate("document.documentElement.scrollWidth <= innerWidth"), "no sideways scroll"
    site = page.locator("tbody a").first
    if site.count():
        site.click()
        expect(page.get_by_role("tab", name="Traffic")).to_have_attribute("aria-selected", "true")
        expect(page.get_by_text("Top pages")).to_be_visible()
