"""Crawler Access in a real browser: tabs and their URL, Network Sources (CRUD, CSV), Response Templates (editor,
sandboxed preview, versions, diff, rollback, default), a controlled A/B test, the simulator, error and empty states,
and the layout at phone width."""

import re
import time

import pytest
from playwright.sync_api import Page, expect

STAMP = str(int(time.time()))[-6:]  # names unique per run, so the suite can run again on the same server


def api(page: Page, method: str, path: str, data=None):
    token = next(c["value"] for c in page.context.cookies() if c["name"] == "csrftoken")
    r = page.request.fetch(f"/api{path}", method=method, data=data, headers={"X-CSRFToken": token})
    assert r.ok, (path, r.status, r.text())
    return r.json() if r.text() else None


def pick(page: Page, label: str, option: str):
    """A Mantine Select / MultiSelect: open it by its label, choose the option."""
    page.get_by_role("textbox", name=label, exact=True).click()  # not its listbox, labelled the same
    page.get_by_role("option", name=option).first.click()


def stop_leftovers(page: Page):
    """Experiments left running by an interrupted run hold their sites."""
    for exp in api(page, "GET", "/crawler/experiments/")["results"]:
        if exp["name"].startswith("E2E ") and exp["status"] == "running":
            api(page, "POST", f"/crawler/experiments/{exp['id']}/stop/")


def code(page: Page, scope, text: str):
    """Replace a CodeMirror document (the editors are uncontrolled: typing is the way in)."""
    editor = scope.locator(".cm-content").first
    editor.click()
    page.keyboard.press("Control+A")
    page.keyboard.press("Delete")
    editor.fill(text)


def test_tabs_follow_the_url(page: Page):
    page.goto("/crawler-access?tab=sources")
    expect(page.get_by_role("tab", name=re.compile("Network Sources"))).to_have_attribute("aria-selected", "true")
    page.get_by_role("tab", name=re.compile("Templates")).click()
    expect(page).to_have_url(re.compile(r"tab=templates"))
    page.reload()
    expect(page.get_by_role("tab", name=re.compile("Templates"))).to_have_attribute("aria-selected", "true")
    page.get_by_role("tab", name=re.compile("Rules")).click()
    expect(page).not_to_have_url(re.compile(r"tab="))
    page.goto("/crawler-access?tab=nonsense")
    expect(page.get_by_role("tab", name=re.compile("Rules"))).to_have_attribute("aria-selected", "true")


def test_network_sources_crud_and_csv(page: Page, tmp_path):
    page.goto("/crawler-access?tab=sources")
    page.get_by_role("button", name="Add source").click()
    dialog = page.get_by_role("dialog")
    dialog.get_by_label("Name").fill(f"wide {STAMP}")
    dialog.get_by_label("Addresses").fill("10.0.0.0/8\nnot-an-ip")
    expect(dialog.get_by_text(re.compile("wider than /16"))).to_be_visible()  # the server's refusal, under the pool
    expect(dialog.get_by_text(re.compile("“not-an-ip” is not"))).to_be_visible()  # the error, not the textarea
    expect(dialog.get_by_role("button", name="Save")).to_be_disabled()
    octet = int(STAMP) % 250 + 1
    dialog.get_by_label("Addresses").fill(f"198.51.{octet}.7\n198.51.{octet}.20-198.51.{octet}.23")
    expect(dialog.get_by_text("2 new networks")).to_be_visible()
    dialog.get_by_role("button", name="Add 2").click()
    expect(page.get_by_role("row").filter(has_text=f"198.51.{octet}.20/30")).to_be_visible()  # a range as a network
    row = page.get_by_role("row").filter(has_text=f"198.51.{octet}.7/32")
    expect(row).to_be_visible()
    row.get_by_role("button", name=re.compile("^Edit")).click()
    page.get_by_role("dialog").get_by_label("Name").fill(f"lab {STAMP}")
    page.get_by_role("dialog").get_by_role("button", name="Save").click()
    expect(page.get_by_role("row").filter(has_text=f"lab {STAMP}")).to_be_visible()
    row = page.get_by_role("row").filter(has_text=f"lab {STAMP}")
    row.locator(".mantine-Switch-track").click()  # the input itself is visually hidden
    expect(row.get_by_role("switch")).not_to_be_checked()

    bad = tmp_path / "bad.csv"
    bad.write_text("cidr,name\n10.9.0.1,ok\nnope,bad\n10.0.0.0/8,wide\n")
    with page.expect_file_chooser() as chooser:
        page.get_by_role("button", name="Import CSV").click()
    chooser.value.set_files(str(bad))
    dialog = page.get_by_role("dialog", name="Nothing imported: fix these lines")
    expect(dialog.get_by_text("Line 3:")).to_be_visible()
    expect(dialog.get_by_text("Line 4:")).to_be_visible()
    dialog.press("Escape")
    good = tmp_path / "good.csv"
    good.write_text(f"name,group,cidr\nimp-a {STAMP},e2e,10.{octet}.0.1\nimp-b {STAMP},e2e,10.{octet}.1.0/24\n")
    with page.expect_file_chooser() as chooser:
        page.get_by_role("button", name="Import CSV").click()
    chooser.value.set_files(str(good))
    expect(page.get_by_text(re.compile(r"Imported 2: 2 new"))).to_be_visible()
    href = page.get_by_role("link", name="Export CSV").get_attribute("href")
    exported = page.request.get(href).text()
    assert exported.lstrip("﻿").startswith("name,group,purpose,cidr,enabled,notes") and f"10.{octet}.1.0/24" in exported

    page.on("dialog", lambda d: d.accept())  # window.confirm
    page.get_by_role("row").filter(has_text=f"imp-a {STAMP}").get_by_role("button", name=re.compile("^Delete")).click()
    expect(page.get_by_role("row").filter(has_text=f"imp-a {STAMP}")).to_have_count(0)


