"""AI Site Editor (apps.aieditor): a page changed as asked, through validated operations, proposed with its diff,
checks and preview, applied as the page's next Content revision; nothing published, nothing else touched."""

import pytest
from django.contrib.auth.models import User

from apps.aieditor import checks, operations
from apps.aieditor.models import EditRun
from apps.aigen.models import UsageRecord
from apps.builder.sanitize import AI_BODY, PAGE
from apps.cms.models import ContentPage
from apps.cms.sources import source_for
from apps.core.models import AuditLog

from . import test_cms as cms

pytestmark = [pytest.mark.django_db, pytest.mark.usefixtures("fake_claude")]

admin, operator, restored, ai_run = cms.admin, cms.operator, cms.restored, cms.ai_run
api, page_url, HOME = cms.api, cms.page_url, cms.HOME


def runs_url(site, run=None, action=""):
    base = f"/api/sites/{site.pk}/ai-editor/runs/"
    return base + (f"{run}/" if run else "") + (f"{action}/" if action else "")


def ask(c, site, prompt, path="/", key=""):
    r = c.post(runs_url(site), {"path": path, "prompt": prompt, "key": key}, format="json")
    assert r.status_code == 202, r.json()
    return r.json()


# --- the contract --------------------------------------------------------------------------------------------
PAGE_DOC = {"title": "T", "description": "D", "body": "<h1>Head</h1>\n<p>One.</p>\n<p>Two.</p>\n<ul><li>x</li></ul>"}


def test_a_plan_is_read_through_the_allowlist_and_refused_whole():
    page = operations.page_of(PAGE_DOC)
    assert [b for b in page.blocks] == ["<h1>Head</h1>", "<p>One.</p>", "<p>Two.</p>", "<ul><li>x</li></ul>"]

    def plan(*ops, **extra):
        return {"summary": "s", "operations": list(ops), "warnings": [], "clarification": "", **extra}

    ok = operations.check(plan({"op": "replace_block", "block": "b1", "html": '<p onclick="x()">New <b>one</b>.</p>'},
                               {"op": "move_block", "block": "b3", "after": "b0"},
                               {"op": "insert_block", "html": "<p>Added.</p>", "before": "start"},
                               {"op": "set_description", "value": "  New   description "}), page, PAGE)  # fmt: skip
    assert not ok.problems and ok.operations[0]["html"] == "<p>New <b>one</b>.</p>", "the page's policy cleans it"
    doc = operations.apply(page, ok.operations)
    assert doc["body"] == "<p>Added.</p>\n<h1>Head</h1>\n<ul><li>x</li></ul>\n<p>New <b>one</b>.</p>\n<p>Two.</p>"
    assert doc["description"] == "New description" and doc["title"] == "T"
    rows = {(r["id"], r["status"]) for r in operations.diff(page, ok.operations)}
    assert rows == {("description", "changed"), ("+1", "added"), ("b1", "changed"), ("b3", "moved")}

    refused = [
        plan({"op": "run_shell", "value": "rm -rf /"}),  # not an operation
        plan({"op": "replace_block", "block": "b9", "html": "<p>x</p>"}),  # no such block
        plan({"op": "delete_block", "block": "b1"}, {"op": "replace_block", "block": "b1", "html": "<p>x</p>"}),
        plan({"op": "replace_block", "block": "b1", "html": "<script>steal()</script>"}),
        plan({"op": "replace_block", "block": "b1", "html": "<p>a</p><p>b</p>"}),  # two blocks
        plan({"op": "move_block", "block": "b1", "after": "b1"}),
        plan({"op": "insert_block", "html": "<p>x</p>", "after": "b0", "before": "b1"}),
        plan({"op": "set_summary", "value": "no summary on this page"}),
        plan({"op": "set_title", "value": ""}),
        plan(*[{"op": "delete_block", "block": "b0"}] * 41),
        "not a plan",
    ]
    for answer in refused:
        checked = operations.check(answer, page, PAGE)
        assert checked.problems and not checked.operations, answer
    mixed = operations.check(plan({"op": "set_title", "value": "Fine"}, {"op": "nope"}), page, PAGE)
    assert mixed.problems and not mixed.operations, "one bad operation refuses the whole plan"
    assert operations.check(plan({"op": "replace_block", "block": "b1", "html": "<p><i>x</i></p>"}), page, AI_BODY)


