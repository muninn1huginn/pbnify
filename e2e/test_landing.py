"""The landing: shown on / to visitors who are not signed in (the signed-in see the Dashboard there), its windows,
reduced motion, a phone's width, and that it neither breaks nor grows while it runs."""

import os

import pytest
from playwright.sync_api import Browser, Page, expect


@pytest.fixture
def visitor(browser: Browser):
    """A browser that is not signed in (asking for reduced motion when the test says)."""
    contexts = []

    def make(width=1440, height=900, reduced=False, mobile=False) -> Page:
        ctx = browser.new_context(viewport={"width": width, "height": height}, base_url=os.environ["PBNIFY_E2E_URL"],
                                  is_mobile=mobile, has_touch=mobile,
                                  reduced_motion="reduce" if reduced else "no-preference")  # fmt: skip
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
    expect(pg.get_by_role("heading", name="WELCOME TO PBNIFY.NET")).to_be_visible()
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


OVERLAPS = """() => {
  const r = [...document.querySelectorAll('.rl-desk-win')].map(w => w.getBoundingClientRect());
  const hit = (a, b) => a.left < b.right && a.right > b.left && a.top < b.bottom && a.bottom > b.top;
  return r.flatMap((a, i) => r.slice(i + 1).filter(b => hit(a, b))).length;
}"""


def test_windows_drag_minimize_close_and_reset(visitor):
    pg = visitor()
    pg.locator("#desktop").scroll_into_view_if_needed()
    assert pg.evaluate(OVERLAPS) == 0, "the windows start apart"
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

    pg.locator('[data-win="about"] .rl-win-title').focus()
    for _ in range(12):
        pg.keyboard.press("ArrowRight")  # moved over the others
    assert pg.evaluate(OVERLAPS) > 0
    pg.get_by_role("button", name="Auto Arrange").click()
    assert pg.evaluate(OVERLAPS) == 0, "laid out apart again"

    pg.get_by_role("button", name="Reset desktop").click()
    assert abs(win.bounding_box()["x"] - before["x"]) < 2, "back where it started"

    term = pg.get_by_label("Demo terminal command")
    term.fill("help")
    term.press("Enter")
    expect(pg.locator(".rl-term-out")).to_contain_text("modules   what PBNify runs")
    term.fill("rm -rf /")
    term.press("Enter")
    expect(pg.locator(".rl-term-out")).to_contain_text("'rm' is not recognized")  # nothing runs
    term.fill("<img src=x onerror=alert(1)>")
    term.press("Enter")
    expect(pg.locator(".rl-term-out img")).to_have_count(0)  # what is typed is text, never markup

    facts = pg.locator('[data-win="download"]')
    expect(facts).to_contain_text("Fact 1 of 8")
    facts.get_by_role("button", name="Next fact").click()
    expect(facts).to_contain_text("Fact 2 of 8")
    assert not pg.errors


def test_the_taskbar_covers_nothing(visitor):
    pg = visitor()
    pg.evaluate("scrollTo(0, document.documentElement.scrollHeight)")
    bar = pg.locator(".rl-taskbar").bounding_box()
    assert pg.get_by_role("button", name="BACK TO TOP").bounding_box()["y"] + 40 <= bar["y"], "the page ends above it"
    pg.evaluate("scrollTo(0, 0)")
    pg.get_by_role("button", name="Open SYSTEM.EXE").focus()  # a focused element is scrolled clear of it
    box = pg.get_by_role("button", name="Open SYSTEM.EXE").bounding_box()
    assert box["y"] + box["height"] <= bar["y"]
    assert not pg.errors


def test_the_live_terminal_keeps_clear_of_its_edge_and_lets_the_reader_scroll_up(visitor):
    pg = visitor()
    pg.locator("#terminal").scroll_into_view_if_needed()
    out = pg.locator(".rl-crt-out")
    expect(out.locator(".rl-crt-line").first).to_be_visible()
    assert out.locator(".rl-crt-line").first.bounding_box()["y"] - out.bounding_box()["y"] >= 24, (
        "the first line clear of the glass's top"
    )
    # polled from here: wait_for_function evals its predicate in the page, which the CSP (no unsafe-eval) refuses
    for _ in range(300):
        if out.evaluate("el => el.scrollHeight > el.clientHeight"):
            break
        pg.wait_for_timeout(100)
    else:
        raise AssertionError("the output never outgrew its box")
    out.evaluate("el => el.scrollTo({ top: 0 })")
    pg.wait_for_timeout(600)
    assert out.evaluate("el => el.scrollTop") == 0, "the reader's scroll is kept while it types"
    assert not pg.errors


