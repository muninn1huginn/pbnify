"""Internal Linking Engine: the release read, the graph, proposals without AI, links put into the text safely,
revisions, dry runs, rollback, runs again without duplicates, concurrent saves, publishing, and no AI call."""

import re
from decimal import Decimal

import pytest
from django.contrib.auth.models import User
from django.db.models import F
from django.test import Client
from rest_framework.test import APIClient

from apps.cms.models import ContentPage
from apps.core.jobs import create_job, run_job
from apps.core.models import Job
from apps.domains.models import Domain
from apps.interlinking import crawl, engine, graph, insert, services
from apps.interlinking.index import Index
from apps.interlinking.models import InterlinkSettings, LinkEdge, LinkPage, LinkRun, LinkSuggestion
from apps.projects.models import Project
from apps.sites.models import Site
from apps.wayback.models import WaybackSnapshotPlan

pytestmark = pytest.mark.django_db
S = LinkSuggestion.Status


def page(title, h1, body, nav=True, lang="en"):
    menu = '<nav><a href="/">Home</a> <a href="/serums/">Serums</a> <a href="/about/">About</a></nav>' if nav else ""
    return (
        f"<!DOCTYPE html><html lang='{lang}'><head><meta charset='utf-8'><title>{title}</title>"
        f"<link rel='stylesheet' href='/style.css'></head><body><header>{menu}</header>"
        f"<main id='content'><h1>{h1}</h1>\n{body}\n</main><footer><p>&copy; Glow</p></footer></body></html>"
    )


HOME = page(
    "Glow | Skin care notes",
    "Glow skin care notes",
    """<p>We test serums and creams for every skin type.</p>
<p>Start with our <a href="/serums/">serum guide</a>.</p>""",
)
# what an older release still links to: the platform's build refuses these, the scan must still see them
STALE = '<p>Read <a href="/missing/">old notes</a>.</p>\n<p>Old <a href="/old-serums/">serum list</a> moved.</p>'

SERUMS = page(
    "Vitamin C Serum Guide | Glow",
    "Vitamin C serum",
    """<p>A vitamin C serum brightens dull skin.</p>
<h2>How to apply vitamin C serum</h2><p>Apply the vitamin C serum in the morning on clean skin.</p>
<p>Read the <a href="/blog/hydration/">hydration guide</a> next.</p>""",
)
CREAM = page(
    "Night Cream for Dry Skin | Glow",
    "Night cream for dry skin",
    """<p>A night cream for dry skin repairs
the barrier while you sleep.</p><h2>Choosing a night cream</h2><p>Pick a rich night cream with ceramides.</p>""",
)
HYDRATION = page(
    "Hydration guide | Glow",
    "Hydration for dry skin",
    """<p>Dry skin needs water and lipids.</p>
<p>At night, a rich night cream for dry skin locks in water after cleansing.</p>
<script>var s = "night cream for dry skin";</script>
<p><code>night cream for dry skin</code> is how shops label it.</p>
<p>In the morning, use a vitamin C serum before sunscreen.</p>""",
)
ABOUT = page("About | Glow", "About Glow", "<p>We are a small team of editors.</p>")


def api(user):
    c = APIClient()
    c.force_authenticate(user)
    return c


@pytest.fixture
def admin():
    return User.objects.create_superuser("root", password="x")


@pytest.fixture
def operator(admin):
    return User.objects.create_user("olga", password="x", is_staff=True)


def launch(site):
    job = create_job("launch_site", site)
    assert run_job(job.pk).status == Job.Status.SUCCEEDED, Job.objects.get(pk=job.pk).error
    site.refresh_from_db()


@pytest.fixture
def restored(settings, tmp_path, fakes, operator):
    """A restored, launched site in Olga's project: an orphan page, a broken link, a redirect."""
    settings.WAYBACK_ROOT = tmp_path / "wayback"
    project = Project.objects.create(name="Olga's", owner=operator)
    domain = Domain.objects.create(name="glow.test", registrar=fakes["registrar"], source=Domain.Source.OWNED,
                                   project=project)  # fmt: skip
    site = Site.objects.create(domain=domain, kind=Site.Kind.WAYBACK)
    plan = WaybackSnapshotPlan.objects.create(site=site, source_host="glow.test", output_dir="restored",
                                              review_status=WaybackSnapshotPlan.Review.PASSED)  # fmt: skip
    out = plan.output_path
    for rel, text in {"index.html": HOME, "serums/index.html": SERUMS, "night-cream/index.html": CREAM,
                      "blog/hydration/index.html": HYDRATION, "about/index.html": ABOUT}.items():  # fmt: skip
        (out / rel).parent.mkdir(parents=True, exist_ok=True)
        (out / rel).write_text(text)
    (out / "style.css").write_text("body{color:#222}")
    (out / "robots.txt").write_text("User-agent: *\n")
    launch(site)
    from django.conf import settings as conf

    live_home = conf.BUILD_ROOT / "glow.test" / site.current_release / "index.html"
    live_home.write_text(live_home.read_text().replace("</main>", STALE + "</main>"))
    from apps.redirects.models import RedirectRule

    live = {"path": "/old-serums/", "query": "", "match": "exact", "destination": "/serums/", "policy": "preserve",
            "status": 301}  # fmt: skip
    RedirectRule.objects.create(site=site, source_path="/old-serums/", destination_url="/serums/", live=live,
                                state="active")  # fmt: skip
    return site


def run(site, kind, user, **kw):
    r = services.start(site, kind, user, **kw)
    r.refresh_from_db()
    assert r.status == LinkRun.Status.DONE, (r.error, Job.objects.get(pk=r.job_id).error)
    return r