def test_the_checks_say_what_a_reviewer_should_look_at():
    base = {
        "title": "Shop",
        "description": "d",
        "body": '<h1>Shop</h1><p>Call +48 123 456 789 or mail <a href="mailto:a@b.pl">a@b.pl</a>, 20% off.</p>',
    }
    edited = {"title": "Shop", "description": "d", "body": "<h2>Shop</h2><p>Call us. Since 1990, 50% off.</p>"}
    _, found = checks.gate(base, edited, normalize=lambda d: d, prompt="", ai_warnings=["verify the tone"])
    text = " | ".join(f"{c['level']}: {c['message']}" for c in found)
    assert "warning: Facts or contacts of the page are gone" in text and "+48 123 456 789" in text and "20%" in text
    assert "New figures" in text and "1990" in text and "50%" in text
    assert "Links taken out: mailto:a@b.pl" in text and "main heading (h1) is gone" in text
    assert "Claude: verify the tone" in text
    _, same = checks.gate(base, dict(base), normalize=lambda d: d, prompt="", ai_warnings=[])
    assert same[0] == {"level": "blocker", "message": "The proposal changes nothing a reader would see"}
    _, asked = checks.gate(base, {**base, "body": base["body"].replace("20%", "30%")}, normalize=lambda d: d,
                           prompt="make it 30% off", ai_warnings=[])  # fmt: skip
    assert not [c for c in asked if "New figures" in c["message"]], "what the operator asked for is not news"


# --- a restored site, end to end -----------------------------------------------------------------------------
def test_ask_review_preview_apply_and_nothing_else_changes(restored, operator, admin, settings, client):
    cms.launch(restored)
    before_live = cms.node_file(settings, restored)
    c = api(operator)
    info = c.get(f"/api/sites/{restored.pk}/ai-editor/?path=/").json()
    assert info["capabilities"]["available"] and "design" in info["capabilities"]["not_supported"]
    assert float(info["estimate"]["usd"]) >= 0 and not info["estimate"]["too_large"]

    run = ask(c, restored, "Rewrite the lead paragraph", key="k-1")
    assert run["status"] == "proposed", run
    assert [r["status"] for r in run["changes"]] == ["changed"] and "Rewritten by AI." in run["changes"][0]["after"]
    assert not run["blockers"] and run["prompt_version"] == 1
    assert ask(c, restored, "Rewrite the lead paragraph", key="k-1")["id"] == run["id"], "a repeat is the same run"
    assert EditRun.objects.count() == 1
    assert not ContentPage.objects.filter(site=restored).exists(), "a proposal is not a revision"

    detail = c.get(runs_url(restored, run["id"])).json()
    assert detail["current"] is True
    url = c.post(runs_url(restored, run["id"], "preview")).json()["url"]
    shown = client.get(url).content.decode()
    assert "Rewritten by AI." in shown and "Second paragraph" in shown and "<title>Glow Notes &amp; more" in shown
    assert "Rewritten by AI." not in client.get(url + "about/").content.decode()
    assert (restored.wayback_plan.output_path / "index.html").read_text() == HOME, "the archive is never written"

    applied = c.post(runs_url(restored, run["id"], "apply")).json()
    assert applied["run"]["status"] == "applied" and applied["page"]["status"] == "draft"
    assert applied["page"]["revision"]["note"].startswith(f"AI edit #{run['id']}")
    assert "Rewritten by AI." in applied["page"]["document"]["body"]
    assert list(ContentPage.objects.filter(site=restored).values_list("path", flat=True)) == ["/"], "one page only"
    assert cms.node_file(settings, restored) == before_live, "applying is not publishing"
    again = c.post(runs_url(restored, run["id"], "apply"))
    assert again.status_code == 400 and "applied already" in again.json()["detail"]
    assert AuditLog.objects.filter(details__action="ai_edit_applied", details__run=run["id"]).exists()

    # published through Content like any edit, by someone who may publish
    r = api(admin).post(f"/api/sites/{restored.pk}/content/publish/", {"paths": ["/"]}, format="json").json()
    assert r["published"] == ["/"]
    live = cms.node_file(settings, restored)
    assert "Rewritten by AI." in live and not cms.FOOTPRINTS.search(live)
    assert '<header class="top">' in live and "<footer><p>&copy; 2012 Glow</p></footer>" in live

    # history: the earlier version back as a new revision
    revisions = c.get(f"/api/sites/{restored.pk}/content/revisions/?path=/").json()["revisions"]
    assert len(revisions) == 1


