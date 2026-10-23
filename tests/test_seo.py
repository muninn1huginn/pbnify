"""SEO of AI pages: keywords, DataForSEO SERP (MockTransport), competitors (SSRF-safe fetch), TF-IDF, structure,
the brief in the prompt, SEO QA per keyword, the technical audit of a build, and the blueprint's keyword split."""

import json
from decimal import Decimal
from pathlib import Path

import httpx
import pytest
from django.contrib.auth.models import User
from rest_framework.test import APIClient

from apps.aigen import services
from apps.aigen.models import GenerationRun, GenerationSpec, PromptPreset
from apps.aigen.providers import FakeProvider
from apps.aigen.validation import BlueprintInvalid, check_blueprint
from apps.core import http
from apps.seo import fetch, technical, tfidf
from apps.seo import keywords as kw
from apps.seo.models import CompetitorPage, DataForSeoAccount, PageSeo, SerpResult
from apps.seo.text import Tokens, phrase_key

pytestmark = pytest.mark.django_db

TOPIC_WORDS = (
    "шампунь для сухого волосся зволоження кінчиків маска для волосся олія для волосся бальзам кондиціонер "
    "миття голови шкіра голови термозахист ламкість волосся"
).split()
FILLER = "сьогодні ми поговоримо про те що варто знати кожному хто дбає про себе щодня і має звички".split()


def article(n: int, extra: str = "") -> str:
    """A competitor's text: the topic's phrases in every one, plus something of its own."""
    sentences = []
    for i in range(40):
        sentences.append(
            f"Догляд за волоссям {i} починається з шампуню для сухого волосся. Маска для волосся і олія для волосся "
            f"дають зволоження кінчиків. Добра маска для волосся потрібна раз на тиждень. "
            f"{' '.join(FILLER)} {extra} {n}."
        )
    return " ".join(sentences)


def html_page(n: int, extra: str = "") -> str:
    return (
        f"<html><head><title>Конкурент {n}</title></head><body><nav>Меню Головна Контакти</nav>"
        f"<header><h1>Догляд за волоссям: гід {n}</h1></header><main>"
        f"<h2>Як вибрати шампунь</h2><p>{article(n, extra)}</p><h3>Для сухого волосся</h3><p>Текст {n}.</p>"
        f"<h2>Маски та олії</h2><h4>Як часто</h4><p>Ще текст.</p><img src='/a.jpg' alt='маска'>"
        f"<ul><li>шампунь</li><li>маска</li></ul></main><footer>© {n}</footer></body></html>"
    )


SERP = {
    "догляд за волоссям": [f"https://comp{i}.example/guide" for i in range(1, 8)],
    "шампунь для сухого волосся": ["https://comp1.example/guide", "https://comp8.example/a#x", "https://ai.test/own"],
}
PAA = {
    "догляд за волоссям": ["Як часто мити волосся?", "Яка маска найкраща?"],
    "шампунь для сухого волосся": ["Як часто мити волосся", "Чи шкодить фен?"],
}


SENT_TASKS: list[dict] = []  # the SERP tasks DataForSEO received


def dataforseo_handler(calls: list):
    def handle(request: httpx.Request) -> httpx.Response:
        calls.append(str(request.url))
        if request.url.host != "api.dataforseo.com":
            n = int(request.url.host.removeprefix("comp").split(".")[0])
            return httpx.Response(200, headers={"content-type": "text/html; charset=utf-8"}, text=html_page(n))
        path = request.url.path
        if path.endswith("/appendix/user_data"):
            result = [{"login": "seo@x", "money": {"balance": 42.5}}]
        elif path.endswith("/serp/google/locations"):
            result = [
                {"location_code": 2804, "location_name": "Ukraine", "country_iso_code": "UA",
                 "location_type": "Country"},
                {"location_code": 1012, "location_name": "Kyiv,Kyiv city,Ukraine", "country_iso_code": "UA",
                 "location_type": "City", "location_code_parent": 2804},
            ]  # fmt: skip
        elif path.endswith("/organic/live/advanced"):
            task = json.loads(request.content)[0]
            SENT_TASKS.append(task)
            urls = SERP.get(task["keyword"], [])
            items = [
                {"type": "organic", "rank_group": i + 1, "url": u, "domain": httpx.URL(u).host, "title": f"T{i}"}
                for i, u in enumerate(urls)
            ]
            items.append({"type": "people_also_ask", "items": [{"title": q} for q in PAA.get(task["keyword"], [])]})
            items.append({"type": "related_searches", "items": ["догляд за волоссям вдома"]})
            task_result = [{"status_code": 20000, "result": [{"items": items}]}]
            return httpx.Response(200, json={"status_code": 20000, "cost": 0.002, "tasks": task_result})
        elif path.endswith("/search_volume/live"):
            task = json.loads(request.content)[0]
            result = [{"keyword": k, "search_volume": 880} for k in task["keywords"]]
        else:
            return httpx.Response(404)
        return httpx.Response(200, json={"status_code": 20000, "cost": 0.0001,
                                         "tasks": [{"status_code": 20000, "result": result}]})  # fmt: skip

    return handle