def body_of(site, path):
    page = ContentPage.objects.filter(site=site, path=path).first()
    return page.current_revision.document["body"] if page and page.current_revision else None


# --- URLs and the sitemap ----------------------------------------------------------------------------------------


@pytest.mark.parametrize("href,expected", [
    ("/serums/", ("/serums/", "")),
    ("serums/", ("/blog/serums/", "")),
    ("../about/", ("/about/", "")),
    ("https://glow.test/a/#top", ("/a/", "")),
    ("http://www.glow.test/a/?utm_source=x&page=2&gclid=1", ("/a/", "page=2")),
    ("//glow.test/a/?b=2&a=1", ("/a/", "a=1&b=2")),
    ("/caf%C3%A9/", ("/café/", "")),
])  # fmt: skip
def test_hrefs_are_normalised_to_the_sites_paths(href, expected):
    got = crawl.normalize(href, "/blog/", "glow.test", ["utm_", "gclid"])
    assert (got.path, got.query) == expected and not got.external


@pytest.mark.parametrize("href", ["#top", "mailto:a@b.c", "javascript:alert(1)", "tel:1", "data:text/html,x", ""])
def test_what_is_not_a_page_address_is_no_link(href):
    assert crawl.normalize(href, "/", "glow.test") is None


def test_another_host_is_external_and_never_read():
    assert crawl.normalize("https://evil.test/glow.test/", "/", "glow.test").external
    assert crawl.normalize("https://glow.test.evil.test/", "/", "glow.test").external


def test_sitemaps_of_every_shape(tmp_path):
    (tmp_path / "robots.txt").write_text(
        "Sitemap: https://glow.test/sitemap_index.xml\nSitemap: https://x.test/s.xml\n"
    )
    (tmp_path / "sitemap_index.xml").write_text(
        '<?xml version="1.0"?><sitemapindex xmlns="http://www.sitemaps.org/schemas/sitemap/0.9">'
        "<sitemap><loc>https://glow.test/pages.xml</loc></sitemap>"
        "<sitemap><loc>https://other.test/evil.xml</loc></sitemap></sitemapindex>")  # fmt: skip
    (tmp_path / "pages.xml").write_text(
        '<urlset xmlns="http://www.sitemaps.org/schemas/sitemap/0.9"><url><loc>https://glow.test/</loc></url>'
        "<url><loc> https://www.glow.test/a/ </loc></url><url><loc>/b.html</loc></url>"
        "<url><loc>https://other.test/c/</loc></url></urlset>")  # fmt: skip
    assert crawl.sitemap_paths(tmp_path, "glow.test") == {"/", "/a/", "/b.html"}
    (tmp_path / "robots.txt").write_text("")
    (tmp_path / "sitemap.xml").write_text("<!DOCTYPE x [<!ENTITY a 'b'>]><urlset><url><loc>&a;</loc></url></urlset>")
    assert crawl.sitemap_paths(tmp_path, "glow.test") == set(), "entities are refused (defusedxml)"


# --- inserting a link ------------------------------------------------------------------------------------------


def stems(text, lang="en"):
    from apps.seo.text import stem, words

    return [stem(w, lang) for w in words(text)]


def test_a_link_goes_only_around_words_of_the_text():
    body = ('<p class="x">Use <a href="/a/">night cream</a> daily.</p>\n<script>night cream</script>'
            "<pre>night cream</pre><h2>Night cream</h2><nav><p>night cream</p></nav><!-- night cream -->"
            "<p>A <code>night cream</code> or a <em>rich</em> night cream for dry skin.</p>")  # fmt: skip
    m = insert.find(body, stems("night cream"), "en")
    out = insert.link(body, m, "/night-cream/")
    assert out.count('<a href="/night-cream/">') == 1
    assert '<em>rich</em> <a href="/night-cream/">night cream</a> for dry skin' in out
    assert out.replace('<a href="/night-cream/">night cream</a>', "night cream") == body, "nothing else changes"


def test_no_link_beside_another_link_and_one_a_block():
    body = '<p><a href="/x/">Serums</a>, night cream</p><p>More night cream here.</p>'
    m = insert.find(body, stems("night cream"), "en")
    assert m.start > body.index("More"), "the words right after a link are left alone"
    assert insert.find(body, stems("night cream"), "en", taken={m.block}) is None


def test_an_inflected_anchor_keeps_the_sentences_form():
    body = "<p>Поради щодо догляду за волоссям узимку.</p>"
    m = insert.find(body, stems("догляд за волоссям", "uk"), "uk")
    assert m is not None and m.surface == "догляду за волоссям"


def test_entities_and_spacing_inside_the_words():
    body = "<p>A rich night&nbsp;cream &amp; more.</p>"
    m = insert.find(body, stems("night cream"), "en")
    assert insert.link(body, m, "/n/") == '<p>A rich <a href="/n/">night&nbsp;cream</a> &amp; more.</p>'


def test_the_check_refuses_anything_but_one_link_more():
    with pytest.raises(insert.Unsafe):
        insert.check("<p>a b</p>", "<p>a c</p>")
    with pytest.raises(insert.Unsafe):
        insert.check("<p>a b</p>", '<p><a href="/x/">a</a> <a href="/y/">b</a></p>')
    assert insert.unlink('<p>x <a href="/n/">night cream</a> y</p>', "/n/", "night cream") == "<p>x night cream y</p>"


def test_generic_and_long_anchors_are_not_readable():
    assert insert.readable("click here") and insert.readable(" ".join(["word"] * 9)) and insert.readable("2024")
    assert not insert.readable("night cream")


# --- the graph and the scores ----------------------------------------------------------------------------------


