"""Browser tests of the web app (Playwright, Chromium), against a running PBNify with test data.

Not part of the main suite (pytest's testpaths is tests/): they need a browser and a server.

    pip install pytest playwright==1.48.0 && playwright install chromium
    PBNIFY_E2E_URL=http://127.0.0.1:8000 PBNIFY_E2E_USER=… PBNIFY_E2E_PASSWORD=… pytest e2e/

The server must be a test instance (fake providers, CELERY_TASK_ALWAYS_EAGER=1, REQUIRE_2FA=0) with at least two
deployed sites: the tests create and change sources, templates and experiments there.
"""

import os

import pytest

playwright = pytest.importorskip("playwright.sync_api")

BASE = os.environ.get("PBNIFY_E2E_URL", "")
if not BASE:
    pytest.skip("PBNIFY_E2E_URL is not set", allow_module_level=True)


@pytest.fixture(scope="session")
def browser():
    with playwright.sync_playwright() as p:
        b = p.chromium.launch(args=["--no-sandbox"])
        yield b
        b.close()


@pytest.fixture
def page(browser):
    ctx = browser.new_context(viewport={"width": 1440, "height": 900}, base_url=BASE)
    pg = ctx.new_page()
    pg.goto("/login")
    pg.get_by_label("Username").fill(os.environ["PBNIFY_E2E_USER"])
    pg.get_by_label("Password").fill(os.environ["PBNIFY_E2E_PASSWORD"])
    pg.get_by_role("button", name="Sign in").click()
    pg.wait_for_url(lambda url: "/login" not in url)
    errors = []
    pg.on("pageerror", lambda e: errors.append(str(e)))
    yield pg
    assert not errors, f"JavaScript errors: {errors}"
    ctx.close()