def test_templates_editor_preview_versions_diff_rollback_default(page: Page):
    name = f"E2E page {STAMP}"
    page.goto("/crawler-access?tab=templates")
    for status in ("403 Forbidden", "404 Not Found", "410 Gone", "429 Too Many Requests", "503 Service Unavailable"):
        expect(page.get_by_text(status, exact=True).first).to_be_visible()
    page.get_by_role("button", name="New template").click()
    dialog = page.get_by_role("dialog")
    dialog.get_by_label("Name").fill(name)
    code(page, dialog.get_by_role("tabpanel"), "<html><head></head><body><h1>Blocked one</h1></body></html>")
    frame = dialog.frame_locator('iframe[title="Template preview"]')
    expect(frame.locator("h1")).to_have_text("Blocked one")
    assert dialog.locator('iframe[title="Template preview"]').get_attribute("sandbox") == "", "nothing allowed"
    dialog.get_by_role("tab", name="CSS").click()
    code(page, dialog.get_by_role("tabpanel"), "h1 { color: rgb(200, 0, 0) }")
    expect(frame.locator("h1")).to_have_css("color", "rgb(200, 0, 0)")
    dialog.get_by_role("tab", name=re.compile("Headers")).click()
    dialog.get_by_role("button", name="Header").click()
    dialog.get_by_placeholder("X-Robots-Tag").fill("Set-Cookie")
    dialog.get_by_placeholder("noindex").fill("a=b")
    expect(dialog.get_by_text(re.compile("set by the server or the site"))).to_be_visible()  # the preview's refusal
    expect(dialog.get_by_role("button", name="Create")).to_be_disabled()
    dialog.get_by_placeholder("X-Robots-Tag").fill("X-Robots-Tag")
    dialog.get_by_placeholder("noindex").fill("noindex")
    expect(dialog.get_by_role("button", name="Create")).to_be_enabled()
    dialog.get_by_role("button", name="Create").click()
    expect(page.get_by_text(f"{name}: version 1 is current")).to_be_visible()

    page.get_by_role("button", name=f"Edit {name}").click()
    dialog = page.get_by_role("dialog")
    code(page, dialog.get_by_role("tabpanel"), "<html><head></head><body><h1>Blocked two</h1></body></html>")
    expect(dialog.frame_locator('iframe[title="Template preview"]').locator("h1")).to_have_text("Blocked two")
    dialog.get_by_role("button", name="Save as a new version").click()
    expect(page.get_by_text(f"{name}: version 2 is current")).to_be_visible()

    page.get_by_role("button", name=f"Versions of {name}").click()
    dialog = page.get_by_role("dialog")
    expect(dialog.get_by_role("row").filter(has_text="v2").get_by_text("current")).to_be_visible()
    dialog.get_by_role("row").filter(has_text="v1").first.click()
    expect(dialog.frame_locator('iframe[title="Template preview"]').locator("h1")).to_have_text("Blocked one")
    dialog.get_by_text("Changes against current").click()
    expect(dialog.locator(".cm-editor").first).to_be_visible()
    expect(dialog.locator(".cm-deletedChunk, .cm-changedLine, .cm-insertedLine").first).to_be_attached()
    dialog.get_by_role("row").filter(has_text="v1").get_by_role("button", name="Make current").click()
    expect(page.get_by_text(re.compile(rf"{name}: v3 is current \(a copy of v1\)"))).to_be_visible()

    page.get_by_role("button", name=f"Default {name}").click()
    expect(page.get_by_text(re.compile(rf"{name} now answers every 403"))).to_be_visible()
    expect(page.get_by_role("button", name=f"Delete {name}")).to_be_disabled()
    page.get_by_role("button", name=f"Default {name}").click()  # back: no status answers with a page
    expect(page.get_by_text("403 answers with the bare status again")).to_be_visible()