@pytest.fixture(autouse=True)
def seo_env(settings, tmp_path, monkeypatch):
    settings.AIGEN_PROVIDER = "fake"
    settings.AIGEN_PREVIEW_ROOT = tmp_path / "previews"
    settings.AIGEN_BATCH_MIN_PAGES = 1000
    FakeProvider.reset()
    SENT_TASKS.clear()
    calls = []
    monkeypatch.setattr(http, "TRANSPORT_OVERRIDE", httpx.MockTransport(dataforseo_handler(calls)))
    monkeypatch.setattr(fetch, "public_host", lambda host: host.endswith(".example"))
    account = DataForSeoAccount.current()
    account.credentials = {"login": "seo@x", "password": "secret"}
    account.save()
    yield calls
    FakeProvider.reset()


@pytest.fixture
def admin(db):
    return User.objects.create_superuser("boss", password="x")


@pytest.fixture
def api(admin):
    client = APIClient()
    client.force_authenticate(admin)
    return client


@pytest.fixture
def run(make_site, admin):
    site = make_site("ai.test")
    spec = GenerationSpec.objects.create(
        site=site, owner=admin, brand_name="Hair Notes", topic="догляд за волоссям", page_target=6,
        primary_locale="uk-UA", countries=["UA"], budget_cap_usd=Decimal("20"),
        keywords=[
            {"keyword": "догляд за волоссям", "volume": 2400},
            {"keyword": "шампунь для сухого волосся", "volume": 900},
        ],
    )  # fmt: skip
    r = services.start_run(spec, admin, "k1")
    r.refresh_from_db()
    assert r.status == "awaiting_structure_review", "the structures are reviewed before any text"
    services.continue_run(r, admin)
    r.refresh_from_db()
    return r


# --- text and TF-IDF ------------------------------------------------------------------------------------


def test_the_seo_brief_is_an_editable_prompt_and_empty_blocks_are_left_out():
    from apps.aigen import prompts

    text = prompts.fill_blocks(
        "Head.\n\nKeyword: {primary}\n\nFAQ: {questions}", {"primary": "plinko", "questions": ""}
    )
    assert text == "Head.\nKeyword: plinko", "a block with nothing to fill in is left out"
    preset = PromptPreset.objects.get(purpose="seo_brief")
    assert preset.published().system == prompts.SEO_BRIEF_KEYWORDS, "version 1 is the text that was built in"


def test_a_competitors_headings_are_its_article_without_the_sites_furniture():
    html = (
        "<html><body><header><nav><h2>Menú</h2></nav><h1>Plinko: guía</h1></header><main>"
        "<h2>Cómo jugar</h2><p>Texto.</p><button>Jugar ahora</button>"
        "<div class='faq-accordion'><button class='faq-question'><h3>¿Es seguro jugar?</h3></button>"
        "<div>Sí.</div></div>"
        "<div class='related-games'><h2>Juegos relacionados</h2></div><aside><h3>Lo más popular</h3></aside>"
        "</main><footer><h4>Contacto</h4></footer></body></html>"
    )
    found = fetch.extract(html)
    assert [(h["level"], h["text"]) for h in found["headings"]] == [
        (1, "Plinko: guía"),
        (2, "Cómo jugar"),
        (3, "¿Es seguro jugar?"),
    ], "the H1 from the header, an FAQ question inside its accordion button; no menu, related, sidebar, footer"
    assert "Jugar ahora" not in found["text"] and found["stats"]["questions"] == 1


def test_how_to_play_and_where_to_play_are_different_sections():
    from apps.seo import headings

    def page(*texts):
        return {"error": "", "headings": [{"level": 2, "text": t} for t in texts]}

    found = headings.groups([page("CÓMO JUGAR", "Dónde jugar a Plinko"), page("Cómo jugar a Plinko")], "es")
    how = next(g for g in found if g["text"] in ("CÓMO JUGAR", "Cómo jugar a Plinko"))
    assert how["competitors"] == 2 and "Dónde jugar a Plinko" not in how["also"], "a question word is the meaning"


def test_word_forms_are_one_term_and_phrases_do_not_cross_punctuation():
    t = Tokens("Догляд за волоссям. Догляду за волоссям вдома, волосся", "uk")
    assert t.count(phrase_key("догляд за волоссям", "uk")) == 2
    assert t.count(phrase_key("волосся", "uk")) == 3
    assert t.count(phrase_key("волоссям вдома волосся", "uk")) == 0, "a comma ends a phrase"


