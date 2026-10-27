"""The Visual Editor's workspace: a block's own name in the Navigator (kept, checked, never on the page) and the ready
sections of Add (each a section that passes every check as it is inserted)."""

import itertools

import pytest
from django.core.exceptions import ValidationError

from apps.aigen.validation import check_content
from apps.cms.blocks import carry_visual, from_html, to_html
from apps.visualeditor import components, document

from . import test_cms as cms

pytestmark = pytest.mark.django_db
admin, ai_run = cms.admin, cms.ai_run
api = cms.api


_N = itertools.count()


def _with_ids(block):
    block = {**block, "id": f"bpre{next(_N):05d}"}
    if "children" in block:
        block["children"] = [_with_ids(c) for c in block["children"]]
    return block


@pytest.mark.parametrize("key", list(document.PRESETS))
def test_every_ready_section_passes_the_checks_as_inserted(key):
    block = _with_ids(document.PRESETS[key][1])
    assert document.checked_blocks([block])[0] == block
    assert not check_content({"title": "T", "blocks": [block]})
    assert block["type"] == "section" and not any(c["type"] == "image" for c in block["children"])


def test_a_name_is_checked_and_kept_by_the_editors_but_not_a_components_override():
    para = {"id": "bname0001", "type": "paragraph", "text": "x", "name": "Intro"}
    assert document.checked_blocks([para])[0]["name"] == "Intro"
    assert document.checked_blocks([{**para, "name": ""}])[0].get("name") is None, "empty: no name"
    for bad in ("x" * 61, "two\nlines", 5):
        with pytest.raises(ValidationError):
            document.checked_blocks([{**para, "name": bad}])
    card = {"id": "bname0002", "type": "card", "heading": "H", "text": "", "href": "", "link_text": "", "name": "Offer"}
    assert document.checked_blocks([card])[0]["name"] == "Offer"
    assert check_content({"title": "T", "blocks": [para, card]}) == []
    # the Content editor's HTML has no name: it is carried back as an id and a style are
    plain = from_html(to_html([para, card]))
    assert [b.get("name") for b in carry_visual([para, card], plain)] == ["Intro", "Offer"]
    assert components.overrides({**para, "name": "Mine"}, {k: v for k, v in para.items() if k != "id"}) == []


def test_a_name_is_never_on_the_page(ai_run, admin, settings):
    site = ai_run.site
    c = api(admin)
    url = f"/api/sites/{site.pk}/visual-editor/"
    path = next(p for p in c.get(url).json()["pages"] if p["page_type"] == "article")["path"]
    doc = c.get(f"{url}page/?path={path}").json()
    blocks = [{**doc["blocks"][0], "name": "Zzqx lead"}, *doc["blocks"][1:]]
    r = c.put(f"{url}page/?path={path}", {"document": {**doc, "blocks": blocks}, "base": doc["revision"]},
              format="json")  # fmt: skip
    assert r.status_code == 200, r.json()
    assert r.json()["blocks"][0]["name"] == "Zzqx lead"
    live = c.post(f"{url}render/", {"blocks": blocks}, format="json").json()["blocks"]
    assert "Zzqx" not in str(live)
    assert c.get(url).json()["schema"]["presets"][0]["key"] == "hero"


def test_an_older_documents_schema_is_migrated_on_save(monkeypatch):
    current = {"title": "T", "description": "", "summary": "", "blocks": [{"id": "bold00001", "type": "paragraph",
                                                                           "text": "x"}]}  # fmt: skip
    assert document.content_of({}, {**current, "schema_version": 1})["blocks"][0]["text"] == "x"
    for bad in (None, 0, 2, "1", True):
        with pytest.raises(ValidationError):
            document.upgrade({**current, "schema_version": bad})
    # a version 2 whose migration fills a field: a version 1 document is saved through it
    monkeypatch.setattr(document, "SCHEMA_VERSION", 2)
    monkeypatch.setattr(document, "MIGRATIONS", {1: lambda d: {**d, "summary": d["summary"] or "migrated"}})
    assert document.upgrade({**current, "schema_version": 1}) == {**current, "summary": "migrated", "schema_version": 2}
    monkeypatch.setattr(document, "MIGRATIONS", {})
    with pytest.raises(ValidationError, match="reload"):
        document.upgrade({**current, "schema_version": 1})
