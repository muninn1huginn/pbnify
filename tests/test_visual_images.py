"""Images in the page's flow (the Visual Editor's image blocks): one of the site's library, its rights and alt text
checked with the page's other images, built as the site's own figure, kept by the Content editor, never chosen or
replaced by an AI."""

import re

import pytest

from apps.aieditor import checks
from apps.aigen import media
from apps.core.models import Job
from apps.visualeditor.assistant import contract

from . import test_aigen
from . import test_cms as cms

pytestmark = pytest.mark.django_db
admin, ai_run = cms.admin, cms.ai_run
api = cms.api


def url(site, what=""):
    return f"/api/sites/{site.pk}/visual-editor/{what}"


def library(site, user, *, approved=True, name="a.jpg"):
    asset = media.ingest(site, test_aigen._jpeg(), name, user, source_kind="upload", license="own")
    if approved:
        media.review(asset, user, approve=True)
    asset.refresh_from_db()
    return asset


def article(c, site):
    path = next(p for p in c.get(url(site)).json()["pages"] if p["page_type"] == "article")["path"]
    return path, c.get(url(site, f"page/?path={path}")).json()


def save(c, site, path, doc, blocks):
    return c.put(url(site, f"page/?path={path}"), {"document": {**doc, "blocks": blocks}, "base": doc["revision"]},
                 format="json")  # fmt: skip


def publish(c, site):
    return c.post(f"/api/sites/{site.pk}/content/publish/", {}, format="json")


def test_an_image_block_is_shown_on_the_canvas_and_built_as_the_sites_figure(ai_run, admin, settings, make_site):
    site = ai_run.site
    c = api(admin)
    photo = library(site, admin)
    path, doc = article(c, site)
    image = {"id": "bimg00001", "type": "image", "asset": photo.pk, "alt": "A comb", "caption": "Our comb"}
    for bad in ({**image, "asset": 0}, {**image, "asset": "x"}, {**image, "text": "x"},
                {"id": "bpar00009", "type": "paragraph", "text": "x", "asset": photo.pk}):  # fmt: skip
        assert save(c, site, path, doc, [*doc["blocks"], bad]).status_code == 400, bad
    theirs = library(make_site("other.test"), admin, name="b.jpg")
    r = save(c, site, path, doc, [*doc["blocks"], {**image, "asset": theirs.pk}])
    assert r.status_code == 400 and "not in this site's library" in str(r.json())
    shown = c.post(url(site, "render/"), {"blocks": [{**image, "asset": theirs.pk}]}, format="json").json()
    assert "<img" not in shown["blocks"]["bimg00001"], "another site's library is never shown"

    live = c.post(url(site, "render/"), {"blocks": [image]}, format="json").json()
    assert f'src="/api/ai-generator/media/{photo.pk}/file/"' in live["blocks"]["bimg00001"], "the library's file"
    assert 'alt="A comb"' in live["blocks"]["bimg00001"]
    assert "<figcaption>Our comb</figcaption>" in live["blocks"]["bimg00001"]
    saved = save(c, site, path, doc, [*doc["blocks"], image])
    assert saved.status_code == 200, saved.json()
    used = {a["id"]: a for a in c.get(url(site, "assets/")).json()["assets"]}
    assert used[photo.pk]["used_on"] == [path]

    r = publish(c, site)
    assert r.status_code == 200, r.json()
    assert Job.objects.get(pk=r.json()["job"]).status == Job.Status.SUCCEEDED
    site.refresh_from_db()
    built = cms.node_file(settings, site, path.strip("/") + "/index.html")
    src = re.search(r'<figure><img src="(/media/[0-9a-f]{16}\.jpg)" alt="A comb"', built)
    assert src and "<figcaption>Our comb</figcaption>" in built, "the site's own copy, as its other images"
    copied = settings.LOCAL_DEPLOY_ROOT / site.server.name / "sites" / site.domain.name / "current" / src.group(1)[1:]
    assert copied.read_bytes() == (media.media_root() / photo.path).read_bytes()


def test_an_image_without_its_rights_or_alt_text_does_not_reach_a_release(ai_run, admin):
    site = ai_run.site
    c = api(admin)
    pending = library(site, admin, approved=False)
    assert publish(c, site).status_code == 200  # the page is live: its next revision is what a release needs
    path, doc = article(c, site)
    doc = save(c, site, path, doc, [*doc["blocks"], {"id": "bimg00001", "type": "image", "asset": pending.pk,
                                                     "alt": "A comb", "caption": ""}]).json()  # fmt: skip

    def blockers():
        page = c.get(cms.page_url(site, path)).json()
        return " ".join(page["notes"])

    assert publish(c, site).status_code == 400 and "rights not confirmed" in blockers(), "QA says why"
    media.review(pending, admin, approve=True)
    doc = save(c, site, path, doc, [{**b, "alt": ""} if b["id"] == "bimg00001" else b for b in doc["blocks"]]).json()
    assert publish(c, site).status_code == 400 and "alt text is required" in blockers()
    save(c, site, path, doc, [{**b, "alt": "A comb"} if b["id"] == "bimg00001" else b for b in doc["blocks"]])
    assert publish(c, site).status_code == 200, "its rights confirmed, its alt text given: it is published"