def test_a_proposal_made_on_an_older_page_is_never_applied(restored, operator):
    c = api(operator)
    run = ask(c, restored, "Rewrite the lead paragraph")
    page = c.get(page_url(restored)).json()
    doc = {**page["document"], "title": "Saved by hand meanwhile"}
    assert c.put(page_url(restored), {"document": doc, "base": None}, format="json").status_code == 200
    assert c.get(runs_url(restored, run["id"])).json()["current"] is False
    r = c.post(runs_url(restored, run["id"], "apply"))
    assert r.status_code == 400 and "regenerate" in r.json()["detail"] and r.json()["run"]["status"] == "stale"
    assert c.get(page_url(restored)).json()["document"]["title"] == "Saved by hand meanwhile", "nothing overwritten"
    fresh = c.post(runs_url(restored, run["id"], "regenerate"), {"key": "again"}, format="json").json()
    assert fresh["status"] == "proposed" and fresh["regenerated_from"] == run["id"]
    assert c.post(runs_url(restored, fresh["id"], "apply")).status_code == 200


def test_unclear_refused_and_unsafe_plans_end_without_a_proposal(restored, operator):
    c = api(operator)
    unclear = ask(c, restored, "ask me first")
    assert unclear["status"] == "clarify" and unclear["clarification"] == "Which block do you mean?"
    assert c.post(runs_url(restored, unclear["id"], "apply")).status_code == 400
    assert c.post(runs_url(restored, unclear["id"], "preview")).status_code == 400

    for prompt in ("do something unknown", "add a script"):
        run = ask(c, restored, prompt)
        assert run["status"] == "failed" and "refused twice" in run["error"], run
        assert UsageRecord.objects.filter(idempotency_key__startswith=f"edit{run['id']}:").count() == 2, "two tries"
        assert c.post(runs_url(restored, run["id"], "apply")).status_code == 400
    assert not ContentPage.objects.filter(site=restored).exists()

    discarded = c.post(runs_url(restored, unclear["id"], "discard")).json()
    assert discarded["status"] == "discarded"
    assert c.post(runs_url(restored, unclear["id"], "discard")).status_code == 400

    stuck = EditRun.objects.create(site=restored, path="/", prompt="x", source_kind="wayback", base_hash="h")
    assert c.post(runs_url(restored, stuck.pk, "cancel")).json()["status"] == "cancelled"
    assert c.post(runs_url(restored, stuck.pk, "apply")).status_code == 400


def test_structure_and_seo_operations(restored, operator):
    c = api(operator)
    moved = ask(c, restored, "move the list to the top")
    assert moved["status"] == "proposed" and [r["status"] for r in moved["changes"]] == ["moved"]
    assert moved["proposed"]["body"].lstrip().startswith("<ul>")
    titled = ask(c, restored, "a better title")
    assert titled["changes"] == [{"kind": "field", "id": "title", "status": "changed",
                                  "before": "Glow Notes & more", "after": "Edited title"}]  # fmt: skip
    gone = ask(c, restored, "delete the last block")
    assert [r["status"] for r in gone["changes"]] == ["removed"]