def _page(path, title="", links=(), terms=None, headings=(), lang="en"):
    p = crawl.Page(path=path, file=path, content_hash=path, title=title, h1=title, terms=terms or {},
                   headings=list(headings), lang=lang)  # fmt: skip
    p.links = [crawl.Link(target=t, anchor=t, in_main=True, status=200, final=t) for t in links]
    return p


def test_a_cycle_is_not_a_problem_and_an_island_is():
    pages = {"/": _page("/", links=["/a/"]), "/a/": _page("/a/", links=["/b/"]), "/b/": _page("/b/", links=["/a/"]),
             "/x/": _page("/x/", links=["/y/"]), "/y/": _page("/y/", links=["/x/"])}  # fmt: skip
    release = crawl.Release("r", None, pages, set(), [])
    issues = {i["code"]: i for i in graph.analyze(release, InterlinkSettings()).issues}
    assert "isolated_group" in issues and issues["isolated_group"]["pages"] == ["/x/", "/y/"]
    assert not any("loop" in c or "cycle" in c for c in issues), "A → B → A is two pages that mention each other"
    assert "orphan" not in issues


def test_a_link_on_most_pages_is_the_template_not_the_text():
    pages = {f"/{n}/": _page(f"/{n}/", links=["/", "/contact/"]) for n in "abcde"}
    pages["/a/"].links.append(crawl.Link(target="/b/", anchor="b", in_main=True, status=200, final="/b/"))
    crawl.boilerplate(pages)
    assert not any(link.in_content for p in pages.values() for link in p.links if link.target in ("/", "/contact/"))
    assert next(link for link in pages["/a/"].links if link.target == "/b/").in_content


def test_one_common_word_is_not_a_reason():
    pages = {"/": _page("/", "Home", terms={"skin": 3, "care": 2}),
             "/a/": _page("/a/", "Skin tips", terms={"skin": 5, "tips": 2, "sun": 1}),
             "/b/": _page("/b/", "Dog food", terms={"dog": 4, "food": 3}),
             "/c/": _page("/c/", "Sun skin tips", terms={"sun": 4, "skin": 1, "tips": 3})}  # fmt: skip
    index = Index(pages)
    w = InterlinkSettings().normalized_weights()
    assert index.score("/", "/a/", w).score == 0.0 and "fewer than two" in index.score("/", "/a/", w).reasons[0]
    good = index.score("/a/", "/c/", w)
    assert good.score > 0.2 and good.reasons and set(good.signals) <= {"title", "headings", "content", "slug"}


def test_the_sites_name_alone_is_no_anchor_for_one_of_its_pages():
    """ "Ice Casino" of "Cadastro no Ice Casino" is in every title of the site: an anchor needs "cadastro"."""
    from apps.interlinking import anchors

    titles = ["Cadastro no Ice Casino", "Login no Ice Casino", "Bônus do Ice Casino", "Giros grátis Ice Casino"]
    pages = {f"/{i}/": _page(f"/{i}/", t, lang="pt", terms={"ice": 2, "casino": 2}) for i, t in enumerate(titles)}
    index = Index(pages)
    found = [" ".join(stems) for _, stems in anchors.phrases(pages["/0/"], index, "", [])]
    assert found and all("cadastr" in f for f in found), found


def test_a_phrase_two_pages_are_called_by_is_no_anchor_of_either():
    """Found on paulgraham.com: "two kinds" of "Two Kinds of Judgement" is also "Two Kinds of Moderate"."""
    from apps.interlinking import anchors

    titles = {"/judgement/": "Two Kinds of Judgement", "/moderate/": "Two Kinds of Moderate", "/spam/": "Spam Filters"}
    pages = {p: _page(p, t) for p, t in titles.items()}
    pages |= {f"/essay-{i}/": _page(f"/essay-{i}/", f"Essay number {i}") for i in range(12)}
    index = Index(pages)
    found = {" ".join(stems) for _, stems in anchors.phrases(pages["/judgement/"], index, "", [])}
    assert "two kind of judge" in found and "two kind" not in found, found


def test_an_image_map_is_a_menu_the_scan_follows():
    """Found on paulgraham.com: the menu is <map><area href>: without it every essay was out of the home's reach."""
    html = ('<html><head><title>Home</title></head><body><map name="m"><area shape=rect href="articles.html" '
            'alt="Essays"></map><img usemap="#m" src="menu.gif"><p>Hello.</p></body></html>')  # fmt: skip
    page = crawl.read_page(html, "/", "index.html", "example.test", "en", [], "x")
    link = next(x for x in page.links if x.target == "/articles.html")
    assert link.anchor == "Essays" and not link.in_content


def test_a_partial_anchor_keeps_the_core_of_the_name():
    """Found on klopotenko.com: "вершковим маслом" of "Грінки в духовці з вершковим маслом" is butter, which dozens of
    recipes have in their names; the toast is the page."""
    from apps.interlinking import anchors

    titles = {"/grinky/": "Грінки в духовці з вершковим маслом"}
    titles |= {f"/r{i}/": f"Страва {i} в духовці з вершковим маслом" for i in range(4)}
    titles |= {f"/x{i}/": f"Рецепт номер {i}" for i in range(12)}
    pages = {p: _page(p, t, lang="uk") for p, t in titles.items()}
    found = {" ".join(stems) for _, stems in anchors.phrases(pages["/grinky/"], Index(pages), "", [])}
    assert any(f.startswith("грінк") for f in found), found
    assert not any("масл" in f and "грінк" not in f for f in found), found


def test_an_anchor_is_whole_words_with_nothing_left_out():
    """ "Bit Casino" cut out of "7Bit Casino", "billion dollars" over "billion 2020 dollars": not the words."""
    assert insert.find("<p>Try 7Bit Casino now.</p>", stems("bit casino"), "en") is None
    assert insert.find("<p>A billion 2020 dollars.</p>", stems("billion dollars"), "en") is None
    assert insert.find("<p>A billion dollars.</p>", stems("billion dollars"), "en") is not None


