"""Website Migration in the browser: a replacement rule counted, the site built again with it, the preview showing
the new brand, the build approved. The stand imported newcafe.test from a fake oldcafe.test (e2e-stand.sh)."""

import re

from playwright.sync_api import expect


def test_a_rule_is_counted_built_previewed_and_the_build_approved(page):
    site = next(s for s in page.request.get("/api/sites/?q=newcafe.test").json()["results"]
                if s["domain_name"] == "newcafe.test")  # fmt: skip
    page.goto(f"/sites/{site['id']}")
    page.get_by_role("tab", name="Migration").click()
    expect(page.get_by_text("Ready for review")).to_be_visible()

    page.get_by_placeholder("Find").fill("Old Cafe")
    page.get_by_placeholder("Replace with").fill("New Cafe")
    page.get_by_role("button", name="Add", exact=True).click()
    expect(page.get_by_role("cell", name="New Cafe", exact=True)).to_be_visible()
    page.get_by_role("button", name="Count matches").click()
    expect(page.get_by_text(re.compile(r"2 of 2 pages would change"))).to_be_visible()

    page.get_by_role("button", name="Build again").click()
    expect(page.get_by_text("Importing")).to_be_visible()
    expect(page.get_by_text("Ready for review")).to_be_visible()  # the stand runs its jobs at once
    migration = page.request.get(f"/api/sites/{site['id']}/migration/").json()["migration"]
    home = page.request.get(migration["preview"]).text()
    assert "New Cafe roasts coffee" in home and "Old Cafe" not in home, "the preview is the new build"

    page.get_by_role("button", name="Old → new addresses").click()
    dialog = page.get_by_role("dialog")
    expect(dialog.get_by_text("https://oldcafe.test/menu/")).to_be_visible()
    page.keyboard.press("Escape")

    page.get_by_role("button", name="Approve this build").click()
    expect(page.get_by_text("Approved: Launch (or Redeploy) the site to put this build live")).to_be_visible()
    expect(page.get_by_text("Approved", exact=True)).to_be_visible()