def test_tfidf_finds_the_topic_scales_ranges_and_uses_a_background():
    docs = [{"url": f"u{i}", "text": article(i, extra=f"унікальнеслово{i}")} for i in range(5)]
    found = tfidf.analyze(docs, "uk", keywords=["догляд за волоссям"])
    terms = {t["term"]: t for t in found["terms"]}
    assert found["competitors"] == 5 and found["median_words"] > 500
    assert "маска для волосся" in terms and terms["маска для волосся"]["importance"] == "must"
    assert not any("унікальнеслово" in t for t in terms), "a word one competitor uses is not a topic term"
    assert "догляд за волоссям" not in terms, "the page's own keywords have their own checks"
    assert "маска" not in terms, "a word that only occurs inside a longer term is folded into it"
    lengths = [t["n"] for t in found["terms"]]
    assert lengths == sorted(lengths, reverse=True) and lengths[0] == 5, "phrases of 5 words lead, single words last"
    assert tfidf.brief_terms(found["terms"], [], {})[0]["n"] == 5, "Claude's brief starts with the long phrases"
    mask = terms["маска для волосся"]
    assert tfidf.target_range(mask, 2000)[1] > tfidf.target_range(mask, 500)[1], "ranges follow the target length"

    # the background: a phrase every text in the language uses is pushed below the topic's own terms
    background = [" ".join(FILLER * 20) + f" тема{i}" for i in range(30)]
    weighted = tfidf.analyze(docs, "uk", background=background)
    order = [t["term"] for t in weighted["terms"]]
    assert (
        order.index("маска для волосся") < order.index("поговоримо про те що")
        if "поговоримо про те що" in order
        else True
    )
    assert weighted["background"] == 30

    rows = tfidf.mentions(found["terms"], "Маска для волосся. " * 3, "uk", 800)
    mask_row = next(r for r in rows if r["term"] == "маска для волосся")
    assert mask_row["count"] == 3 and mask_row["status"] in ("too_few", "in_range", "too_many")
    assert any(r["status"] == "missing" for r in rows)
    assert 0 < tfidf.coverage_score(rows) < 100
    lengths = [t["n"] for t in found["terms"]]
    assert lengths == sorted(lengths, reverse=True) and lengths[0] >= 3, "the longest phrases come first"
    assert 4 in lengths and sum(1 for n in lengths if n == 1) <= tfidf.QUOTA[1]


def test_keyword_lists_from_paste_and_csv():
    assert kw.parse("догляд за волоссям;2400\nшампунь\nДОГЛЯД ЗА ВОЛОССЯМ;1") == [
        {"keyword": "догляд за волоссям", "volume": 2400},
        {"keyword": "шампунь", "volume": None},
    ]
    csv_text = '﻿Keyword,Search Volume,KD\n"маска для волосся","1 200",30\nолія для волосся,90,10\n'
    assert kw.parse(csv_text) == [
        {"keyword": "маска для волосся", "volume": 1200},
        {"keyword": "олія для волосся", "volume": 90},
    ]
    out = kw.normalize([{"keyword": "a", "volume": 10}, {"keyword": "b", "volume": 300}])
    assert [k["primary"] for k in out] == [False, True], "without a primary, the most searched one is"
    with pytest.raises(ValueError, match="only one primary"):
        kw.normalize([{"keyword": "a", "primary": True}, {"keyword": "b", "primary": True}])


# --- the blueprint shares the site's keywords out --------------------------------------------------------


def test_the_plan_gives_pages_their_keywords_and_one_primary_per_query(run):
    seeded = {p.page.logical_id: p.keywords for p in PageSeo.objects.select_related("page")}
    assert seeded, "the plan's keywords become the pages' SEO keywords"
    primaries = [k["keyword"] for ks in seeded.values() for k in ks if k["primary"]]
    assert len(primaries) == len(set(primaries)) == 2
    home = run.pages.get(page_type="home")
    assert PageSeo.objects.get(page=home).keywords[0]["volume"] == 2400
    category = run.pages.get(logical_id=next(i for i, ks in seeded.items() if ks[0]["keyword"].startswith("шампунь")))
    assert category.slug == "shampun-dlia-sukhoho-volossia", "the slug is built on the primary keyword"

    data = run.blueprint().data
    pages = json.loads(json.dumps(data["pages"]))
    pages[-1]["keywords"] = list(pages[0]["keywords"])
    with pytest.raises(BlueprintInvalid, match="one page per primary keyword"):
        check_blueprint({**data, "pages": pages}, pages=6, mix=run.snapshot["spec"]["page_mix"],
                        keywords=run.snapshot["spec"]["keywords"])  # fmt: skip
    prompt = next(r for r in FakeProvider.calls if r.kind == "blueprint").prompt
    assert "KEYWORDS" in prompt and "догляд за волоссям (2400)" in prompt


# --- the page's SEO, end to end through the API ----------------------------------------------------------


def article_without_keywords(run):
    """The plan gives keywords by the page mix, whose key order PostgreSQL's jsonb does not keep: look, not assume."""
    with_keywords = set(PageSeo.objects.filter(page__run=run).exclude(keywords=[]).values_list("page_id", flat=True))
    return next(p for p in run.pages.filter(page_type="article") if p.pk not in with_keywords)