def test_a_natural_anchor_with_a_joining_word_only_as_the_name_says_it():
    """ "income or wealth" for "Between Wealth and Income": the target's words, put together otherwise."""
    from apps.seo.text import stem

    vocab = {stem(w, "en") for w in ("wealth", "income", "tax")}
    name = [[stem("wealth", "en"), "and", stem("income", "en")]]
    other = insert.natural("<p>Is it income or wealth?</p>", vocab, lambda s: 1.0, "en", names=name)
    same = insert.natural("<p>Both wealth and income matter.</p>", vocab, lambda s: 1.0, "en", names=name)
    assert other is None and same is not None and same.surface == "wealth and income"


def test_an_index_file_is_the_page_of_its_folder(tmp_path):
    """Caddy answers /index.html with the home page itself (200): a link to it is a link to "/", not a broken one."""
    (tmp_path / "guide").mkdir()
    (tmp_path / "index.html").write_text("home")
    (tmp_path / "guide" / "index.html").write_text("guide")
    assert crawl.file_of(tmp_path, "/index.html") == (200, "/")
    assert crawl.file_of(tmp_path, "/guide/index.html") == (200, "/guide/")
    assert crawl.file_of(tmp_path, "/guide") == (308, "/guide/")


def test_a_heading_is_an_anchor_only_when_it_names_the_page():
    """Found on casinorater.ca: a catalogue's pages share their sections ("Payments", "Welcome bonus"), and a page
    about a software maker has a section on a casino carrying its games ("N1 Casino"). Neither names the page."""
    from apps.interlinking import anchors

    common = [(2, "Payments"), (2, "Welcome bonus")]
    pages = {f"/review-{i}/": _page(f"/review-{i}/", f"Review {i} Casino", headings=common) for i in range(12)}
    pages["/baccarat/"] = _page("/baccarat/", "Online Baccarat Casino",
                                headings=[*common, (2, "Speed Baccarat"), (3, "N1 Casino")])  # fmt: skip
    pages["/blackjack/"] = _page("/blackjack/", "Online Blackjack Casino")
    pages["/live/"] = _page("/live/", "Live Dealer Casino", headings=[(2, "Classic Blackjack")])
    index = Index(pages)
    found = {" ".join(stems) for _, stems in anchors.phrases(pages["/baccarat/"], index, "", [])}
    assert "speed baccarat" in found, "a section with the page's own name in it"
    assert not {"payment", "welcom bonus", "n1 casino"} & found, found
    live = {" ".join(stems) for _, stems in anchors.phrases(pages["/live/"], index, "", [])}
    assert not any("blackjack" in f for f in live), "blackjack is the blackjack page's name"
    sentence = "<p>Play at the casino in Canada with friends.</p>"
    assert anchors.choose(sentence, pages["/live/"], index, lang="en", allowed=["natural"]) is None, "site words"


# --- the whole run on a restored site ----------------------------------------------------------------------------


def test_analyze_reports_without_changing_anything(restored, operator):
    r = run(restored, "analyze", operator)
    codes = {i["code"]: i for i in r.issues}
    assert codes["orphan"]["pages"] == ["/night-cream/"]
    assert codes["broken_link"]["target"] == "/missing/" and codes["broken_link"]["pages"] == ["/"]
    assert codes["redirect_link"]["target"] == "/old-serums/"
    assert r.stats["pages"] == 5 and r.stats["editable"] == 5
    serums = LinkPage.objects.get(site=restored, path="/serums/")
    assert serums.inbound == 4 and serums.content_inbound == 1 and serums.h1 == "Vitamin C serum"
    edge = LinkEdge.objects.get(site=restored, source__path="/", target_path="/old-serums/")
    assert edge.status == 301 and edge.final_path == "/serums/" and edge.target.path == "/serums/"
    assert not ContentPage.objects.exists() and not LinkSuggestion.objects.exists()
    # unchanged pages are not parsed again
    assert run(restored, "analyze", operator).stats["reused"] == 5
    assert run(restored, "analyze", operator, full=True).stats["parsed"] == 5


def test_stub_pages_are_not_copies_of_each_other():
    """Redirect stubs ("Carregando…", one word each) are alike for being empty, not one page under two addresses."""
    text = {f"word{i}": 1 for i in range(40)}

    def page(path, terms, words):
        return crawl.Page(path=path, file=path, content_hash=path, title=path, terms=terms, words=words, lang="en")

    pages = {"/goto/app/": page("/goto/app/", {"carreg": 1}, 1), "/goto/cash/": page("/goto/cash/", {"carreg": 1}, 1),
             "/guide/": page("/guide/", text, 400), "/pt/guide/": page("/pt/guide/", text, 400)}  # fmt: skip
    assert engine.copies(Index(pages, {}), {}) == {"/pt/guide/"}


def test_a_sentence_the_pages_repeat_links_once_not_once_a_page(restored, operator):
    """A blurb every review carries ("…a rich night cream for dry skin…"): one page of them gets the link."""
    out = restored.wayback_plan.output_path
    blurb = "<p>Our winter tip: a rich night cream for dry skin keeps the barrier calm overnight.</p>"
    for name in ("shipping", "returns", "careers", "press", "gift-cards", "stores"):  # a site of more than skin care
        (out / name).mkdir()
        (out / name / "index.html").write_text(page(f"{name} | Glow", name, f"<p>All about {name} at our shop.</p>"))
    for name, topic in (("winter", "Winter skin"), ("travel", "Travel skin")):
        (out / name).mkdir()
        (out / name / "index.html").write_text(page(f"{topic} | Glow", topic, f"<p>Notes on {name} days.</p>{blurb}"))
    launch(restored)
    r = run(restored, "suggest", operator)
    sources = [s.source_path for s in r.suggestions.filter(target_path="/night-cream/")]
    assert len([p for p in sources if p in ("/winter/", "/travel/")]) == 1, (sources, r.result)
    assert r.result["skipped"]["the same sentence on another page links there already"] >= 1


