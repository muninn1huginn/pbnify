"""The Retro 90s landing: shown on / to visitors who are not signed in (the signed-in see the Dashboard there), its
windows, the FX levels, a phone's width, and that it neither breaks nor grows while it runs."""

import os

import pytest
from playwright.sync_api import Browser, Page, expect


@pytest.fixture
def visitor(browser: Browser):
    """A browser that is not signed in, with the FX choice of the test (FULL unless it says)."""
    contexts = []

    def make(width=1440, height=900, fx="full", mobile=False) -> Page:
        ctx = browser.new_context(viewport={"width": width, "height": height}, base_url=os.environ["PBNIFY_E2E_URL"],
                                  is_mobile=mobile, has_touch=mobile)  # fmt: skip
        ctx.add_init_script(f"localStorage.setItem('pb-landing-fx', '{fx}')")
        contexts.append(ctx)
        pg = ctx.new_page()
        pg.errors = []
        pg.on("pageerror", lambda e: pg.errors.append(str(e)))
        pg.goto("/")
        expect(pg.locator(".rl-hero")).to_be_visible()
        return pg

    yield make
    for ctx in contexts:
        ctx.close()


def test_the_landing_is_for_visitors_and_its_way_in_is_the_sign_in(visitor, page: Page):
    pg = visitor()
    expect(pg.get_by_role("heading", name="WELCOME TO PBNIFY.EXE")).to_be_visible()
    expect(pg.get_by_text("YOUR WEBSITE CONTROL SYSTEM IS ONLINE")).to_be_visible()  # typed out
    pg.get_by_role("button", name="EXPLORE SYSTEM").click()
    expect(pg.locator("#modules")).to_be_in_viewport()
    pg.get_by_role("link", name="ENTER CONTROL PANEL").click()
    pg.wait_for_url("**/login")
    expect(pg.get_by_label("Username")).to_be_visible()
    assert not pg.errors

    page.goto("/")  # signed in: the Dashboard, as before
    expect(page.locator(".rl")).to_have_count(0)
    expect(page.get_by_role("link", name="Dashboard")).to_be_visible()


def test_windows_drag_minimize_close_and_reset(visitor):
    pg = visitor()
    pg.locator("#desktop").scroll_into_view_if_needed()
    win = pg.locator('[data-win="system"]')
    title = win.locator(".rl-win-title")
    before = win.bounding_box()
    box = title.bounding_box()
    pg.mouse.move(box["x"] + 40, box["y"] + 10)
    pg.mouse.down()
    pg.mouse.move(box["x"] + 240, box["y"] + 130, steps=8)
    pg.mouse.up()
    after = win.bounding_box()
    assert after["x"] - before["x"] > 150 and after["y"] - before["y"] > 80, "dragged by its title bar"
    top = pg.locator(".rl-desk-win").evaluate_all("ws => Math.max(...ws.map(w => +w.style.zIndex))")
    assert win.evaluate("w => +w.style.zIndex") == top, "the dragged window on top"

    title.focus()
    pg.keyboard.press("ArrowLeft")  # the keyboard moves it too
    assert win.bounding_box()["x"] < after["x"]

    pg.get_by_role("button", name="Minimize SYSTEM.EXE").click()
    expect(win).to_have_count(0)
    pg.get_by_role("button", name="SYSTEM.EXE (minimized)").click()
    expect(win).to_be_visible()

    pg.get_by_role("button", name="Close ABOUT.TXT").click()
    expect(pg.locator('[data-win="about"]')).to_have_count(0)
    pg.get_by_role("button", name="Open ABOUT.TXT").click()
    expect(pg.locator('[data-win="about"]')).to_be_visible()

    pg.get_by_role("button", name="Reset desktop").click()
    assert abs(win.bounding_box()["x"] - before["x"]) < 2, "back where it started"

    term = pg.get_by_label("Demo terminal command")
    term.fill("help")
    term.press("Enter")
    expect(pg.locator(".rl-term-out")).to_contain_text("modules   what PBNify runs")
    term.fill("rm -rf /")
    term.press("Enter")
    expect(pg.locator(".rl-term-out")).to_contain_text("'rm' is not recognized")  # nothing runs
    assert not pg.errors


def test_a_module_opens_its_dialog_with_the_way_to_its_page(visitor):
    pg = visitor()
    pg.locator("#modules").scroll_into_view_if_needed()
    pg.locator("#modules").get_by_role("button", name="PUBLISH.EXE").click()
    dialog = pg.get_by_role("dialog", name="Publishing")
    expect(dialog).to_be_visible()
    expect(dialog.get_by_role("link", name="Open module")).to_have_attribute("href", "/publishing")
    pg.keyboard.press("Escape")
    expect(dialog).to_have_count(0)
    assert not pg.errors


def test_fx_low_and_off_really_take_the_motion_away(visitor):
    counts = {}
    for fx in ("full", "low", "off"):
        pg = visitor(fx=fx)
        pg.wait_for_timeout(1500)
        counts[fx] = pg.evaluate("document.getAnimations().filter(a => a.playState === 'running').length")
        expect(pg.locator(".rl")).to_have_attribute("data-fx", fx)
        if fx == "off":  # every function kept: the title whole at once, the windows still there
            expect(pg.get_by_text("YOUR WEBSITE CONTROL SYSTEM IS ONLINE")).to_be_visible()
            expect(pg.locator(".rl-desk-win")).to_have_count(5)
    assert counts["full"] > counts["low"] > counts["off"] == 0, counts

    pg = visitor()
    pg.get_by_role("radio", name="OFF").click()  # the switch, and it is remembered
    expect(pg.locator(".rl")).to_have_attribute("data-fx", "off")
    pg.reload()
    expect(pg.locator(".rl")).to_have_attribute("data-fx", "off")


def test_a_phone_gets_the_landing_in_a_column_without_overflow(visitor):
    pg = visitor(width=390, height=844, mobile=True)
    for section in ("desktop", "modules", "terminal", "gallery", "stats"):
        pg.locator(f"#{section}").scroll_into_view_if_needed()
        pg.wait_for_timeout(300)
        assert pg.evaluate("document.documentElement.scrollWidth <= innerWidth"), f"no sideways scroll at {section}"
    expect(pg.locator(".rl-desktop.is-flow")).to_be_visible()  # windows one under another, no dragging
    assert pg.locator('[data-win="system"]').evaluate("w => getComputedStyle(w).position") == "relative"
    pg.get_by_role("button", name="Start").click()
    pg.locator("#rl-start-menu").get_by_role("button", name="Gallery").click()
    expect(pg.locator("#gallery")).to_be_in_viewport()
    assert not pg.errors


def test_it_does_not_grow_while_it_runs(visitor):
    pg = visitor()
    nodes = "document.getElementsByTagName('*').length"
    pg.wait_for_timeout(1500)
    start = pg.evaluate(nodes)
    for _ in range(6):  # sections scrolled through, dialogs opened and closed, FX switched
        for section in ("desktop", "modules", "terminal", "gallery", "stats"):
            pg.locator(f"#{section}").scroll_into_view_if_needed()
        pg.locator("#modules").get_by_role("button", name="INDEX.EXE").click()
        pg.keyboard.press("Escape")
        pg.get_by_role("radio", name="LOW").click()
        pg.get_by_role("radio", name="FULL").click()
    pg.wait_for_timeout(1500)
    assert pg.evaluate(nodes) - start < 60, "no pile of leftover elements"
    assert not pg.errors
