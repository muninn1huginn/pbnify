"""The Visual Editor's assistant (apps.visualeditor.assistant): a request on the editor's document within a scope,
planned as operations on blocks by their ids, checked one by one, proposed with its changes and checks; the editor
puts it in its draft as one step. Nothing is saved or published by the assistant."""

import pytest

from apps.aieditor.models import EditRun
from apps.aigen.providers import FakeProvider
from apps.core.models import AuditLog
from apps.visualeditor.assistant import contract

from . import test_cms as cms

pytestmark = [pytest.mark.django_db, pytest.mark.usefixtures("fake_claude")]
admin, operator, ai_run = cms.admin, cms.operator, cms.ai_run
api = cms.api


# --- the contract ----------------------------------------------------------------------------------------------
DOC = {
    "schema_version": 1, "title": "Coffee", "description": "About coffee", "summary": "",
    "blocks": [
        {"id": "bhead0001", "type": "heading", "level": 2, "text": "Beans"},
        {"id": "bpara0001", "type": "paragraph", "text": "Arabica is sweet.", "html": "Arabica is <b>sweet</b>."},
        {"id": "bsect0001", "type": "section", "style": {"base": {"columns": "2"}}, "children": [
            {"id": "bkid00001", "type": "paragraph", "text": "Left"},
            {"id": "bkid00002", "type": "paragraph", "text": "Right"},
        ]},
        {"id": "bcta00001", "type": "cta", "text": "Shop", "href": "/shop/"},
    ],
}  # fmt: skip


def plan(*ops):
    return {"summary": "s", "operations": list(ops), "warnings": [], "clarification": ""}


def ctx(level="page", target=None, properties=None, seed="t"):
    return contract.Context(scope={"level": level, **({"target": target} if target else {})},
                            properties=properties or {}, seed=seed)  # fmt: skip


def ids(doc):
    return [b["id"] for b in doc["blocks"]]


def test_a_plan_is_applied_in_order_with_new_ids_and_refs_never_claudes():
    ok = contract.check(plan(
        {"op": "insert_block", "block": {"type": "paragraph", "text": "New"}, "after": "bhead0001", "ref": "new1"},
        {"op": "set_style", "target": "new1", "breakpoint": "mobile_p", "property": "margin_top", "value": "8px"},
        {"op": "move_block", "target": "bcta00001", "before": "start"},
        {"op": "insert_block", "block": {"type": "paragraph", "text": "Middle"}, "parent": "bsect0001",
         "after": "bkid00001"},
        {"op": "set_style", "target": "bhead0001", "breakpoint": "base", "property": "hidden", "value": "true"},
        {"op": "set_page", "title": "  Coffee   beans "},
    ), DOC, ctx())  # fmt: skip
    assert not ok.problems, ok.problems
    doc = ok.document
    new = doc["blocks"][2]
    assert ids(doc)[:2] == ["bcta00001", "bhead0001"] and new["text"] == "New" and new["id"] not in ids(DOC)
    assert new["style"] == {"mobile_p": {"margin_top": "8px"}}, "new1 is the block the insert made"
    assert [c["text"] for c in doc["blocks"][4]["children"]] == ["Left", "Middle", "Right"]
    assert doc["blocks"][1]["style"] == {"base": {"hidden": True}} and doc["title"] == "Coffee beans"
    assert DOC["blocks"][0].get("style") is None, "the base document is never changed"
    again = contract.check(plan({"op": "insert_block", "block": {"type": "paragraph"}, "after": "end"}), DOC, ctx())
    same = contract.check(plan({"op": "insert_block", "block": {"type": "paragraph"}, "after": "end"}), DOC, ctx())
    assert again.document["blocks"][-1]["id"] == same.document["blocks"][-1]["id"], "the same plan, the same ids"

    changes = contract.diff(DOC, doc)
    kinds = {(c["kind"], c["block"]) for c in changes}
    assert ("moved", "bcta00001") in kinds and ("added", new["id"]) in kinds
    assert not {("moved", b) for b in ("bhead0001", "bpara0001", "bsect0001")} & kinds, "only the moved one moved"
    assert {"kind": "style", "block": "bhead0001", "type": "heading", "key": "base.hidden", "before": None,
            "after": "True"} in changes  # fmt: skip
    assert {"kind": "page", "block": None, "type": None, "key": "title", "before": "Coffee",
            "after": "Coffee beans"} in changes  # fmt: skip