def test_keywords_competitors_structure_faq_text_and_qa(run, api, seo_env, settings):
    page = article_without_keywords(run)
    url = f"/api/ai-generator/pages/{page.pk}/seo/"
    assert api.post(f"{url}analyze/").status_code == 400, "no keywords yet"

    parsed = api.post(
        "/api/ai-generator/keywords/parse/",
        {"text": "догляд за волоссям;2400\nшампунь для сухого волосся"},
        format="json",
    ).json()
    r = api.put(url, {"keywords": [{**parsed[0], "primary": True}, parsed[1]]}, format="json")
    assert r.status_code == 200 and r.json()["primary"] == "догляд за волоссям"

    r = api.post(f"{url}analyze/")
    assert r.status_code == 200, r.json()
    seo = r.json()
    assert seo["state"] == "idle" and not seo["error"], seo["error"]
    urls = [c["url"] for c in seo["serp"]]
    assert len(urls) == len(set(urls)) == 8, "one row per URL, the fragment dropped, our own site left out"
    first = seo["serp"][0]
    assert first["url"] == "https://comp1.example/guide" and len(first["keywords"]) == 2
    assert [q["question"] for q in seo["questions"]] == [
        "Як часто мити волосся?",
        "Яка маска найкраща?",
        "Чи шкодить фен?",
    ]
    assert seo["keywords"][1]["volume"] == 880, "a missing volume comes from Google Ads"
    assert SerpResult.objects.count() == 2 and Decimal(seo["cost_usd"]) > 0

    before = len(seo_env)
    api.post(f"{url}analyze/")
    assert not [c for c in seo_env[before:] if "organic" in c], "SERPs are reused for a week"

    settings.SEO_MAX_COMPETITORS = 4
    assert api.put(url, {"selected_urls": urls[:5]}, format="json").status_code == 400, "up to 10 (here 4)"
    settings.SEO_MAX_COMPETITORS = 10
    assert api.put(url, {"selected_urls": ["https://elsewhere.example/"]}, format="json").status_code == 400
    api.put(url, {"selected_urls": urls[:5]}, format="json")
    seo = api.post(f"{url}competitors/").json()
    assert seo["state"] == "idle" and not seo["error"], seo["error"]
    assert [c["url"] for c in seo["competitors"]] == urls[:5], "only the selected pages are read"
    assert CompetitorPage.objects.count() <= 8
    comp = seo["competitors"][0]
    assert comp["h1"].startswith("Догляд за волоссям") and comp["words"] > 500
    assert [h["level"] for h in comp["headings"]] == [1, 2, 3, 2, 4]
    assert any(t["term"] == "маска для волосся" and t["importance"] == "must" for t in seo["terms"])

    seo = api.post(f"{url}structure/").json()
    assert not seo["error"], seo["error"]
    structure = seo["structure"]
    assert structure[0] == {"level": 1, "text": "догляд за волоссям"} and not seo["structure_approved"]
    request = [r for r in FakeProvider.calls if r.kind == "structure"][-1]
    assert (
        "PRIMARY" in request.prompt
        and "H4 Як часто" in request.prompt
        and "Sections several of them share" in request.prompt
        and "- Як вибрати шампунь (" in request.prompt
        and "шампунь для сухого волосся" in request.prompt
    )

    edited = [*structure, {"level": 3, "text": "Мій розділ"}]
    assert api.put(url, {"structure": [{"level": 2, "text": "x"}]}, format="json").status_code == 400, "H1 first"
    assert api.put(url, {"structure": [structure[0], {"level": 3, "text": "x"}]}, format="json").status_code == 400
    seo = api.put(url, {"structure": edited, "approve_structure": True, "selected_questions": ["Чи шкодить фен?"],
                        "target_words": 900}, format="json").json()  # fmt: skip
    assert seo["structure_approved"] and seo["structure_approved_by"] == "boss"

    r = api.post(f"/api/ai-generator/pages/{page.pk}/regenerate/", {}, format="json")
    assert r.status_code == 200, r.json()
    prompt = [c for c in FakeProvider.calls if c.kind == "content"][-1].prompt
    assert "SEO BRIEF" in prompt and "APPROVED STRUCTURE" in prompt and "H3: Мій розділ" in prompt
    assert "Чи шкодить фен?" in prompt and "about 900 words" in prompt and "маска для волосся (" in prompt

    seo = api.get(url).json()
    checks = {c["code"]: c for c in seo["qa"]["checks"]}
    assert checks["structure"]["ok"], checks["structure"]
    assert checks["primary_title"]["ok"] and checks["faq"]["ok"]
    assert "terms" in checks and seo["qa"]["terms"], "the text is checked against the TF-IDF terms"
    assert not checks["length"]["ok"], "the fake text is far shorter than 900 words"
    rows = {k["keyword"]: k for k in seo["qa"]["keywords"]}
    assert rows["догляд за волоссям"]["title"] and rows["догляд за волоссям"]["primary"]
    assert 0 <= seo["qa"]["score"] <= 100 and seo["terms"][0]["count"] >= 0

    # an edit that drops an approved heading is caught, and changing the structure voids its approval
    detail = api.get(f"/api/ai-generator/pages/{page.pk}/").json()
    content = detail["revisions"][0]["content"]
    content["blocks"] = [b for b in content["blocks"] if b["text"] != "Мій розділ"]
    api.patch(
        f"/api/ai-generator/pages/{page.pk}/",
        {"content": content, "base_revision": detail["current_revision"]},
        format="json",
    )
    checks = {c["code"]: c for c in api.get(url).json()["qa"]["checks"]}
    assert not checks["structure"]["ok"] and "Мій розділ" in checks["structure"]["message"]
    assert not api.put(url, {"structure": structure}, format="json").json()["structure_approved"]


def test_competitor_pages_off_the_public_internet_are_skipped(run, api, monkeypatch):
    CompetitorPage.objects.all().delete()  # the run's own SEO step read them while they were "public"
    monkeypatch.setattr(fetch, "public_host", lambda host: False)
    page = article_without_keywords(run)
    url = f"/api/ai-generator/pages/{page.pk}/seo/"
    api.put(url, {"keywords": [{"keyword": "догляд за волоссям"}]}, format="json")
    seo = api.post(f"{url}analyze/").json()
    assert seo["serp"] and all(c["error"] == "the host is not on the public internet" for c in seo["serp"])
    assert seo["selected_urls"] == seo["competitors"] == seo["terms"] == [], "nothing unreadable is chosen"


