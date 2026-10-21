"""Sites list in a real browser."""

import re

import pytest
from playwright.sync_api import Page


@pytest.mark.parametrize("width", [1440, 1024])
def test_files_button_sits_under_the_server_name_centred_and_whole(page: Page, width):
    page.set_viewport_size({"width": width, "height": 800})
    page.goto("/sites")
    button = page.get_by_role("link", name=re.compile(r"^Files of ")).first
    button.wait_for()
    cell = button.locator("xpath=ancestor::td").bounding_box()
    box = button.bounding_box()
    name = button.locator("xpath=preceding-sibling::*[1]").bounding_box()
    assert abs((box["x"] + box["width"] / 2) - (cell["x"] + cell["width"] / 2)) <= 1, "centred in its cell"
    assert name["y"] + name["height"] <= box["y"] + 1, "the server's name is above the button"
    assert button.evaluate("e => e.scrollWidth <= e.clientWidth"), "the label is not cut"