@pytest.mark.parametrize("op", [
    {"op": "run_shell", "target": "bhead0001"},
    {"op": "set_fields", "target": "bnosuch01", "fields": {"text": "x"}},  # a made-up id
    {"op": "set_fields", "target": "new1", "fields": {"text": "x"}},  # a ref no operation gave
    {"op": "set_fields", "target": "bhead0001", "fields": {"href": "/x/"}},  # a heading has no link
    {"op": "set_fields", "target": "bcta00001", "fields": {"href": "https://elsewhere.example/"}},
    {"op": "set_fields", "target": "bhead0001", "fields": {"level": 1}},
    {"op": "set_style", "target": "bhead0001", "breakpoint": "base", "property": "color", "value": "red;}body{x"},
    {"op": "set_style", "target": "bhead0001", "breakpoint": "phone", "property": "color", "value": "#fff"},
    {"op": "set_style", "target": "bhead0001", "breakpoint": "base", "property": "columns", "value": "2"},
    {"op": "insert_block", "block": {"type": "section"}, "parent": "bsect0001", "after": "end"},
    {"op": "insert_block", "block": {"type": "script"}, "after": "end"},
    {"op": "insert_block", "block": {"type": "paragraph"}},  # where?
    {"op": "move_block", "target": "bsect0001", "parent": "bsect0001", "after": "end"},
])  # fmt: skip
def test_one_bad_operation_refuses_the_whole_plan(op):
    good = {"op": "set_fields", "target": "bhead0001", "fields": {"text": "Fine"}}
    out = contract.check(plan(good, op), DOC, ctx())
    assert out.problems and out.document is None and out.operations == [], op


def test_the_scope_is_never_widened():
    style = {"op": "set_style", "breakpoint": "base", "property": "margin_top", "value": "8px"}
    block = ctx("block", "bpara0001")
    assert not contract.check(plan({**style, "target": "bpara0001"}), DOC, block).problems
    for op in ({**style, "target": "bhead0001"}, {"op": "remove_block", "target": "bpara0001"},
               {"op": "insert_block", "block": {"type": "paragraph"}, "after": "bpara0001"},
               {"op": "set_page", "title": "X"}, {"op": "duplicate_block", "target": "bpara0001"}):  # fmt: skip
        out = contract.check(plan(op), DOC, block)
        assert out.problems and "outside" in out.problems[0] or "only" in out.problems[0], (op, out.problems)

    section = ctx("section", "bsect0001")
    for ok in ({**style, "target": "bsect0001"}, {**style, "target": "bkid00002"},
               {"op": "insert_block", "block": {"type": "quote"}, "parent": "bsect0001", "before": "start"},
               {"op": "move_block", "target": "bkid00002", "parent": "bsect0001", "before": "bkid00001"},
               {"op": "remove_block", "target": "bkid00001"}):  # fmt: skip
        assert not contract.check(plan(ok), DOC, section).problems, ok
    for bad in ({**style, "target": "bcta00001"}, {"op": "remove_block", "target": "bsect0001"},
                {"op": "move_block", "target": "bkid00001", "after": "bcta00001"},  # out of the section
                {"op": "insert_block", "block": {"type": "quote"}, "after": "end"}):  # fmt: skip
        assert contract.check(plan(bad), DOC, section).problems, bad


def test_an_instance_changes_only_in_what_its_component_leaves_open_and_formatting_is_said():
    doc = {**DOC, "blocks": [
        {**DOC["blocks"][1], "component": {"ref": "cnote0001", "version": 1}},
        {**DOC["blocks"][2], "component": {"ref": "cpair0001", "version": 1}},
        DOC["blocks"][3],
    ]}  # fmt: skip
    props = {"cnote0001": ["text"], "cpair0001": ["style"]}
    ok = contract.check(plan({"op": "set_fields", "target": "bpara0001", "fields": {"text": "Robusta"}}), doc,
                        ctx(properties=props))  # fmt: skip
    assert not ok.problems and "html" not in ok.document["blocks"][0], "plain text: the formatting goes"
    assert ok.document["blocks"][0]["component"] == {"ref": "cnote0001", "version": 1}, "still an instance"
    assert any("plain now" in n for n in ok.notes)
    for bad in ({"op": "set_style", "target": "bpara0001", "breakpoint": "base", "property": "color",
                 "value": "#000000"},  # style is the component's
                {"op": "set_fields", "target": "bkid00001", "fields": {"text": "x"}},  # its section's slot is closed
                {"op": "insert_block", "block": {"type": "quote"}, "parent": "bsect0001", "after": "end"}):  # fmt: skip
        out = contract.check(plan(bad), doc, ctx(properties=props))
        assert out.problems and "component's own" in out.problems[0], (bad, out.problems)
    opened = {"cnote0001": None, "cpair0001": None}  # everything open
    assert not contract.check(plan({"op": "set_fields", "target": "bkid00001", "fields": {"text": "x"}}), doc,
                              ctx(properties=opened)).problems  # fmt: skip