def test_preview_runs_no_script_of_the_page(page: Page):
    page.goto("/crawler-access?tab=templates")
    page.get_by_role("button", name="New template").click()
    dialog = page.get_by_role("dialog")
    code(page, dialog.get_by_role("tabpanel"),
         '<h1>x</h1><script>window.parent.document.title="pwned"; parent.__pwned=1</script>'
         '<img src=x onerror="parent.__pwned=2"><a id=l href="https://example.com" target=_top>go</a>')  # fmt: skip
    expect(dialog.frame_locator('iframe[title="Template preview"]').locator("h1")).to_have_text("x")
    time.sleep(0.5)
    assert page.evaluate("window.__pwned") is None and page.title() != "pwned"


def test_api_errors_are_shown(page: Page):
    page.goto("/crawler-access?tab=templates")
    page.get_by_role("button", name="New template").click()
    dialog = page.get_by_role("dialog")
    dialog.get_by_label("Name").fill("Standard 403")  # a name the library already has
    dialog.get_by_role("button", name="Create").click()
    expect(page.get_by_text(re.compile("already exists"))).to_be_visible()


def test_failed_loads_show_an_error_with_retry(page: Page):
    page.route("**/api/crawler/sources/", lambda route: route.fulfill(status=500, body="{}"))
    page.goto("/crawler-access?tab=sources")
    expect(page.get_by_text("Could not load the network sources")).to_be_visible()
    page.unroute("**/api/crawler/sources/")
    page.get_by_role("button", name="Retry").click()
    expect(page.get_by_role("button", name="Add source")).to_be_visible()


def test_controlled_experiment_from_the_form_and_the_simulator(page: Page):
    stop_leftovers(page)
    octet = int(STAMP) % 250 + 1
    source = api(page, "POST", "/crawler/sources/", {"name": f"exp {STAMP}", "cidr": f"192.0.2.{octet}"})
    page.goto("/crawler-access?tab=experiments")
    page.get_by_role("button", name="New experiment").click()
    dialog = page.get_by_role("dialog")
    dialog.get_by_label("Name").first.fill(f"E2E controlled {STAMP}")  # the experiment's; the variants have one too
    expect(dialog.get_by_role("radio", name="Controlled")).to_be_checked()
    pick(page, "Test clients", "AhrefsBot")
    sites = [s["domain"] for s in api(page, "GET", "/crawler/sites/")["results"][:3]]
    assert len(sites) == 3, "the stand needs at least three deployed sites"
    for site in sites:  # SiteSelect searches the server as you type
        page.get_by_role("textbox", name="Sites", exact=True).fill(site)
        page.get_by_role("option", name=site, exact=True).click()
    page.keyboard.press("Escape")
    expect(dialog.get_by_role("button", name="Save draft")).to_be_disabled()  # a controlled test needs sources
    pick(page, "Test sources", f"exp {STAMP} · {source['cidr']}")
    page.keyboard.press("Escape")
    expect(dialog.get_by_role("button", name="Save draft")).to_be_enabled()
    # the page select lists only pages of the variant's status, and none for Log Only
    templates = dialog.get_by_placeholder("Status default")
    expect(templates).to_have_count(2)
    expect(dialog.get_by_placeholder("— (site answers)")).to_be_disabled()
    templates.nth(1).click()  # variant C: 403
    expect(page.get_by_role("option", name="Standard 403")).to_be_visible()
    expect(page.get_by_role("option", name="Standard 429")).to_have_count(0)
    page.get_by_role("option", name="Standard 403").click()
    dialog.get_by_role("button", name="Save draft").click()
    card = page.locator(".mantine-Card-root").filter(has_text=f"E2E controlled {STAMP}")
    expect(card.get_by_text("Controlled · 1 source")).to_be_visible()
    expect(card.get_by_text("C: 403 Forbidden ×1 · Standard 403")).to_be_visible()
    card.get_by_role("button", name="Start").click()
    expect(page.get_by_text(re.compile(r"Rollout #\d+: succeeded"))).to_be_visible()
    expect(card.locator("th", has_text="Page shown")).to_be_visible()

    page.goto("/crawler-access?tab=sources")
    expect(page.get_by_role("button", name="Simulate")).to_be_disabled()  # no site picked yet
    page.get_by_role("textbox", name="Site", exact=True).fill(sites[0])
    page.get_by_role("option", name=sites[0], exact=True).click()
    page.get_by_role("textbox", name="From sources").click()
    page.get_by_role("option", name=re.compile(f"exp {STAMP}")).click()
    page.keyboard.press("Escape")
    page.get_by_role("button", name="Simulate").click()
    table = page.locator("table").filter(has_text="From").last
    expect(table.get_by_role("row").filter(has_text="a browser").first).to_contain_text("200")
    expect(page.get_by_text(re.compile("controlled experiment scoped to"))).to_be_visible()

    page.goto("/crawler-access?tab=rollouts")
    expect(page.get_by_text(f"experiment started: E2E controlled {STAMP}")).to_be_visible()
    page.on("dialog", lambda d: d.accept())
    page.goto("/crawler-access?tab=experiments")
    card = page.locator(".mantine-Card-root").filter(has_text=f"E2E controlled {STAMP}")
    card.get_by_role("button", name="Stop").click()
    expect(page.get_by_text(re.compile(r"Rollout #\d+: succeeded"))).to_be_visible()


