"""A request for several pages (aieditor.EditBatch through the Visual Editor's assistant): its cost said first and
held to the month's budget, a run per named page planned on its own, nothing applied until the operator applies a
page or all of them, each as that page's next revision; a page changed since is never written over."""

from decimal import Decimal

import pytest

from apps.aieditor.models import EditBatch, EditRun
from apps.aigen.providers import FakeProvider, ProviderError
from apps.core.models import AuditLog

from . import test_cms as cms

pytestmark = pytest.mark.django_db
admin, operator, ai_run = cms.admin, cms.operator, cms.ai_run
api = cms.api


@pytest.fixture(autouse=True)
def fake_claude(settings):
    settings.AIGEN_PROVIDER = "fake"
    FakeProvider.reset()
    yield
    FakeProvider.reset()


def url(site, what=""):
    return f"/api/sites/{site.pk}/visual-editor/{what}"


def articles(c, site, n=3):
    return [p["path"] for p in c.get(url(site)).json()["pages"] if p["page_type"] == "article"][:n]


def test_a_request_for_three_pages_is_estimated_planned_page_by_page_and_applied(ai_run, admin):
    site = ai_run.site
    c = api(admin)
    paths = articles(c, site)
    revisions = {p: c.get(url(site, f"page/?path={p}")).json()["revision"] for p in paths}

    est = c.post(url(site, "assistant/batches/estimate/"), {"paths": paths}, format="json").json()
    assert [r["path"] for r in est["pages"]] == paths and Decimal(est["usd_max"]) >= Decimal(est["usd"]) > 0

    r = c.post(url(site, "assistant/batches/"), {"paths": [*paths, paths[0]], "prompt": "Give it some style",
                                                  "key": "b1"}, format="json")  # fmt: skip
    assert r.status_code == 202, r.json()
    batch = r.json()
    assert batch["paths"] == paths, "each page once, in the operator's order"
    assert batch["done"] and batch["counts"] == {"proposed": 3}
    assert len([x for x in FakeProvider.calls if x.kind == "visual_edit"]) == 3, "a plan per page"
    assert all(run["scope"] == {"level": "page"} and run["changes"] for run in batch["runs"])
    again = c.post(url(site, "assistant/batches/"), {"paths": paths, "prompt": "Give it some style", "key": "b1"},
                   format="json").json()  # fmt: skip
    assert again["id"] == batch["id"], "the same key: the same batch"
    assert {p: c.get(url(site, f"page/?path={p}")).json()["revision"] for p in paths} == revisions, "nothing saved"

    # one page changed meanwhile: its proposal is stale, the others are applied
    first = batch["runs"][0]
    assert c.post(url(site, f"assistant/{first['id']}/keep/"), {}, format="json").status_code == 400, \
        "a batch's proposal is applied with the batch"  # fmt: skip
    doc = c.get(url(site, f"page/?path={paths[0]}")).json()
    c.put(url(site, f"page/?path={paths[0]}"), {"document": {**doc, "title": "Changed by hand"},
                                                 "base": doc["revision"]}, format="json")  # fmt: skip
    applied = c.post(url(site, f"assistant/batches/{batch['id']}/apply/"), {}, format="json").json()
    results = {x["path"]: x["result"] for x in applied["results"]}
    assert results == {paths[0]: "stale", paths[1]: "applied", paths[2]: "applied"}
    for p in paths[1:]:
        saved = c.get(url(site, f"page/?path={p}")).json()
        assert saved["revision"] != revisions[p] and any(b.get("style") for b in saved["blocks"])
    assert c.get(url(site, f"page/?path={paths[0]}")).json()["title"] == "Changed by hand", "never written over"
    assert applied["batch"]["counts"] == {"stale": 1, "applied": 2}
    assert AuditLog.objects.filter(details__action="visual_ai_batch_applied").exists()
    assert c.post(url(site, f"assistant/batches/{batch['id']}/apply/"), {}, format="json").json()["results"][1][
        "result"] == "skipped", "applied once"  # fmt: skip


def test_a_page_that_fails_does_not_stop_the_others_and_open_proposals_are_discarded(ai_run, admin):
    site = ai_run.site
    c = api(admin)
    paths = articles(c, site, 2)
    batch = c.post(url(site, "assistant/batches/"), {"paths": paths, "prompt": "Please ask me"},
                   format="json").json()  # fmt: skip
    assert batch["counts"] == {"clarify": 2}
    out = c.post(url(site, f"assistant/batches/{batch['id']}/discard/"), {}, format="json").json()
    assert out["counts"] == {"discarded": 2}

    FakeProvider.script = [ProviderError("refused", transient=False)]  # the first page's plan fails, not the next
    batch = c.post(url(site, "assistant/batches/"), {"paths": paths, "prompt": "Give it some style"},
                   format="json")  # fmt: skip
    statuses = sorted(r["status"] for r in batch.json()["runs"]) if batch.status_code == 202 else []
    assert statuses == ["failed", "proposed"], batch.json()


def test_a_batch_is_held_to_the_budget_and_to_the_pages_named(ai_run, admin, monkeypatch):
    from apps.visualeditor.assistant import batch as batches

    site = ai_run.site
    c = api(admin)
    paths = articles(c, site, 2)
    for bad in ([], "x", ["/nosuch/"], [f"/p{i}/" for i in range(batches.MAX_PAGES + 1)]):
        assert c.post(url(site, "assistant/batches/estimate/"), {"paths": bad}, format="json").status_code == 400, bad
    assert c.post(url(site, "assistant/batches/"), {"paths": paths, "prompt": ""}, format="json").status_code == 400
    monkeypatch.setattr(batches, "claude_quota", lambda: Decimal("0.0001"))
    monkeypatch.setattr(batches, "claude_month_spend", lambda: Decimal("0"))
    r = c.post(url(site, "assistant/batches/"), {"paths": paths, "prompt": "Give it some style"}, format="json")
    assert r.status_code == 400 and "budget" in str(r.json())
    assert not EditBatch.objects.exists() and not EditRun.objects.filter(engine="visual").exists()


def test_only_those_who_see_the_site(ai_run, operator):
    c = api(operator)
    assert c.post(url(ai_run.site, "assistant/batches/estimate/"), {"paths": ["/"]}, format="json").status_code == 404