# --- runs --------------------------------------------------------------------------------------------------------
def url(site, what=""):
    return f"/api/sites/{site.pk}/visual-editor/{what}"


def opened(c, site):
    path = next(p for p in c.get(url(site)).json()["pages"] if p["page_type"] == "article")["path"]
    return path, c.get(url(site, f"page/?path={path}")).json()


def doc_of(page):
    return {k: page[k] for k in ("schema_version", "title", "description", "summary", "blocks")}


def ask(c, site, path, page, prompt, scope=None, doc=None, key=""):
    return c.post(url(site, f"assistant/?path={path}"), {"prompt": prompt, "scope": scope or {"level": "page"},
                                                          "document": doc or doc_of(page), "base": page["revision"],
                                                          "key": key}, format="json")  # fmt: skip


def test_a_request_on_a_block_is_proposed_kept_in_the_draft_and_saved_by_the_editor(ai_run, admin):
    site = ai_run.site
    c = api(admin)
    path, page = opened(c, site)
    para = next(b for b in page["blocks"] if b["type"] == "paragraph")
    unsaved = {**doc_of(page), "title": "Not saved yet"}  # asked on the editor's draft, as it is
    r = ask(c, site, path, page, "Give it some style", {"level": "block", "target": para["id"]}, doc=unsaved,
            key="k1")  # fmt: skip
    assert r.status_code == 202, r.json()
    run = c.get(url(site, f"assistant/{r.json()['id']}/")).json()
    assert run["status"] == "proposed", run
    assert run["scope"] == {"level": "block", "target": para["id"]} and run["proposed"]["title"] == "Not saved yet"
    mine = next(b for b in run["proposed"]["blocks"] if b["id"] == para["id"])
    assert mine["style"] == {"base": {"margin_top": "32px"}, "mobile_p": {"margin_top": "12px"}}
    assert {(x["kind"], x["key"]) for x in run["changes"]} == {("style", "base.margin_top"),
                                                               ("style", "mobile_p.margin_top")}  # fmt: skip
    assert not run["blockers"] and float(run["usd"]) >= 0
    asked = [x for x in FakeProvider.calls if x.kind == "visual_edit"][-1].prompt
    assert '"site_pages"' in asked and f'"path": "{path}"' in asked, "where a link inside the site may go"
    assert ask(c, site, path, page, "Give it some style", {"level": "block", "target": para["id"]}, doc=unsaved,
               key="k1").json()["id"] == run["id"], "the same key: the same run"  # fmt: skip
    assert c.get(url(site, f"page/?path={path}")).json()["revision"] == page["revision"], "nothing saved"

    kept = c.post(url(site, f"assistant/{run['id']}/keep/"), {}, format="json").json()
    assert kept["status"] == "applied" and kept["applied_by"] == admin.username
    assert AuditLog.objects.filter(details__action="visual_ai_kept", details__run=run["id"]).exists()
    assert c.post(url(site, f"assistant/{run['id']}/keep/"), {}, format="json").status_code == 400
    saved = c.put(url(site, f"page/?path={path}"), {"document": run["proposed"], "base": page["revision"]},
                  format="json")  # the editor's own save, as for any change  # fmt: skip
    assert saved.status_code == 200 and saved.json()["revision"] != page["revision"]

    # the Content editor's AI Editor neither lists nor applies it
    content = c.get(f"/api/sites/{site.pk}/ai-editor/?path={path}").json()
    assert all(x["id"] != run["id"] for x in content["runs"])
    assert c.post(f"/api/sites/{site.pk}/ai-editor/runs/{run['id']}/apply/", {}, format="json").status_code == 400


@pytest.mark.parametrize(("prompt", "status", "says"), [
    ("Change something outside", "failed", "outside the part of the page"),
    ("Do the unknown", "failed", "unknown operation"),
    ("Please ask me", "clarify", "Which block"),
])  # fmt: skip
def test_what_cannot_be_done_is_said_and_nothing_proposed(ai_run, admin, prompt, status, says):
    site = ai_run.site
    c = api(admin)
    path, page = opened(c, site)
    para = next(b for b in page["blocks"] if b["type"] == "paragraph")
    r = ask(c, site, path, page, prompt, {"level": "block", "target": para["id"]})
    run = c.get(url(site, f"assistant/{r.json()['id']}/")).json()
    assert run["status"] == status and says in run["error"] and run["proposed"] is None, run
    asked = [x for x in FakeProvider.calls if x.kind == "visual_edit"]
    assert len(asked) == (2 if status == "failed" else 1), "a refused plan gets one more try"