def test_only_those_who_see_the_site_ask_or_apply(restored, operator, admin):
    stranger = User.objects.create_user("bob", password="x", is_staff=True)
    run = ask(api(operator), restored, "Rewrite the lead paragraph")
    b = api(stranger)
    assert b.post(runs_url(restored), {"path": "/", "prompt": "x"}, format="json").status_code == 404
    assert b.get(f"/api/sites/{restored.pk}/ai-editor/").status_code == 404
    for action in ("", "apply", "discard", "preview", "regenerate"):
        method = b.get if not action else b.post
        assert method(runs_url(restored, run["id"], action)).status_code == 404
    assert EditRun.objects.get(pk=run["id"]).status == "proposed"
    bad = api(operator).post(runs_url(restored), {"path": "/nope/", "prompt": "x"}, format="json")
    assert bad.status_code == 400
    assert api(operator).post(runs_url(restored), {"path": "/", "prompt": " "}, format="json").status_code == 400


def test_a_template_site_says_it_cannot_be_edited(make_site, admin):
    site = make_site("tpl.test")
    info = api(admin).get(f"/api/sites/{site.pk}/ai-editor/").json()
    assert info["capabilities"]["available"] is False and "template" in info["capabilities"]["reason"]
    assert api(admin).post(runs_url(site), {"path": "/", "prompt": "x"}, format="json").status_code == 409


# --- an AI site ----------------------------------------------------------------------------------------------
def test_an_ai_page_is_edited_as_blocks_previewed_and_applied_as_its_revision(ai_run, admin, client):
    site = ai_run.site
    c = api(admin)
    article = next(p for p in c.get(f"/api/sites/{site.pk}/content/").json()["pages"] if p["page_type"] == "article")
    before = c.get(page_url(site, article["path"])).json()
    run = ask(c, site, "Rewrite the first paragraph", path=article["path"])
    assert run["status"] == "proposed", run
    url = c.post(runs_url(site, run["id"], "preview")).json()["url"]
    assert "Rewritten by AI." in client.get(url + article["path"].lstrip("/")).content.decode()
    assert c.get(page_url(site, article["path"])).json()["revision"] == before["revision"], "nothing saved yet"
    applied = c.post(runs_url(site, run["id"], "apply")).json()
    assert applied["run"]["status"] == "applied", applied
    page = c.get(page_url(site, article["path"])).json()
    assert page["revision"]["id"] != before["revision"]["id"] and "Rewritten by AI." in page["document"]["body"]
    assert page["document"]["title"] == before["document"]["title"]
    # the version before the AI edit comes back as a new revision (history is the Content editor's)
    earlier = {"path": article["path"], "revision": before["revision"]["id"]}
    back = c.post(f"/api/sites/{site.pk}/content/restore/", earlier, format="json")
    assert back.status_code == 200 and "Rewritten by AI." not in back.json()["document"]["body"]
    assert back.json()["revision"]["id"] not in (before["revision"]["id"], page["revision"]["id"])


# --- a migrated site: its Content preview looked in the Wayback folder (always 404) ---------------------------
@pytest.fixture
def migrated(make_site, admin, settings, monkeypatch):
    from apps.core import http
    from apps.migration import services as migration
    from apps.migration import source
    from apps.sites.models import Site

    from . import test_migration as stage1

    settings.MIGRATION_ROOT = settings.BUILD_ROOT.parent / "migration"
    settings.MIGRATION_REQUESTS_PER_SECOND = 1000
    monkeypatch.setattr(source, "public_host", lambda host: host.endswith(".test"))
    monkeypatch.setattr(http, "TRANSPORT_OVERRIDE", stage1.site_of(stage1.ROUTES))
    site = make_site("newcafe.test")
    Site.objects.filter(pk=site.pk).update(kind=Site.Kind.MIGRATED)
    site.refresh_from_db()
    job = migration.start(site, admin, source_url="https://oldcafe.test/")
    migration.approve(job, admin, accept_incomplete=True)
    return site