def test_a_module_opens_its_dialog_with_the_way_to_its_page(visitor):
    pg = visitor()
    pg.locator("#modules").scroll_into_view_if_needed()
    # the cards float: reached with the keyboard (which must work anyway), not by aiming at a moving target
    pg.locator("#modules").get_by_role("button", name="PUBLISH.EXE").focus()
    pg.keyboard.press("Enter")
    dialog = pg.get_by_role("dialog", name="Publishing")
    expect(dialog).to_be_visible()
    expect(dialog.get_by_role("link", name="Open module")).to_have_attribute("href", "/publishing")
    pg.keyboard.press("Escape")
    expect(dialog).to_have_count(0)
    assert not pg.errors


def test_reduced_motion_takes_the_motion_away_and_keeps_everything(visitor):
    counts = {}
    for reduced in (False, True):
        pg = visitor(reduced=reduced)
        pg.wait_for_timeout(1500)
        counts[reduced] = pg.evaluate("document.getAnimations().filter(a => a.playState === 'running').length")
        expect(pg.locator(".rl")).to_have_attribute("data-fx", "off" if reduced else "full")
    assert counts[False] > counts[True] == 0, counts
    # every function kept: the title whole at once, the windows still there
    expect(pg.get_by_text("YOUR WEBSITE CONTROL SYSTEM IS ONLINE")).to_be_visible()
    expect(pg.locator(".rl-desk-win")).to_have_count(5)


def test_a_phone_gets_the_landing_in_a_column_without_overflow(visitor):
    pg = visitor(width=390, height=844, mobile=True)
    for section in ("desktop", "modules", "terminal"):
        pg.locator(f"#{section}").scroll_into_view_if_needed()
        pg.wait_for_timeout(300)
        assert pg.evaluate("document.documentElement.scrollWidth <= innerWidth"), f"no sideways scroll at {section}"
    expect(pg.locator(".rl-desktop.is-flow")).to_be_visible()  # windows one under another, no dragging
    assert pg.locator('[data-win="system"]').evaluate("w => getComputedStyle(w).position") == "relative"
    pg.get_by_role("button", name="Start").click()
    pg.locator("#rl-start-menu").get_by_role("button", name="Terminal").click()
    expect(pg.locator("#terminal")).to_be_in_viewport()
    assert not pg.errors


def test_it_does_not_grow_while_it_runs(visitor):
    pg = visitor()
    nodes = "document.getElementsByTagName('*').length"
    pg.wait_for_timeout(1500)
    start = pg.evaluate(nodes)
    for _ in range(6):  # sections scrolled through, dialogs opened and closed
        for section in ("desktop", "modules", "terminal"):
            pg.locator(f"#{section}").scroll_into_view_if_needed()
        pg.locator("#modules").get_by_role("button", name="INDEX.EXE").focus()
        pg.keyboard.press("Enter")
        pg.keyboard.press("Escape")
    pg.wait_for_timeout(1500)
    assert pg.evaluate(nodes) - start < 60, "no pile of leftover elements"
    assert not pg.errors


def test_five_quick_clicks_on_the_globe_bring_the_laser_cat(visitor):
    pg = visitor()
    globe = pg.locator(".rl-globe")
    box = globe.bounding_box()
    for _ in range(5):
        pg.mouse.click(box["x"] + box["width"] / 2, box["y"] + box["height"] / 2)
    expect(pg.locator(".rl-cat")).to_be_visible()
    expect(pg.locator(".rl-lasers line")).to_have_count(2)  # one beam an eye
    expect(pg.locator(".rl-logo[data-destroyed]")).to_have_count(1)  # the globe is gone…
    expect(pg.locator(".rl-cat")).to_have_count(0, timeout=4000)
    expect(pg.locator(".rl-logo[data-destroyed]")).to_have_count(0, timeout=4000)  # …and back
    expect(pg.get_by_role("dialog")).to_have_count(0)  # no message on the clicks any more
    assert not pg.errors