def test_a_proposal_that_changes_nothing_is_not_kept_and_requests_are_checked(ai_run, admin):
    site = ai_run.site
    c = api(admin)
    path, page = opened(c, site)
    para = next(b for b in page["blocks"] if b["type"] == "paragraph")
    run = c.get(
        url(
            site,
            f"assistant/{ask(c, site, path, page, 'The same', {'level': 'block', 'target': para['id']}).json()['id']}/",
        )
    ).json()  # noqa: E501
    assert run["status"] == "proposed" and any("changes nothing" in b for b in run["blockers"])
    assert c.post(url(site, f"assistant/{run['id']}/keep/"), {}, format="json").status_code == 400
    assert c.post(url(site, f"assistant/{run['id']}/discard/"), {}, format="json").json()["status"] == "discarded"

    for scope in ({"level": "section", "target": para["id"]}, {"level": "block", "target": "bnosuch01"},
                  {"level": "everything"}):  # fmt: skip
        assert ask(c, site, path, page, "Style it", scope).status_code == 400, scope
    assert ask(c, site, path, {**page, "revision": page["revision"] - 1}, "Style it").status_code == 400, "stale"
    assert ask(c, site, path, page, "  ").status_code == 400
    assert c.post(url(site, f"assistant/{run['id']}/nosuch/"), {}, format="json").status_code == 404

    regen = url(site, f"assistant/{run['id']}/regenerate/")
    body = {"document": doc_of(page), "base": page["revision"], "prompt": "Add a paragraph"}
    narrow = c.post(regen, body, format="json").json()  # the block's scope still: adding a block is outside it
    assert c.get(url(site, f"assistant/{narrow['id']}/")).json()["status"] == "failed"
    again = c.post(url(site, f"assistant/{narrow['id']}/regenerate/"), {**body, "scope": {"level": "page"}},
                   format="json")  # fmt: skip
    assert again.status_code == 202 and again.json()["regenerated_from"] == narrow["id"]
    added = c.get(url(site, f"assistant/{again.json()['id']}/")).json()
    assert added["status"] == "proposed" and any(x["kind"] == "added" for x in added["changes"])
    runs = c.get(url(site, f"assistant/?path={path}")).json()["runs"]
    assert [x["id"] for x in runs][:3] == [added["id"], narrow["id"], run["id"]]
    assert EditRun.objects.filter(engine="visual").count() == 3


def test_only_those_who_see_the_site(ai_run, operator):
    c = api(operator)
    site = ai_run.site
    assert c.get(url(site, "assistant/?path=/")).status_code == 404


def test_three_versions_side_by_side_each_its_direction_one_kept(ai_run, admin):
    site = ai_run.site
    c = api(admin)
    path, page = opened(c, site)
    para = next(b for b in page["blocks"] if b["type"] == "paragraph")
    body = {"prompt": "Give it some style", "scope": {"level": "block", "target": para["id"]},
            "document": doc_of(page), "base": page["revision"], "key": "three"}  # fmt: skip
    variants = url(site, f"assistant/variants/?path={path}")
    r = c.post(variants, body, format="json")
    assert r.status_code == 202, r.json()
    made = r.json()["runs"]
    assert [x["scope"]["variant"] for x in made] == [1, 2, 3] and {x["scope"]["group"] for x in made} == {"three"}
    prompts = [call.system + call.prompt for call in FakeProvider.calls if call.kind == "visual_edit"]
    assert any("version 2 of 3: Do what is asked more concisely" in p for p in prompts)
    assert [x["id"] for x in c.post(variants, body, format="json").json()["runs"]] == [x["id"] for x in made]
    assert c.post(variants, {**body, "scope": {"level": "page"}, "key": "p"}, format="json").status_code == 400

    runs = [c.get(url(site, f"assistant/{x['id']}/")).json() for x in made]
    assert all(x["status"] == "proposed" for x in runs), runs
    kept = c.post(url(site, f"assistant/{runs[1]['id']}/keep/"), {}, format="json").json()
    assert kept["status"] == "applied"
    after = [c.get(url(site, f"assistant/{x['id']}/")).json()["status"] for x in made]
    assert after == ["discarded", "applied", "discarded"], "the other versions go"