def test_a_migrated_page_is_edited_and_its_preview_is_served(migrated, admin, client):
    c = api(admin)
    preview = c.post(f"/api/sites/{migrated.pk}/content/preview/").json()["url"]
    assert client.get(preview + "about/").status_code == 200, "the Content preview of a migrated site"
    run = ask(c, migrated, "Rewrite the paragraph", path="/about/")
    assert run["status"] == "proposed", run
    shown = client.get(c.post(runs_url(migrated, run["id"], "preview")).json()["url"] + "about/").content.decode()
    assert "Rewritten by AI." in shown and "We roast." not in shown
    assert c.post(runs_url(migrated, run["id"], "apply")).json()["page"]["status"] == "draft"
    assert source_for(migrated).open("/about/")["document"]["body"].count("Rewritten by AI.") == 1


def test_what_the_build_would_refuse_blocks_the_proposal_and_a_failed_preview_says_so(restored, operator, monkeypatch):
    from apps.cms.wayback import RestoredSource

    c = api(operator)
    monkeypatch.setattr(RestoredSource, "build_problems", lambda self, path, doc: ["the text area moved"])
    run = ask(c, restored, "Rewrite the lead paragraph")
    assert run["status"] == "proposed" and run["blockers"] == ["the text area moved"]
    refused = c.post(runs_url(restored, run["id"], "apply"))
    assert refused.status_code == 400 and "the text area moved" in refused.json()["detail"]

    monkeypatch.undo()
    ok = ask(c, restored, "Rewrite the lead paragraph")

    def broken(self, path, doc, *, edit):
        raise RuntimeError("disk full")

    monkeypatch.setattr(RestoredSource, "preview_document", broken)
    r = c.post(runs_url(restored, ok["id"], "preview"))
    assert r.status_code == 400 and "could not be built: disk full" in r.json()["detail"]


# --- a request for several pages of a restored site (apps.aieditor.batch, engine "content") ----------------------
def batch_url(site, what=""):
    return f"/api/sites/{site.pk}/ai-editor/batches/{what}"


def test_a_restored_sites_pages_are_asked_about_at_once_and_applied_as_drafts(restored, operator):
    from apps.aieditor.models import EditBatch

    c = api(operator)
    paths = ["/", "/about/"]
    est = c.post(batch_url(restored, "estimate/"), {"paths": paths}, format="json").json()
    assert [r["path"] for r in est["pages"]] == paths and float(est["usd"]) > 0
    for bad in ([], ["/nosuch/"], [f"/p{i}/" for i in range(31)]):
        assert c.post(batch_url(restored, "estimate/"), {"paths": bad}, format="json").status_code == 400, bad

    r = c.post(batch_url(restored), {"paths": paths, "prompt": "Change the title", "key": "b1"}, format="json")
    assert r.status_code == 202, r.json()
    batch = c.get(batch_url(restored, f"{r.json()['id']}/")).json()
    assert batch["engine"] == "content" and batch["done"] and batch["counts"] == {"proposed": 2}, batch
    assert c.post(batch_url(restored), {"paths": paths, "prompt": "Change the title", "key": "b1"},
                  format="json").json()["id"] == batch["id"], "the same key: the same batch"  # fmt: skip
    assert c.get(cms.page_url(restored, "/about/")).json()["document"]["title"] != "Edited title", "nothing yet"

    # one page saved by someone meanwhile: its proposal is stale, the other applied as the page's draft
    about = c.get(cms.page_url(restored, "/about/")).json()
    c.put(cms.page_url(restored, "/about/"), {"document": {**about["document"], "title": "Saved meanwhile"},
                                               "base": (about["revision"] or {}).get("id")}, format="json")  # fmt: skip
    out = c.post(batch_url(restored, f"{batch['id']}/apply/"), {}, format="json").json()
    result = {x["path"]: x["result"] for x in out["results"]}
    assert result == {"/": "applied", "/about/": "stale"}, out
    assert c.get(cms.page_url(restored, "/")).json()["document"]["title"] == "Edited title"
    assert c.get(cms.page_url(restored, "/about/")).json()["document"]["title"] == "Saved meanwhile"
    assert EditBatch.objects.get(pk=batch["id"]).engine == "content"
    vis = f"/api/sites/{restored.pk}/visual-editor/assistant/batches/{batch['id']}/"
    assert c.get(vis).status_code == 404, "the Visual Editor's batches are its own"