def test_a_redirect_into_the_private_network_is_refused(monkeypatch):
    monkeypatch.setattr(fetch, "public_host", lambda host: host == "public.example")
    transport = httpx.MockTransport(lambda r: httpx.Response(302, headers={"location": "http://10.0.0.5/admin"}))
    monkeypatch.setattr(http, "TRANSPORT_OVERRIDE", transport)
    with pytest.raises(fetch.FetchFailed, match="not on the public internet"):
        fetch.download("https://public.example/page")


def test_public_host_refuses_private_and_loopback_addresses():
    from apps.seo.fetch import public_host

    assert not public_host("127.0.0.1") and not public_host("10.0.60.10") and not public_host("localhost")


def test_the_connection_goes_to_the_checked_address_not_a_rebound_one(monkeypatch):
    """DNS rebinding: public when checked, private a moment later. The socket opens to a checked address only."""
    import socket

    import httpcore

    answers = iter(["93.184.215.14", "10.0.0.5"])

    def resolve(host, port, *args, **kwargs):
        return [(socket.AF_INET, socket.SOCK_STREAM, 6, "", (next(answers), port))]

    opened = []
    monkeypatch.setattr(http, "TRANSPORT_OVERRIDE", None)
    monkeypatch.setattr(socket, "getaddrinfo", resolve)
    monkeypatch.setattr(httpcore.SyncBackend, "connect_tcp", lambda self, host, port, *a, **k: opened.append(host))
    assert fetch.public_address("rebind.example", 80) == "93.184.215.14", "the check sees a public address"
    with pytest.raises(httpx.ConnectError, match="not on the public internet"):
        httpx.Client(transport=fetch.public_transport()).get("http://rebind.example/")
    assert opened == [], "no socket to the private address"

    monkeypatch.setattr(socket, "getaddrinfo", lambda host, port, *a, **k: [(2, 1, 6, "", ("93.184.215.14", port))])
    with pytest.raises(AttributeError):  # the fake socket is not a stream: the address is what matters
        httpx.Client(transport=fetch.public_transport()).get("https://public.example/")
    assert opened == ["93.184.215.14"]


# --- technical SEO of a build ----------------------------------------------------------------------------


def test_a_preview_is_audited_and_carries_schema_org(run, admin):
    from apps.aigen.services import approve_pages, build_preview

    approve_pages([(p, p.current_revision_id) for p in run.pages.filter(current_revision__isnull=False)], admin)
    release = build_preview(run, admin)
    assert release.seo_audit["pages"] == 6 and release.seo_audit["errors"] == [], release.seo_audit
    home = release.build_path and open(f"{release.build_path}/index.html", encoding="utf-8").read()
    data = json.loads(home.split('<script type="application/ld+json">')[1].split("</script>")[0])
    assert {"Organization", "WebSite"} <= {n["@type"] for n in data["@graph"]}


def test_the_audit_finds_broken_links_noindex_and_missing_hreflang_targets(tmp_path):
    base = "https://site.test"
    (tmp_path / "a").mkdir()
    (tmp_path / "robots.txt").write_text("User-agent: *\nDisallow: /\n")
    (tmp_path / "sitemap.xml").write_text(
        f"<urlset><url><loc>{base}/</loc></url><url><loc>{base}/gone/</loc></url></urlset>"
    )
    (tmp_path / "index.html").write_text(
        f'<html><head><title>Home</title><meta name="description" content="{"x" * 80}">'
        f'<link rel="canonical" href="{base}/"><link rel="alternate" hreflang="en" href="{base}/a/">'
        '<script type="application/ld+json">{oops</script></head>'
        '<body><h1>Home</h1><h3>skip</h3><a href="/missing/">x</a><img src="/i.png"></body></html>'
    )
    (tmp_path / "a" / "index.html").write_text(
        '<html><head><title>A</title><meta name="robots" content="noindex"></head><body></body></html>'
    )
    found = technical.audit(tmp_path, base)
    errors = " | ".join(found["errors"])
    for expected in ("closes the whole site", "/gone/, which does not exist", "/: broken link to /missing/",
                     "/a/: noindex", "/a/: no H1", "/a/: no canonical", "/a/: not in the sitemap",
                     "/: invalid JSON-LD", "hreflang en → /a/ has no link back",
                     "/a/: no meta description"):  # fmt: skip
        assert expected in errors, (expected, found["errors"])
    warnings = " | ".join(found["warnings"])
    assert "skip a level" in warnings and "without alt text" in warnings and "does not name the sitemap" in warnings


# --- settings ---------------------------------------------------------------------------------------------


def test_dataforseo_settings_keep_the_password_and_check_the_balance(api):
    r = api.put("/api/settings/dataforseo/", {"login": "me@x", "password": "p4ss"}, format="json")
    assert r.status_code == 200 and r.json()["login"] == "me@x" and "p4ss" not in json.dumps(r.json())
    assert api.put("/api/settings/dataforseo/", {"login": "only"}, format="json").status_code == 400
    check = api.post("/api/settings/dataforseo/check/").json()["last_check"]
    assert check["ok"] and check["balance"] == 42.5
    staff = User.objects.create_user("ed", password="x", is_staff=True)
    other = APIClient()
    other.force_authenticate(staff)
    assert other.get("/api/settings/dataforseo/").status_code == 403