@pytest.mark.parametrize("environment,label", [("sandbox", "Sandbox"), ("all_traffic", "All traffic (every client)")])
def test_sandbox_and_all_traffic_experiments_and_their_change_log(page: Page, environment, label):
    """The stand runs on fake servers only, so a sandbox test may start; neither environment takes test sources."""
    stop_leftovers(page)
    name = f"E2E {environment} {STAMP}"
    sites = [s["domain"] for s in api(page, "GET", "/crawler/sites/")["results"][:3]]  # a site per variant
    page.goto("/crawler-access?tab=experiments")
    page.get_by_role("button", name="New experiment").click()
    dialog = page.get_by_role("dialog")
    dialog.get_by_label("Name").first.fill(name)
    dialog.get_by_text(label, exact=True).click()  # the SegmentedControl
    expect(dialog.get_by_role("radio", name=label)).to_be_checked()
    expect(dialog.get_by_role("textbox", name="Test sources")).to_have_count(0)
    pick(page, "Test clients", "AhrefsBot")
    for site in sites:
        page.get_by_role("textbox", name="Sites", exact=True).fill(site)
        page.get_by_role("option", name=site, exact=True).click()
    page.keyboard.press("Escape")
    dialog.get_by_role("button", name="Save draft").click()
    card = page.locator(".mantine-Card-root").filter(has_text=name)
    expect(card.get_by_text(label).first).to_be_visible()
    card.get_by_role("button", name="Start").click()
    expect(page.get_by_text(re.compile(r"Rollout #\d+: succeeded"))).to_be_visible()

    page.goto("/crawler-access?tab=changes")
    def change(what: str):  # by its "What" cell: the rollout rows mention "experiment started: …" too
        return page.get_by_role("row").filter(has=page.get_by_text(what, exact=True)).filter(has_text=name)

    started = change("experiment started")
    expect(started).to_have_count(1)
    expect(started).to_contain_text(f'"environment": "{environment}"')

    page.on("dialog", lambda d: d.accept())
    page.goto("/crawler-access?tab=experiments")
    page.locator(".mantine-Card-root").filter(has_text=name).get_by_role("button", name="Stop").click()
    expect(page.get_by_text(re.compile(r"Rollout #\d+: succeeded"))).to_be_visible()
    page.goto("/crawler-access?tab=changes")
    expect(change("experiment stopped")).to_have_count(1)


def test_apply_bar_counts_pending_sites_and_applies(page: Page):
    """The overview's pending_count / pending_sample drive the bar; Apply brings every site up to date."""
    rules = api(page, "GET", "/crawler/rules/")
    rule = next(r for r in rules if r["category"] != "search_engines")  # a fresh server has no 403 rule yet
    api(page, "PATCH", f"/crawler/rules/{rule['id']}/", {"enabled": not rule["enabled"], "action": "forbid"})
    try:
        page.goto("/crawler-access")
        bar = page.get_by_role("alert").filter(has_text="not up to date")
        expect(bar).to_contain_text(re.compile(r"\d+ sites? not up to date"))
        count = int(re.search(r"(\d+) sites? not up to date", bar.inner_text()).group(1))
        assert count >= 2
        bar.get_by_role("button", name=re.compile(f"Apply to {count} sites?")).click()
        expect(page.get_by_text(re.compile(r"Rollout #\d+: succeeded"))).to_be_visible()
        expect(page.get_by_text(re.compile(r"Every deployed site \(\d+\) has the current policy"))).to_be_visible()
    finally:
        api(page, "PATCH", f"/crawler/rules/{rule['id']}/", {"enabled": rule["enabled"], "action": rule["action"]})
        api(page, "POST", "/crawler/apply/", {"batch_size": 10})


