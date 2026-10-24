"""Sites list in a real browser."""

import re
import uuid

import pytest
from playwright.sync_api import Page, expect


@pytest.mark.parametrize("width", [1440, 1024])
def test_files_button_has_its_own_column_centred_and_whole(page: Page, width):
    page.set_viewport_size({"width": width, "height": 800})
    page.goto("/sites")
    button = page.get_by_role("link", name=re.compile(r"^Files of ")).first
    button.wait_for()
    cell = button.locator("xpath=ancestor::td")
    index = cell.evaluate("td => td.cellIndex")
    header = page.locator("thead th").nth(index)
    assert header.inner_text().strip() == "Content · Files", "the button is in the Content · Files column"
    assert page.locator("thead th").nth(index - 1).inner_text().strip() == "Server", "right after Server"
    # the cell's buttons (Content, Files) together, centred in it
    left, right = button.locator("xpath=..").evaluate(
        "g => { const r = [...g.children].map(c => c.getBoundingClientRect());"
        " return [Math.min(...r.map(b => b.left)), Math.max(...r.map(b => b.right))]; }"
    )
    cell_box = cell.bounding_box()
    assert abs((left + right) / 2 - (cell_box["x"] + cell_box["width"] / 2)) <= 1, "centred in its cell"
    assert button.evaluate("e => e.scrollWidth <= e.clientWidth"), "the label is not cut"


def test_sites_are_tagged_in_bulk_and_filtered_by_tag(page: Page):
    tag = f"e2e {uuid.uuid4().hex[:6]}"
    page.goto("/sites")
    first = page.get_by_role("checkbox", name=re.compile(r"^Select (?!page)")).first
    first.wait_for()
    name = first.get_attribute("aria-label").removeprefix("Select ")
    first.check()
    page.get_by_role("button", name="Tags", exact=True).click()
    dialog = page.get_by_role("dialog")
    dialog.get_by_label("Add").fill(tag)
    dialog.get_by_label("Add").press("Enter")
    dialog.get_by_role("button", name="Apply").click()
    expect(dialog).to_be_hidden()
    badge = page.locator("tbody tr", has_text=name).get_by_text(tag, exact=True)
    expect(badge).to_be_visible()
    badge.click()  # a tag on a row filters by it
    expect(page).to_have_url(re.compile(r"[?&]tags=\d+"))
    expect(page.locator("tbody tr")).to_have_count(1)
    expect(page.locator("tbody tr").first).to_contain_text(name)
    # clean up: off again, and the filter finds nothing
    page.get_by_role("checkbox", name=f"Select {name}").check()
    page.get_by_role("button", name="Tags", exact=True).click()
    dialog.get_by_label("Take off").click()
    page.get_by_role("option", name=tag).click()
    dialog.get_by_role("heading").click()  # the list stays open after a pick (more may follow) and covers Apply
    dialog.get_by_role("button", name="Apply").click()
    expect(page.locator("tbody tr")).to_have_count(0)