def test_a_stage_whose_job_died_frees_the_page(run, api):
    from apps.core.jobs import create_job
    from apps.core.models import Job
    from apps.seo.services import of

    page = run.pages.first()
    seo = of(page)
    job = create_job("seo_page", seo, params={"stage": "pages"})
    Job.objects.filter(pk=job.pk).update(status=Job.Status.FAILED, error="interrupted: no heartbeat")
    PageSeo.objects.filter(pk=seo.pk).update(state=PageSeo.State.PAGES, job=job)
    r = api.get(f"/api/ai-generator/pages/{page.pk}/seo/").json()
    assert r["state"] == "idle" and "no heartbeat" in r["error"]


def test_the_run_researches_waits_for_the_structures_then_writes(make_site, admin):
    site = make_site("wait.test")
    spec = GenerationSpec.objects.create(
        site=site, owner=admin, brand_name="Hair Notes", topic="догляд за волоссям", page_target=6,
        primary_locale="uk-UA", countries=["UA"], keywords=[{"keyword": "догляд за волоссям", "volume": 2400}],
    )  # fmt: skip
    run = services.start_run(spec, admin, "k")
    run.refresh_from_db()
    steps = dict(run.job.steps.values_list("name", "output"))
    assert steps["seo"] == {"halted": "waiting for the structures to be reviewed"}
    assert run.status == "awaiting_structure_review" and not run.pages.filter(current_revision__isnull=False).exists()
    home = run.pages.get(page_type="home")
    seo = PageSeo.objects.get(page=home)
    assert seo.structure and not seo.structure_approved, "Claude's structure waits for the operator"
    assert seo.competitors and seo.terms["terms"] and 0 < len(seo.selected_questions) <= 5

    services.continue_run(run, admin)
    run.refresh_from_db()
    seo.refresh_from_db()
    assert run.status == "draft_ready" and seo.structure_approved_by == admin
    home.refresh_from_db()
    content = home.current_revision.content
    assert content["title"] == seo.structure[0]["text"] == "догляд за волоссям"
    assert any(b["type"] == "faq" for b in content["blocks"]) and home.qa["seo"]["score"] > 0
    prompt = next(r.prompt for r in FakeProvider.calls if r.kind == "content" and "догляд за волоссям" in r.prompt)
    assert "APPROVED STRUCTURE" in prompt
    assert any(row["step"] == "seo_structure" and row["calls"] == 1 for row in run.estimate["steps"])


def test_the_sites_research_before_generation_decides_the_pages_competitors(make_site, admin, api, seo_env):
    site = make_site("research.test")
    spec = {"brand_name": "Hair Notes", "topic": "догляд за волоссям", "primary_locale": "uk-UA", "countries": ["UA"],
            "page_target": 6, "keywords": [{"keyword": "догляд за волоссям", "volume": 2400},
                                           {"keyword": "шампунь для сухого волосся"}]}  # fmt: skip
    assert api.put(f"/api/ai-generator/sites/{site.pk}/spec/", spec, format="json").status_code == 201
    url = f"/api/ai-generator/sites/{site.pk}/research/"
    assert api.post(f"{url}competitors/").status_code == 400, "nothing chosen yet"

    r = api.post(f"{url}analyze/").json()
    assert r["state"] == "idle" and not r["error"], r["error"]
    words = {c["url"]: (c["words"], c["error"]) for c in r["serp"]}
    assert words["https://comp1.example/guide"][0] > 500, "every result's word count, before anything is chosen"
    assert words["https://ai.test/own"] == (0, "the host is not on the public internet")
    urls = [c["url"] for c in r["serp"]]
    assert len(urls) == len(set(urls)) == 9 and r["serp"][0]["keywords"][1]["keyword"] == "шампунь для сухого волосся"
    assert r["keywords"][1]["volume"] == 880, "the site's list gets Google Ads volumes"
    assert GenerationSpec.objects.get(site=site).keywords[1]["volume"] == 880

    chosen = ["https://comp2.example/guide", "https://comp3.example/guide", "https://comp8.example/a"]
    r = api.put(url, {"selected_urls": chosen, "selected_questions": ["Чи шкодить фен?"]}, format="json").json()
    assert r["selected_urls"] == chosen
    assert api.put(url, {"structure": []}, format="json").status_code == 400, "a site has no structure"
    r = api.post(f"{url}competitors/").json()
    assert [c["url"] for c in r["competitors"]] == chosen and r["terms"] and r["terms_info"]["competitors"] == 3
    assert r["terms_info"]["competitors"] == 3, "only the chosen pages are analysed"

    before = len(seo_env)
    run = api.post(f"/api/ai-generator/sites/{site.pk}/runs/", {"idempotency_key": "r1"}, format="json").json()
    assert run["status"] == "awaiting_structure_review"
    assert not [c for c in seo_env[before:] if "organic" in c or ".example" in c], (
        "the research is reused, not paid again"
    )
    pages = {p.page.logical_id: p for p in PageSeo.objects.select_related("page").exclude(keywords=[])}
    for seo in pages.values():
        assert seo.selected_urls and set(seo.selected_urls) <= set(chosen), (seo.page, seo.selected_urls)
    shampoo = next(p for p in pages.values() if p.primary == "шампунь для сухого волосся")
    hair = next(p for p in pages.values() if p.primary == "догляд за волоссям")
    assert shampoo.selected_questions == ["Чи шкодить фен?"] and hair.selected_questions == []
    assert set(hair.selected_urls) == {"https://comp2.example/guide", "https://comp3.example/guide"}

    run = api.post(f"/api/ai-generator/runs/{run['id']}/continue/").json()
    assert run["status"] == "draft_ready"
    assert all(p["seo"]["structure"] == "approved" for p in run["pages"] if p["seo"])


