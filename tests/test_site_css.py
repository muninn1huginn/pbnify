"""A restored or migrated site's own CSS (apps.cms.sitecss): checked against its allowlist, a draft shown in the
Content preview, published into every page of every build after the page's own styles; the archive never written,
nothing loaded from anywhere."""

import re

import pytest

from apps.cms import sitecss
from apps.cms.models import SiteStylesheet
from apps.core.models import Job

from . import test_cms as cms

pytestmark = pytest.mark.django_db
admin, operator, restored, ai_run = cms.admin, cms.operator, cms.restored, cms.ai_run
api = cms.api

GOOD = """/* the old site, readable */
body { font-family: Georgia, "Times New Roman", serif; line-height: 1.6; max-width: 46rem; margin: 0 auto }
font[size="2"], td > font { font-size: 1rem !important }
a:hover { color: rgb(180, 40, 40) }
@media (max-width: 600px) { body { padding: 0 12px } table { width: 100% } }
"""


def url(site, what=""):
    return f"/api/sites/{site.pk}/content/css/{what}"


def test_only_presentational_css_is_kept():
    css, problems = sitecss.check(GOOD)
    assert not problems, problems
    assert 'body{font-family:Georgia, "Times New Roman", serif;line-height:1.6;max-width:46rem;margin:0 auto}' in css
    assert "@media (max-width: 600px){\nbody{padding:0 12px}\ntable{width:100%}\n}" in css
    assert "/*" not in css
    for bad in ("body{background:url(https://x.example/a.png)}", "@import 'x.css';", "body{content:'x'}",
                "body{behavior:url(x.htc)}", "body{width:expression(alert(1))}", "a{color:red}}",
                "a{color:red", "@font-face{font-family:x}", "body{color:\\72 ed}", "</style><script>",
                "@media screen{@media print{a{color:red}}}", "a{b{color:red}}", "body{background:image-set(x 1x)}",
                "x" * (sitecss.CSS_MAX + 1)):  # fmt: skip
        assert sitecss.check(bad)[1], bad


def test_a_link_goes_after_the_pages_own_styles():
    page = "<html><head><link rel=stylesheet href=a.css></head><body>x</body></html>"
    linked = sitecss.with_link(page, '<link rel="stylesheet" href="/site.css?v=1">')
    assert linked.index("a.css") < linked.index("/site.css") < linked.index("</head>")
    assert "<body" in sitecss.with_link("<body>x</body>", "<style></style>")
    assert sitecss.with_link("just text", "<style></style>") == "just text"


def test_draft_preview_publish_and_every_page_carries_it(restored, operator, admin, settings, client):
    cms.launch(restored)
    c = api(operator)
    state = c.get(url(restored)).json()
    assert state["status"] == "none" and state["css"] == ""
    bad = c.put(url(restored), {"css": "body{background:url(x.png)}", "base": None}, format="json")
    assert bad.status_code == 400 and "url" in str(bad.json())
    saved = c.put(url(restored), {"css": GOOD, "base": None}, format="json")
    assert saved.status_code == 200, saved.json()
    state = saved.json()
    assert state["status"] == "draft" and len(state["revisions"]) == 1
    same = c.put(url(restored), {"css": GOOD, "base": state["revision"]}, format="json").json()
    assert len(same["revisions"]) == 1, "saving what is saved makes no revision"
    assert c.put(url(restored), {"css": GOOD + "p{color:#000}", "base": None}, format="json").status_code == 400

    # the preview shows the draft; the live site and the archive do not change
    preview = client.get(c.post(f"/api/sites/{restored.pk}/content/preview/").json()["url"]).content.decode()
    assert "<style>\nbody{font-family:Georgia" in preview
    live = cms.node_file(settings, restored)
    assert "line-height:1.6" not in live and not list(restored.wayback_plan.output_path.glob("*.css"))[1:]

    # operators save, admins publish: every page links the file, after its own styles
    assert c.post(url(restored, "publish/")).status_code == 403
    r = api(admin).post(url(restored, "publish/")).json()
    assert r["status"] == "published" and Job.objects.get(pk=r["job"]).status == Job.Status.SUCCEEDED
    for rel in ("index.html", "about/index.html"):
        page = cms.node_file(settings, restored, rel)
        link = re.search(r'<link rel="stylesheet" href="/([a-z0-9-]+\.css)\?v=([0-9a-f]{8})">\n</head>', page)
        assert link, page[-400:]
    name = link.group(1)
    assert name in sitecss.NAMES and name != "style.css", "never the site's own file"
    assert cms.node_file(settings, restored, name).startswith("body{font-family:Georgia")
    assert cms.node_file(settings, restored, "style.css") == "body{color:#222}"
    assert "font-family" not in (restored.wayback_plan.output_path / "index.html").read_text()

    # an old revision back: a new draft, published like any
    first = r["revisions"][0]["id"]
    c.put(url(restored), {"css": "body{color:#111}", "base": r["revision"]}, format="json")
    back = c.post(url(restored, "restore/"), {"revision": first}, format="json").json()
    assert back["css"].startswith("body{font-family") and back["status"] == "draft"
    assert SiteStylesheet.objects.get(site=restored).published_revision_id == first


def test_an_ai_site_has_its_design_not_this(ai_run, admin):
    r = api(admin).get(url(ai_run.site))
    assert r.status_code == 400 and "design" in r.json()["detail"]


@pytest.fixture
def fake_claude(settings):
    from apps.aigen.providers import FakeProvider

    settings.AIGEN_PROVIDER = "fake"
    FakeProvider.reset()
    yield FakeProvider
    FakeProvider.reset()


def test_the_ai_editor_proposes_the_css_and_its_draft_is_the_operators_to_keep(restored, operator, fake_claude):
    c = api(operator)
    c.put(url(restored), {"css": "a{color:#003366}", "base": None}, format="json")
    r = c.post(url(restored, "ai/"), {"prompt": "Make the text easier to read", "key": "css1"}, format="json")
    assert r.status_code == 202, r.json()
    run = c.get(url(restored, f"ai/{r.json()['id']}/")).json()
    assert run["status"] == "proposed", run
    assert "+body{line-height:1.6;max-width:46rem;margin:0 auto}" in run["changes"][0]["diff"]
    assert run["proposed"]["css"].startswith("a{color:#003366}")
    asked = [x for x in fake_claude.calls if x.kind == "site_css_edit"][0]
    assert "a{color:#003366}" in asked.prompt and "glow.test" in asked.prompt and "<main" in asked.prompt
    assert c.get(url(restored)).json()["css"] == "a{color:#003366}\n", "nothing changed until applied"

    state = c.post(url(restored, f"ai/{run['id']}/apply/")).json()
    assert state["status"] == "draft" and "line-height:1.6" in state["css"]
    assert state["revisions"][0]["note"].startswith("AI: Make the text")
    assert c.get(url(restored, f"ai/{run['id']}/")).json()["status"] == "applied"

    # a stylesheet the check refuses twice: failed, nothing kept; asked on an older CSS: stale
    bad = c.post(url(restored, "ai/"), {"prompt": "A url background", "key": "css2"}, format="json").json()
    bad = c.get(url(restored, f"ai/{bad['id']}/")).json()
    assert bad["status"] == "failed" and "url" in bad["error"]
    old = c.post(url(restored, "ai/"), {"prompt": "Readable", "key": "css3"}, format="json").json()
    c.put(url(restored), {"css": "p{margin:0}", "base": state["revision"]}, format="json")
    r = c.post(url(restored, f"ai/{old['id']}/apply/"))
    assert r.status_code == 400 and "ask again" in r.json()["detail"]