def test_a_copy_of_a_page_under_another_address_is_never_linked_to_it(restored, operator):
    """A migrated site had every page twice (/bonus/ and /pt-br/bonus/, no canonical): the copy, the one fewer
    pages link to, takes no link and gives none."""
    out = restored.wayback_plan.output_path
    (out / "pt" / "night-cream").mkdir(parents=True)
    (out / "pt" / "night-cream" / "index.html").write_text(CREAM)
    launch(restored)
    r = run(restored, "suggest", operator)
    pairs = {(s.source_path, s.target_path) for s in r.suggestions.all()}
    assert not [p for p in pairs if "/pt/night-cream/" in p]
    assert r.result["skipped"]["copies of another page, left out"] == 1
    duplicate = next(i for i in r.issues if i["code"] == "duplicate_page")
    assert duplicate["pages"] == ["/pt/night-cream/"], "said in the problems too, not only as an orphan"
    assert ("/blog/hydration/", "/night-cream/") in pairs, "a page that is not a copy is linked as before"


def test_suggest_apply_and_nothing_but_the_link_changes(restored, operator, admin, settings):
    r = run(restored, "suggest", operator)
    found = {(s.source_path, s.target_path): s for s in r.suggestions.all()}
    s = found[("/blog/hydration/", "/night-cream/")]
    assert s.anchor.lower() == "night cream for dry skin" and s.anchor_type == "exact"
    assert "no other page links to it" in s.reasons and s.score >= 0.2 and s.signals
    assert "night cream for dry skin locks in water" in s.context
    assert ContentPage.objects.count() == 0, "proposing changes no page"

    preview = api(operator).get(f"/api/interlinking/suggestions/{s.pk}/preview/").json()
    assert '<a href="/night-cream/">night cream for dry skin</a>' in preview["after"]
    whole = api(operator).get(f"/api/interlinking/suggestions/{s.pk}/page-preview/").json()["url"]
    shown = Client().get(whole + "blog/hydration/").content.decode()
    assert 'a rich <a href="/night-cream/">night cream for dry skin</a> locks' in shown and "<footer>" in shown
    assert ContentPage.objects.count() == 0, "the whole page is shown, nothing is saved"
    assert "<a " not in preview["before"]

    services.decide([s], "approve", operator)
    dry = run(restored, "apply", operator, dry_run=True)
    assert dry.result["applied"] == 1 and ContentPage.objects.count() == 0
    s.refresh_from_db()
    assert s.status == S.APPROVED

    done = run(restored, "apply", operator)
    s.refresh_from_db()
    assert s.status == S.APPLIED and s.change["before"] is None and s.change["after"]
    assert done.result["publish"]["published"] is False, "drafts by default"
    body = body_of(restored, "/blog/hydration/")
    assert body.count('<a href="/night-cream/">') == 1
    assert 'a rich <a href="/night-cream/">night cream for dry skin</a> locks' in body
    assert "<code>night cream for dry skin</code>" in body

    # published from Content like any edit: the live page has the link, its script untouched
    out = api(admin).post(f"/api/sites/{restored.pk}/content/publish/", {}, format="json").json()
    assert Job.objects.get(pk=out["job"]).status == Job.Status.SUCCEEDED
    restored.refresh_from_db()
    live = (settings.LOCAL_DEPLOY_ROOT / restored.server.name / "sites" / "glow.test" / "current" / "blog"
            / "hydration" / "index.html").read_text()  # fmt: skip
    assert live.count('<a href="/night-cream/">') == 1 and 'var s = "night cream for dry skin";' in live

    # the next scan sees it live; running again proposes nothing for the same two pages
    again = run(restored, "suggest", operator)
    s.refresh_from_db()
    assert s.change["live"] is True
    assert not again.suggestions.filter(source_path="/blog/hydration/", target_path="/night-cream/").exists()
    orphan = next((i for i in again.issues if i["code"] == "orphan"), None)
    assert orphan is None


def test_rollback_puts_the_page_back(restored, operator):
    r = run(restored, "suggest", operator)
    services.decide(list(r.suggestions.all()), "approve", operator)
    applied = run(restored, "apply", operator)
    changed = sorted(p["path"] for p in applied.result["pages"] if p.get("revision"))
    assert changed and all('href="/' in body_of(restored, p) for p in changed)
    back = run(restored, "rollback", operator, undo=applied)
    assert back.result["rolled_back"] == applied.result["applied"]
    for path in changed:
        page = ContentPage.objects.get(site=restored, path=path)
        assert page.current_revision is None, "back to the page as restored"
    assert not LinkSuggestion.objects.filter(site=restored, status=S.APPLIED).exists()
    with pytest.raises(Exception, match="no applied links"):
        services.start(restored, "rollback", operator, undo=applied)