def test_without_dataforseo_the_run_writes_from_keywords_alone(make_site, admin):
    DataForSeoAccount.current().delete()
    site = make_site("plain.test")
    spec = GenerationSpec.objects.create(
        site=site, owner=admin, brand_name="B", topic="кава", page_target=5, primary_locale="uk-UA",
        countries=["UA"], keywords=[{"keyword": "кава вдома", "volume": 10}],
    )  # fmt: skip
    run = services.start_run(spec, admin, "k")
    run.refresh_from_db()
    assert run.status == "draft_ready"
    assert run.job.steps.get(name="seo").output == {"skipped": "DataForSEO is not set up"}
    prompt = next(r.prompt for r in FakeProvider.calls if r.kind == "content" and "кава вдома" in r.prompt)
    assert "Primary keyword: “кава вдома”" in prompt and "APPROVED STRUCTURE" not in prompt


def test_the_builtin_builder_renders_every_feature_and_other_engines_stay_pluggable(make_site, admin):
    """Jinja is the one engine: Look + design instructions, two locales, the SEO structure down to H4, FAQ,
    Schema.org, a clean technical audit; Astro/Hugo stay registered but refuse to build or to be chosen."""
    from django.core.exceptions import ValidationError

    from apps.aigen.builder import BUILDERS, BuilderUnavailable, get_builder
    from apps.aigen.services import approve_pages, build_preview, regenerate
    from apps.aigen.validation import validate_spec
    from apps.seo.services import of, update

    site = make_site("full.test")
    spec = GenerationSpec.objects.create(
        site=site, owner=admin, brand_name="Kava", topic="кава вдома", page_target=5, primary_locale="uk-UA",
        extra_locales=["en-US"], countries=["UA"], design_brief="deep green, serif headings",
        keywords=[{"keyword": "кава вдома", "volume": 1300}],
    )  # fmt: skip
    run = services.start_run(spec, admin, "full")
    run.refresh_from_db()
    home = run.pages.get(page_type="home", locale="uk-UA")
    seo = of(home)
    structure = [
        {"level": 1, "text": "кава вдома"},
        {"level": 2, "text": "Як обрати зерно"},
        {"level": 3, "text": "Помел"},
        {"level": 4, "text": "Для турки"},
    ]
    PageSeo.objects.filter(pk=seo.pk).update(questions=[{"question": "Скільки кави на чашку?", "keywords": []}])
    seo.refresh_from_db()
    update(
        seo,
        {"structure": structure, "approve_structure": True, "selected_questions": ["Скільки кави на чашку?"]},
        admin,
    )
    regenerate(home, admin)
    for page in run.pages.filter(locale="en-US"):
        regenerate(page, admin)  # translations follow the new source
    approve_pages([(p, p.current_revision_id) for p in run.pages.filter(current_revision__isnull=False)], admin)
    release = build_preview(run, admin)

    assert release.manifest["builder"] == "jinja" and release.manifest["locales"] == ["uk-UA", "en-US"]
    assert release.problems == [] and release.seo_audit["errors"] == [], release.seo_audit
    html = open(f"{release.build_path}/index.html", encoding="utf-8").read()
    assert "<h1>кава вдома</h1>" in html and "<h3>Помел</h3>" in html and "<h4>Для турки</h4>" in html
    assert 'hreflang="en-US"' in html and 'hreflang="x-default"' in html and 'rel="canonical"' in html
    assert '"FAQPage"' in html, "the selected questions became a FAQ block and its Schema.org"
    assert run.look_adaptations.get().tokens["primary_color"] == "#1f5f4a"
    css = "".join(p.read_text(encoding="utf-8") for p in Path(release.build_path).rglob("*.css"))
    assert "#1f5f4a" in css, "the design instructions reached the theme"

    assert set(BUILDERS) == {"jinja", "astro", "hugo"}
    for engine in ("astro", "hugo"):
        with pytest.raises(BuilderUnavailable):
            get_builder(engine).build({}, release.build_path)
        spec.builder = engine
        assert "builder" in validate_spec(spec)
    with pytest.raises(ValidationError):
        spec.full_clean()


