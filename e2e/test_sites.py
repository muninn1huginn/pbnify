"""Sites list in a real browser."""

import re

import pytest
from playwright.sync_api import Page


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