def test_deleting_links_takes_the_applied_ones_out_of_their_pages_and_hides_them_at_once(restored, operator):
    r = run(restored, "suggest", operator)
    chosen = list(r.suggestions.all())
    applied_one, *others = chosen
    services.decide([applied_one], "approve", operator)
    applied = run(restored, "apply", operator, ids=[applied_one.pk])
    assert 'href="' + applied_one.target_path in body_of(restored, applied_one.source_path)
    c = APIClient()
    c.force_authenticate(operator)
    r = c.post("/api/interlinking/suggestions/bulk/", {"ids": [s.pk for s in chosen], "action": "delete"},
               format="json")  # fmt: skip
    assert r.status_code == 200 and r.json()["deleted"] == len(others) and len(r.json()["runs"]) == 1, r.json()
    assert not LinkSuggestion.objects.filter(pk__in=[s.pk for s in chosen]).exists(), "gone, the applied one too"
    assert 'href="' + applied_one.target_path not in (body_of(restored, applied_one.source_path) or "")
    listed = c.get(f"/api/interlinking/suggestions/?site={restored.pk}").json()
    assert listed["count"] == 0
    assert LinkRun.objects.get(pk=r.json()["runs"][0]).result["deleted"] == 1
    assert applied.applied.count() == 0


def test_taking_links_out_keeps_them_rolled_back_and_works_with_linking_off(restored, operator):
    r = run(restored, "suggest", operator)
    s = r.suggestions.first()
    services.decide([s], "approve", operator)
    run(restored, "apply", operator, ids=[s.pk])
    cfg = InterlinkSettings.of(restored)
    cfg.enabled = False
    cfg.save()
    out = services.remove([LinkSuggestion.objects.get(pk=s.pk)], operator, delete=False)
    assert len(out["runs"]) == 1 and not out["skipped"]
    s.refresh_from_db()
    assert s.status == S.ROLLED_BACK and "deleting" not in s.change
    assert services.remove([s], operator, delete=False)["skipped"][0]["reason"] == "It is not in its page"


def test_rollback_after_someone_else_edited_takes_out_only_the_links(restored, operator):
    from apps.cms.sources import source_for

    r = run(restored, "suggest", operator)
    s = r.suggestions.get(source_path="/blog/hydration/", target_path="/night-cream/")
    services.decide([s], "approve", operator)
    applied = run(restored, "apply", operator)
    src = source_for(restored)
    doc = src.open("/blog/hydration/")
    edited = {**doc["document"], "body": doc["document"]["body"].replace("Dry skin needs", "Very dry skin needs")}
    src.save("/blog/hydration/", edited, operator, base=doc["revision"]["id"])
    run(restored, "rollback", operator, undo=applied)
    body = body_of(restored, "/blog/hydration/")
    assert "Very dry skin needs" in body and 'href="/night-cream/"' not in body
    assert "night cream for dry skin locks" in body


def test_a_page_saved_meanwhile_is_not_overwritten(restored, operator, monkeypatch):
    from apps.cms.sources import source_for
    from apps.interlinking.adapters import HtmlAdapter

    r = run(restored, "suggest", operator)
    s = r.suggestions.get(source_path="/blog/hydration/", target_path="/night-cream/")
    services.decide([s], "approve", operator)
    write = HtmlAdapter.write

    def someone_saves_first(self, text, pieces, user, note):
        doc = source_for(restored).open(text.path)
        source_for(restored).save(text.path, {**doc["document"], "title": "Changed"}, operator,
                                  base=doc["revision"]["id"] if doc["revision"] else None)  # fmt: skip
        return write(self, text, pieces, user, note)

    monkeypatch.setattr(HtmlAdapter, "write", someone_saves_first)
    done = run(restored, "apply", operator)
    s.refresh_from_db()
    assert s.status == S.FAILED and "reload" in s.error
    assert done.result["failed"] == 1
    page = ContentPage.objects.get(site=restored, path="/blog/hydration/")
    assert page.current_revision.document["title"] == "Changed" and "/night-cream/" not in body_of(
        restored, "/blog/hydration/")  # fmt: skip


def test_an_operators_draft_is_left_alone(restored, operator):
    from apps.cms.sources import source_for

    src = source_for(restored)
    doc = src.open("/blog/hydration/")["document"]
    src.save("/blog/hydration/", {**doc, "title": "Draft title"}, operator, base=None)
    r = run(restored, "suggest", operator)
    assert not r.suggestions.filter(source_path="/blog/hydration/").exists()
    assert r.result["skipped"].get("the page has a draft in Content")


def test_auto_applies_within_the_limits_and_publishes_only_when_allowed(restored, operator, admin):
    cfg = InterlinkSettings.of(restored)
    cfg.mode, cfg.max_links_per_run, cfg.auto_min_score = "auto", 1, 0.0
    cfg.publish = "publish"
    cfg.save()
    r = run(restored, "auto", operator)
    assert r.result["applied"] == 1 and LinkSuggestion.objects.filter(status=S.APPLIED).count() == 1
    assert r.result["publish"]["published"] is False and "may not publish" in r.result["publish"]["reason"]
    run(restored, "rollback", operator, undo=r)  # the drafts out again; an admin's run publishes
    r2 = run(restored, "auto", admin)
    assert r2.result["applied"] == 1
    assert r2.result["publish"]["published"] is True, r2.result
    assert Job.objects.get(pk=r2.result["publish"]["job"]).status == Job.Status.SUCCEEDED
    assert not ContentPage.objects.filter(site=restored).exclude(current_revision=F("published_revision")).exists()


def test_modes_switches_and_one_run_at_a_time(restored, operator):
    cfg = InterlinkSettings.of(restored)
    cfg.mode = "analyze"
    cfg.save()
    with pytest.raises(Exception, match="mode is analyze"):
        services.start(restored, "suggest", operator)
    cfg.enabled = False
    cfg.save()
    with pytest.raises(Exception, match="switched off"):
        services.start(restored, "analyze", operator)
    cfg.enabled, cfg.mode = True, "suggest"
    cfg.save()
    going = LinkRun.objects.create(site=restored, kind="analyze")
    going.job = create_job(services.JOB, going)
    going.save()
    with pytest.raises(Exception, match="is going on this site"):
        services.start(restored, "analyze", operator)