def test_the_content_editor_keeps_an_image_block(ai_run, admin):
    site = ai_run.site
    c = api(admin)
    photo = library(site, admin)
    path, doc = article(c, site)
    image = {"id": "bimg00001", "type": "image", "asset": photo.pk, "alt": "A comb", "caption": "Our comb",
             "style": {"base": {"margin_top": "24px"}}}  # fmt: skip
    save(c, site, path, doc, [*doc["blocks"], image])
    page = c.get(cms.page_url(site, path)).json()
    assert f'data-asset="{photo.pk}"' in page["document"]["body"]
    body = page["document"]["body"].replace("</h2>", " (edited)</h2>", 1)
    r = c.put(cms.page_url(site, path), {"document": {**page["document"], "body": body},
                                         "base": page["revision"]["id"]}, format="json")  # fmt: skip
    assert r.status_code == 200, r.json()
    kept = next(b for b in c.get(url(site, f"page/?path={path}")).json()["blocks"] if b["type"] == "image")
    keys = ("id", "asset", "alt", "caption", "style")
    assert {k: kept[k] for k in keys} == {k: image[k] for k in keys}, "its asset, words and style: all kept"


def test_no_ai_chooses_or_replaces_an_image():
    figure = '<figure data-block="image" data-asset="{}" data-alt="x"><img src="/x" alt="x"></figure>'
    base = {"title": "T", "description": "D", "body": "<p>One.</p>" + figure.format(1)}
    for body, level in (("<p>One.</p>" + figure.format(2), "blocker"),  # replaced
                        ("<p>One.</p>" + figure.format(1) + figure.format(1), "blocker"),  # added
                        ("<p>One.</p>", "warning")):  # taken out  # fmt: skip
        _, rows = checks.gate(base, {**base, "body": body}, normalize=lambda d: d, prompt="", ai_warnings=[])
        assert any(r["level"] == level and "image" in r["message"] for r in rows), (body, rows)

    doc = {"schema_version": 1, "title": "T", "description": "", "summary": "",
           "blocks": [{"id": "bimg00001", "type": "image", "asset": 1, "alt": "", "caption": ""}]}  # fmt: skip
    ctx = contract.Context(scope={"level": "page"}, properties={}, seed="s")

    def plan(*ops):
        return {"summary": "", "operations": list(ops), "warnings": [], "clarification": ""}

    ok = contract.check(plan({"op": "set_fields", "target": "bimg00001", "fields": {"alt": "A comb"}}), doc, ctx)
    assert not ok.problems and ok.document["blocks"][0]["alt"] == "A comb", "its words may be improved"
    for bad in ({"op": "set_fields", "target": "bimg00001", "fields": {"asset": 2}},
                {"op": "insert_block", "block": {"type": "image"}, "after": "end"}):  # fmt: skip
        assert contract.check(plan(bad), doc, ctx).problems, bad


def test_an_image_goes_from_the_library_only_when_nothing_shows_it(ai_run, admin, settings, make_site):
    site = ai_run.site
    c = api(admin)
    photo = library(site, admin)
    twin = library(make_site("twin.test"), admin, name="same.jpg")  # the same bytes: one file for both
    path, doc = article(c, site)
    image = {"id": "bimg00007", "type": "image", "asset": photo.pk, "alt": "A comb", "caption": ""}
    doc = save(c, site, path, doc, [*doc["blocks"], image]).json()
    detail = f"/api/ai-generator/media/{photo.pk}/"
    assert c.get(detail).json()["uses"] == [f"page {path}"]
    r = c.delete(detail)
    assert r.status_code == 400 and path in r.json()["detail"]

    doc = save(c, site, path, doc, [b for b in doc["blocks"] if b["id"] != "bimg00007"]).json()
    assert c.get(detail).json()["uses"] == []
    assert c.delete(detail).status_code == 204
    assert not media.MediaAsset.objects.filter(pk=photo.pk).exists()
    assert media.MediaAsset.objects.filter(pk=twin.pk).exists()
    from pathlib import Path

    assert Path(twin.path).is_file(), "the file another entry shares stays"
    assert c.delete(f"/api/ai-generator/media/{twin.pk}/").status_code == 204
    assert not Path(twin.path).exists()