def test_network_rule_for_a_group_set_for_sites_and_applied(page: Page):
    """A pool of a crawler's addresses as one group, a rule for that group, set for every site and applied: the
    sites' configs answer those addresses; the experiment form takes the whole group too."""
    group, name = f"crawler-{STAMP}", f"E2E net {STAMP}"
    octet = (int(STAMP) + 7) % 250 + 1
    page.goto("/crawler-access?tab=sources")
    page.get_by_role("button", name="Add source").click()
    dialog = page.get_by_role("dialog")
    dialog.get_by_label("Name").fill(name)
    dialog.get_by_label("Addresses").fill(f"203.0.{octet}.0/24\n2001:db8:{octet:x}::/48")
    dialog.get_by_label("Group").fill(group)
    expect(dialog.get_by_text("2 new networks")).to_be_visible()
    dialog.get_by_role("button", name="Add 2").click()
    expect(page.get_by_role("row").filter(has_text=f"203.0.{octet}.0/24")).to_be_visible()

    page.goto("/crawler-access")
    page.get_by_role("button", name="Add network rule").click()
    dialog = page.get_by_role("dialog")
    dialog.get_by_label("Name").fill(name)
    pick(page, "Addresses", f"{group} · 2 of 2 enabled")
    dialog.get_by_role("button", name="Save").click()
    row = page.get_by_role("row").filter(has_text=name)
    expect(row.get_by_text("2 networks")).to_be_visible()
    rule = next(r for r in api(page, "GET", "/crawler/network-rules/") if r["name"] == name)
    assert (rule["action"], rule["enabled"]) == ("forbid", False), "nothing answers until it is on or set for sites"
    try:
        row.get_by_role("checkbox").check()
        page.get_by_role("button", name="Set for sites…").click()
        dialog = page.get_by_role("dialog", name="Set for sites")
        pick(page, "What these sites do with them", "410 Gone")
        dialog.get_by_text("All deployed sites").click()
        set_button = dialog.get_by_role("button", name=re.compile(r"^Set for \d+ sites?"))
        count = int(re.search(r"(\d+)", set_button.inner_text()).group(1))
        set_button.click()
        expect(row.get_by_role("cell").nth(5)).to_have_text(str(count))
        bar = page.get_by_role("alert").filter(has_text="not up to date")
        bar.get_by_role("button", name=re.compile(r"Apply to \d+ sites?")).click()
        expect(page.get_by_text(re.compile(r"Rollout #\d+: succeeded"))).to_be_visible()

        site = api(page, "GET", "/crawler/sites/?limit=1")["results"][0]
        policy = api(page, "GET", f"/sites/{site['id']}/crawler_policy/")
        assert policy["networks"][0]["name"] == name and policy["networks"][0]["action"] == "gone"
        assert f"client_ip 2001:db8:{octet:x}::/48 203.0.{octet}.0/24" in policy["caddy"] and not policy["pending"]
        page.goto(f"/sites/{site['id']}")
        expect(page.get_by_role("cell", name=re.compile(rf"^{name} · 2 networks, any User-Agent"))).to_be_visible()

        page.goto("/crawler-access?tab=experiments")
        page.get_by_role("button", name="New experiment").click()
        dialog = page.get_by_role("dialog")
        dialog.get_by_role("button", name=f"{group} (2)").click()
        expect(dialog.get_by_text(re.compile(rf"^{name} · "))).to_have_count(2)  # both networks as test sources
        dialog.press("Escape")
    finally:
        api(page, "DELETE", f"/crawler/network-rules/{rule['id']}/")
        api(page, "POST", "/crawler/apply/", {"batch_size": 10})


def test_layout_holds_at_phone_width(browser, page: Page):
    page.set_viewport_size({"width": 390, "height": 844})
    for tab in ("rules", "experiments", "sources", "templates", "rollouts", "changes"):
        page.goto(f"/crawler-access?tab={tab}")
        page.wait_for_load_state("networkidle")
        overflow = page.evaluate("document.documentElement.scrollWidth - document.documentElement.clientWidth")
        assert overflow <= 1, f"{tab}: the page scrolls sideways by {overflow}px (tables scroll inside themselves)"