def test_a_cancelled_run_is_cancelled_not_failed(restored, operator, monkeypatch):
    """Cancelled while it scans: the run stops before proposing, and both it and its job say cancelled."""
    scan = engine.analyze

    def cancelled_meanwhile(site, run, **kw):
        out = scan(site, run, **kw)
        services.cancel(LinkRun.objects.get(pk=run.pk), operator)
        return out

    monkeypatch.setattr(engine, "analyze", cancelled_meanwhile)
    r = services.start(restored, "suggest", operator)
    r.refresh_from_db()
    assert r.status == LinkRun.Status.CANCELLED and "cancelled" in r.error
    assert Job.objects.get(pk=r.job_id).status == Job.Status.CANCELLED
    assert not r.suggestions.exists()


def test_the_schedule_runs_the_sites_mode_once_a_period(restored, operator):
    from apps.interlinking.tasks import scheduled_runs

    assert scheduled_runs() == 0, "off by default"
    Site.objects.filter(pk=restored.pk).update(status=Site.Status.LIVE)
    cfg = InterlinkSettings.of(restored)
    cfg.schedule_hours, cfg.mode = 24, "auto"
    cfg.save()
    assert scheduled_runs() == 1 and scheduled_runs() == 0, "once a period"
    r = LinkRun.objects.get(site=restored, kind="auto")
    assert r.status == LinkRun.Status.DONE and r.started_by is None
    assert r.result["publish"]["published"] is False, "nobody behind it: drafts only"


def test_edit_anchor_and_target(restored, operator):
    r = run(restored, "suggest", operator)
    s = r.suggestions.get(source_path="/blog/hydration/", target_path="/night-cream/")
    engine.edit(s, operator, anchor="rich night cream")
    assert s.anchor == "rich night cream" and s.anchor_type == "custom"
    with pytest.raises(Exception, match="has no"):
        engine.edit(s, operator, anchor="moisturiser of dreams")
    engine.edit(s, operator, target="/serums/")
    assert s.target_path == "/serums/" and "vitamin" in s.anchor.lower()


def test_no_ai_is_called_in_the_whole_workflow(restored, operator, monkeypatch):
    import apps.aigen.providers as providers
    import apps.aigen.runtime as runtime

    calls = []
    monkeypatch.setattr(runtime, "call", lambda *a, **k: calls.append(a) or (_ for _ in ()).throw(AssertionError))
    monkeypatch.setattr(providers, "get_provider", lambda *a, **k: calls.append(a) or (_ for _ in ()).throw(
        AssertionError))  # fmt: skip
    cfg = InterlinkSettings.of(restored)
    assert cfg.ai_enabled is False and cfg.ai_max_calls_per_run == 0 and cfg.ai_cache_enabled and cfg.ai_fallback_only
    assert cfg.ai_max_cost_per_run == Decimal("0")
    r = run(restored, "suggest", operator)
    services.decide(list(r.suggestions.all()), "approve", operator)
    applied = run(restored, "apply", operator)
    run(restored, "rollback", operator, undo=applied)
    assert calls == [] and all(x.ai_calls == 0 for x in LinkRun.objects.all())


def test_template_sites_are_read_and_never_changed(make_site, operator, settings):
    site = make_site("plain.test")
    launch(site)
    r = run(site, "suggest", operator)
    assert r.stats["pages"] > 0 and r.stats["editable"] == 0 and not r.suggestions.exists()


def test_no_release_fails_and_says_why(make_site, operator):
    site = make_site("new.test")
    r = services.start(site, "analyze", operator)
    r.refresh_from_db()
    assert r.status == LinkRun.Status.FAILED and "no live release" in r.error


# --- the API ---------------------------------------------------------------------------------------------------


def test_the_api_is_the_users_sites_only(restored, operator, fakes):
    stranger = User.objects.create_user("ivan", password="x", is_staff=True)
    c, other = api(operator), api(stranger)
    assert c.post("/api/interlinking/runs/", {"site": restored.pk, "kind": "suggest"}, format="json").status_code == 201
    s = LinkSuggestion.objects.filter(site=restored).first()
    assert other.post("/api/interlinking/runs/", {"site": restored.pk, "kind": "analyze"},
                      format="json").status_code == 404  # fmt: skip
    assert other.get(f"/api/interlinking/suggestions/{s.pk}/preview/").status_code == 404
    assert other.get(f"/api/interlinking/overview/?site={restored.pk}").status_code == 404
    assert other.get("/api/interlinking/suggestions/").json()["count"] == 0
    overview = c.get(f"/api/interlinking/overview/?site={restored.pk}").json()
    assert overview["pages"] == 5 and overview["suggestions"]["proposed"] >= 1 and overview["ai"]["calls"] == 0
    r = c.post("/api/interlinking/suggestions/bulk/", {"ids": [s.pk], "action": "approve"}, format="json")
    assert r.json()["changed"] == 1
    # the AI budget is the admins'
    denied = c.patch(f"/api/interlinking/settings/{restored.pk}/", {"ai_enabled": True}, format="json")
    assert denied.status_code == 403
    ok = c.patch(f"/api/interlinking/settings/{restored.pk}/", {"max_links_per_run": 4, "min_score": 0.3},
                 format="json")  # fmt: skip
    assert ok.status_code == 200 and ok.json()["max_links_per_run"] == 4
    bad = c.patch(f"/api/interlinking/settings/{restored.pk}/", {"weights": {"title": -1}}, format="json")
    assert bad.status_code == 400
    pages = c.get(f"/api/interlinking/pages/?site={restored.pk}&issue=orphan").json()
    assert [p["path"] for p in pages["results"]] == ["/night-cream/"]
    g = c.get(f"/api/interlinking/graph/?site={restored.pk}").json()
    assert {n["id"] for n in g["nodes"]} >= {"/", "/serums/"} and g["edges"]
    assert re.match(r"^\d+$", str(c.get(f"/api/interlinking/runs/?site={restored.pk}").json()["results"][0]["id"]))


