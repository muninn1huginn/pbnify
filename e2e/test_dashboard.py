"""The Dashboard in a real browser."""

import re

import pytest
from playwright.sync_api import Page, expect


@pytest.mark.parametrize("width", [1440, 390])
def test_the_dashboard_has_no_security_card_and_fits_the_screen(page: Page, width):
    page.set_viewport_size({"width": width, "height": 900})
    page.goto("/")
    expect(page.get_by_role("heading", name="Dashboard")).to_be_visible()
    expect(page.get_by_text("Two-factor sign-in")).to_have_count(0)
    # what needs attention, by kind, or that nothing does
    attention = page.locator("#attention")
    expect(attention).to_be_visible()
    assert (
        attention.get_by_text("Nothing needs you right now").count() or attention.locator(".mantine-Card-root").count()
    )
    assert page.evaluate("document.documentElement.scrollWidth <= innerWidth"), "no sideways scroll"


def test_the_dashboard_shows_money_in_cents(page: Page):
    """Spend came as the database's six decimals ("claude $18.720000"); amounts are shown to the cent."""
    page.goto("/")
    expect(page.get_by_text("Servers / month")).to_be_visible()
    text = page.locator("main").inner_text()
    assert "$" in text
    assert not re.search(r"\$\d+\.\d{3,}", text), re.findall(r"\$\d+\.\d{3,}", text)