def test_a_brief_like_seoticas_engine_urls_analysis_structure_and_terms(make_site, admin, api, seo_env):
    """Search engine (city, language, device, Google domain), the top 30 with snippets and the operator's own
    URLs, the analysis' metrics and structure targets, grouped headings, and a term plan that reaches Claude."""
    site = make_site("brief.test")
    spec = {"brand_name": "Hair Notes", "topic": "догляд за волоссям", "primary_locale": "uk-UA", "countries": ["UA"],
            "page_target": 6, "keywords": [{"keyword": "догляд за волоссям", "volume": 2400}]}  # fmt: skip
    api.put(f"/api/ai-generator/sites/{site.pk}/spec/", spec, format="json")
    found = api.get("/api/ai-generator/seo/locations/?q=kyiv").json()
    assert found == [{"code": 1012, "name": "Kyiv,Kyiv city,Ukraine", "kind": "City", "country": "UA"}]
    assert api.get("/api/ai-generator/seo/locations/?q=ukr").json()[0]["kind"] == "Country", "countries first"

    url = f"/api/ai-generator/sites/{site.pk}/research/"
    engine = {"location_code": 1012, "language_code": "uk", "device": "mobile", "se_domain": "google.com.ua"}
    r = api.put(url, engine, format="json").json()
    assert r["location_name"] == "Kyiv,Kyiv city,Ukraine" and r["device"] == "mobile" and "uk" in r["languages"]
    assert api.put(url, {"se_domain": "evil.example"}, format="json").status_code == 400
    assert api.put(url, {"location_code": 999}, format="json").status_code == 400

    r = api.post(f"{url}analyze/").json()
    task = next(t for t in SENT_TASKS if t["keyword"] == "догляд за волоссям")
    assert (task["location_code"], task["device"], task["se_domain"], task["depth"]) == (
        1012,
        "mobile",
        "google.com.ua",
        30,
    )
    assert SerpResult.objects.get().device == "mobile" and r["depth"] == 30

    r = api.put(url, {"add_urls": ["https://comp9.example/mine", "ftp://x"]}, format="json")
    assert r.status_code == 400, "not a page address"
    r = api.put(url, {"add_urls": ["https://comp9.example/mine"]}, format="json").json()
    assert r["serp"][-1] == {"url": "https://comp9.example/mine", "domain": "comp9.example", "title": "",
                             "description": "", "position": None, "keywords": [], "manual": True}  # fmt: skip
    chosen = ["https://comp1.example/guide", "https://comp2.example/guide", "https://comp9.example/mine"]
    api.put(url, {"selected_urls": chosen}, format="json")
    r = api.post(f"{url}competitors/").json()
    assert r["progress"] == {"total": 3, "done": 3, "failed": 0}
    row = r["competitors"][0]
    assert row["stats"]["h2"] == 2 and row["stats"]["images"] == 1 and row["stats"]["lists"] == 1
    assert 0 < row["stats"]["readability"] <= 100 and row["stats"]["grade"] > 0 and row["seo_score"] >= 70
    assert r["targets"]["pages"] == 3 and r["targets"]["h2"] == {"median": 2, "range": [2, 2]}
    assert r["targets"]["lists_on"] == 3 and r["targets"]["tables_on"] == 0
    group = next(g for g in r["groups"] if g["text"] == "Як вибрати шампунь")
    assert group["competitors"] == 3 and group["level"] == 2
    term = next(t for t in r["terms"] if t["term"] == "маска для волосся")
    assert len(term["counts"]) == 3 and term["tfidf"] > 0 and 0 < term["percentile"] <= 100 and term["typical"] >= 1

    avoided = next(t for t in r["terms"] if t["key"] != term["key"] and t["importance"] != "lsi")
    plan = {term["key"]: 4, avoided["key"]: 0}
    dropped = next(t for t in r["terms"] if t["key"] not in plan and t["importance"] != "lsi")
    excluded = [dropped["key"]]
    r = api.put(url, {"term_plan": plan, "excluded_terms": excluded}, format="json").json()
    assert next(t for t in r["terms"] if t["term"] == "маска для волосся")["count"] == 4, "your usage = the plan"
    assert api.put(url, {"term_plan": {"unknown": 1}}, format="json").status_code == 400

    run = api.post(f"/api/ai-generator/sites/{site.pk}/runs/", {"idempotency_key": "b"}, format="json").json()
    run_obj = GenerationRun.objects.get(pk=run["id"])
    home = PageSeo.objects.select_related("page").get(page__page_type="home")
    assert home.device == "mobile" and home.se_domain == "google.com.ua" and home.excluded_terms == excluded
    assert "https://comp9.example/mine" in home.selected_urls, "the operator's own URL reaches every page"
    page = api.get(f"/api/ai-generator/pages/{home.page_id}/seo/").json()
    assert page["groups"] and isinstance(page["missing_sections"], list)
    PageSeo.objects.filter(pk=home.pk).update(term_plan=plan)
    api.post(f"/api/ai-generator/runs/{run['id']}/continue/")
    prompts = {c.context.get("id"): c.prompt for c in FakeProvider.calls if c.kind == "content"}
    prompt = prompts[home.page.logical_id]
    assert "маска для волосся (about 4)" in prompt and f"{avoided['term']} (avoid)" in prompt
    terms_lines = [line for line in prompt.split("\n") if line.startswith(("MUST terms", "More terms"))]
    listed = [x.rsplit(" (", 1)[0] for line in terms_lines for x in line.split(": ", 1)[1].split("; ")]
    assert dropped["term"] not in listed and "маска для волосся" in listed, "an excluded term is left out"
    article = next(
        p
        for p in run_obj.pages.all()
        if p.page_type == "article" and not PageSeo.objects.filter(page=p).exclude(keywords=[]).exists()
    )
    assert "MUST terms" in prompts[article.logical_id], "an article without keywords still gets the site's terms"
    article.refresh_from_db()
    assert article.qa["seo"]["terms"], "and is checked against them"
    legal = next(p for p in run_obj.pages.all() if p.page_type == "legal")
    assert "SEO BRIEF" not in prompts[legal.logical_id], "no topic terms on a page about the site itself"
    checked = {t["term"]: t for t in PageSeo.objects.get(pk=home.pk).page.qa["seo"]["terms"]}
    assert dropped["term"] not in checked, "the QA checks the terms the brief asked for"
    assert checked["маска для волосся"]["range"] == [3, 5] and checked[avoided["term"]]["range"] == [0, 0]