# --- an AI site: its blocks keep their ids and styles ------------------------------------------------------------


@pytest.fixture
def ai_site(make_site, admin, settings, tmp_path):
    from apps.aigen import services as aigen
    from apps.aigen.models import GenerationSpec
    from apps.aigen.providers import FakeProvider
    from apps.cms.sources import source_for

    settings.AIGEN_PROVIDER = "fake"
    settings.AIGEN_PREVIEW_ROOT = tmp_path / "previews"
    settings.AIGEN_BATCH_MIN_PAGES = 1000
    FakeProvider.reset()
    site = make_site("ai.test")
    spec = GenerationSpec.objects.create(site=site, owner=admin, brand_name="Hair Notes", topic="hair care",
                                         audience="adults", page_target=10, primary_locale="en", countries=["UA"],
                                         budget_cap_usd=Decimal("20"))  # fmt: skip
    aigen.start_run(spec, admin, "k1")
    src = source_for(site)
    src.publish([], admin)
    site.refresh_from_db()
    assert site.current_release
    yield site
    FakeProvider.reset()


def test_an_ai_pages_link_goes_into_its_block_and_nothing_else_moves(ai_site, admin):
    from apps.interlinking.adapters import adapter_for

    adapter = adapter_for(ai_site)
    paths = [p for p, t in adapter.page_types().items() if t == "article"]
    src_path = paths[0]
    text = adapter.open(src_path)
    page = text.data["page"]
    content = page.current_revision.content
    content["blocks"][0] = {**content["blocks"][0], "id": "bkeepid01", "style": {"base": {"margin_top": "32px"}}}
    from apps.aigen.services import edit_page

    edit_page(page, content, admin, base_revision=page.current_revision_id)
    text = adapter.open(src_path)
    piece, fragment = text.pieces[0]
    word = re.findall(r"[A-Za-z]{4,}", fragment)[0]
    m = insert.find(fragment, stems(word), "en")
    after = adapter.write(text, {piece: insert.link(fragment, m, "/about/")}, admin, "test")
    page.refresh_from_db()
    new = page.current_revision.content["blocks"]
    assert page.current_revision_id == after
    assert new[0]["id"] == "bkeepid01" and new[0]["style"] == {"base": {"margin_top": "32px"}}
    assert '<a href="/about/">' in new[0]["html"] and new[0]["text"] == content["blocks"][0]["text"]
    assert [b["type"] for b in new] == [b["type"] for b in content["blocks"]]
    assert new[1:] == content["blocks"][1:]


def test_an_ai_site_runs_end_to_end(ai_site, admin, settings):
    """Two articles about one thing: the first links the second from its own words, published as a release."""
    from apps.aigen.services import edit_page
    from apps.interlinking.adapters import adapter_for

    adapter = adapter_for(ai_site)
    first, second = sorted(p for p, t in adapter.page_types().items() if t == "article")[:2]
    for path, title, text in (
        (first, "Washing curly hair", "After washing, a keratin hair mask for curly hair keeps the curls soft."),
        (second, "Keratin hair mask for curly hair", "How a keratin mask repairs curly hair, step by step."),
    ):
        page = adapter.source.generated(path)
        content = page.current_revision.content
        blocks = [{"id": "bfirst0001", "type": "paragraph", "text": text}, *content["blocks"][1:]]
        edit_page(page, {**content, "title": title, "blocks": blocks}, admin, base_revision=page.current_revision_id)
    adapter.source.publish([], admin)
    ai_site.refresh_from_db()
    cfg = InterlinkSettings.of(ai_site)
    cfg.publish = "publish"
    cfg.save()

    r = run(ai_site, "suggest", admin)
    s = r.suggestions.get(source_path=first, target_path=second)
    # the whole title is the anchor of both links to it already (the category's list): another one is taken
    assert s.anchor == "mask for curly hair" and s.anchor_type == "partial" and not s.warnings
    assert s.change["piece"] == "0/html"
    revision = adapter.source.generated(first).current_revision_id
    whole = api(admin).get(f"/api/interlinking/suggestions/{s.pk}/page-preview/").json()["url"]
    shown = Client().get(whole + first.lstrip("/")).content.decode()
    relative = "../" + second.rstrip("/").rsplit("/", 1)[1] + "/"  # a preview's addresses are relative
    assert f'keratin hair <a href="{relative}">mask for curly hair</a> keeps' in shown
    assert adapter.source.generated(first).current_revision_id == revision, "previewed, not saved"
    services.decide([s], "approve", admin)
    done = run(ai_site, "apply", admin)
    assert done.result["applied"] == 1 and done.result["publish"]["published"] is True, done.result
    block = adapter.source.generated(first).current_revision.content["blocks"][0]
    assert block["id"] == "bfirst0001" and block["text"].startswith("After washing")
    assert f'keratin hair <a href="{second}">mask for curly hair</a> keeps' in block["html"]
    ai_site.refresh_from_db()
    live = (settings.LOCAL_DEPLOY_ROOT / ai_site.server.name / "sites" / "ai.test" / "current" / first.lstrip("/")
            / "index.html").read_text()  # fmt: skip
    assert f'<a href="{second}">mask for curly hair</a>' in live
    assert run(ai_site, "suggest", admin).suggestions.filter(source_path=first, target_path=second).count() == 0
