"""AI Generator: spec rules, blueprint, provider failures, batches, budget, editorial gates, build, deploy."""

import re
from decimal import Decimal
from pathlib import Path

import pytest
from django.contrib.auth.models import Permission, User
from django.core.exceptions import PermissionDenied, ValidationError

from apps.aigen import services
from apps.aigen.builder import styled_look
from apps.aigen.models import (
    GeneratedPage,
    GenerationRun,
    GenerationSpec,
    Immutable,
    PageRevision,
    PromptPreset,
    PromptVersion,
    SiteRelease,
    UsageRecord,
)
from apps.aigen.providers import FakeProvider, ProviderError
from apps.aigen.validation import (
    check_blueprint,
    default_mix,
    slugify,
    unique_slugs,
    validate_spec,
    validate_tokens,
)
from apps.builder.look import Look
from apps.core.jobs import create_job, run_job
from apps.core.models import AuditLog, Job
from apps.sites.models import Site

pytestmark = pytest.mark.django_db
R = GenerationRun.Status


@pytest.fixture(autouse=True)
def aigen(settings, tmp_path):
    settings.AIGEN_PROVIDER = "fake"
    settings.AIGEN_PREVIEW_ROOT = tmp_path / "previews"
    settings.AIGEN_BATCH_MIN_PAGES = 1000
    FakeProvider.reset()
    yield
    FakeProvider.reset()


@pytest.fixture
def admin(db):
    return User.objects.create_superuser("boss", password="x")


@pytest.fixture
def editor(db):
    user = User.objects.create_user("ed", password="x", is_staff=True)
    user.user_permissions.add(Permission.objects.get(codename="approve_content"))
    return User.objects.get(pk=user.pk)


@pytest.fixture
def spec_for(make_site, admin):
    def _make(name="ai.test", **fields):
        site = make_site(name)
        values = {
            "brand_name": "Hair Notes",
            "topic": "догляд за волоссям",
            "audience": "дорослі",
            "page_target": 10,
            "primary_locale": "uk-UA",
            "countries": ["UA"],
            "budget_cap_usd": Decimal("20"),
        }
        values.update(fields)
        return GenerationSpec.objects.create(site=site, owner=admin, **values)

    return _make


def run_for(spec, user, key="k1") -> GenerationRun:
    run = services.start_run(spec, user, key)
    run.refresh_from_db()
    return run


def approve_all(run, user):
    pages = list(run.pages.filter(current_revision__isnull=False))
    services.approve_pages([(p, p.current_revision_id) for p in pages], user)


# --- 1. regression ---------------------------------------------------------------------------------------


def test_sites_without_a_generator_build_and_launch_as_before(make_site, monkeypatch):
    from apps.deploy import services as deploy

    site = make_site()
    called = []
    real = deploy.build_site
    monkeypatch.setattr(deploy, "build_site", lambda s, *a: called.append(s.pk) or real(s, *a))
    job = create_job("launch_site", site)
    assert run_job(job.pk).status == Job.Status.SUCCEEDED
    assert called == [site.pk], "a site without an AI spec is built by the starter builder, unchanged"
    assert not GenerationRun.objects.exists()


def test_an_ai_sites_brand_profile_needs_no_cosmetic_niche(spec_for, admin):
    from rest_framework.test import APIClient

    site = spec_for().site
    site.brand.delete()  # the fixture's site comes with a starter brand profile
    api = APIClient()
    api.force_authenticate(admin)
    assert api.get(f"/api/sites/{site.pk}/").json()["has_ai"] is True
    brand = {"brand_name": "Plinko ES", "market": "ES", "locale": "es"}
    r = api.put(f"/api/sites/{site.pk}/brand/", brand, format="json")
    assert r.status_code == 200 and r.json()["cosmetic_niche"] == "", r.json()


# --- 2. spec and blueprint rules ------------------------------------------------------------------------


@pytest.mark.parametrize("pages,ok", [(2, False), (3, True), (100, True), (101, False)])
def test_page_count_is_3_to_100(spec_for, pages, ok):
    spec = spec_for(page_target=pages)
    assert ("page_target" not in validate_spec(spec)) is ok


def test_locales_must_be_bcp47_and_listed_once(spec_for):
    spec = spec_for(extra_locales=["en", "en"])
    assert "extra_locales" in validate_spec(spec)
    spec.extra_locales = ["english"]
    assert "extra_locales" in validate_spec(spec)
    spec.extra_locales = ["uk-UA"]
    assert "extra_locales" in validate_spec(spec)
    spec.extra_locales = ["en-US", "pl"]
    assert validate_spec(spec) == {}


def test_page_mix_must_add_up_and_keep_legal_pages(spec_for):
    spec = spec_for(page_target=6, page_mix={"home": 1, "about": 1, "article": 4})
    assert "legal" in validate_spec(spec)["page_mix"]
    spec.page_mix = {"home": 1, "about": 1, "legal": 1, "article": 2}
    assert "add up" in validate_spec(spec)["page_mix"]
    assert default_mix(3, False) == {"home": 1, "about": 1, "legal": 1, "category": 0, "article": 0}
    spec.page_target, spec.page_mix = 3, default_mix(3, False)
    assert validate_spec(spec) == {}, "home, about and the privacy policy are a site"
    assert default_mix(5, False) == {"home": 1, "about": 1, "legal": 1, "category": 0, "article": 2}
    assert sum(default_mix(100, True).values()) == 100


def test_astro_and_hugo_are_refused_until_their_adapters_exist(spec_for):
    assert "builder" in validate_spec(spec_for(builder="astro"))


def test_slugs_are_transliterated_unique_and_never_reserved():
    assert slugify("Основи догляду за волоссям") == "osnovy-dohliadu-za-volossiam"
    assert slugify("Ünïcødé  Tést!") == "unicode-test"
    out = unique_slugs([("a", "Care"), ("b", "care"), ("c", "CARE"), ("d", "sitemap.xml")], {"sitemap-xml"})
    assert out == {"a": "care", "b": "care-2", "c": "care-3", "d": "sitemap-xml-2"}


def _bp(mix, **override):
    from apps.aigen.providers import fake_blueprint

    data = fake_blueprint({"mix": mix, "topic": "t"})
    data.update(override)
    return data


def test_blueprint_needs_exactly_the_requested_pages():
    mix = default_mix(10, False)
    assert len(check_blueprint(_bp(mix), pages=10, mix=mix)["pages"]) == 10
    bad = _bp(mix)
    bad["pages"] = bad["pages"][:-1]
    with pytest.raises(Exception, match="exactly 10"):
        check_blueprint(bad, pages=10, mix=mix)
    dup = _bp(mix)
    dup["pages"][2]["id"] = dup["pages"][3]["id"]
    with pytest.raises(Exception, match="repeat"):
        check_blueprint(dup, pages=10, mix=mix)


def test_an_invalid_blueprint_is_repaired_then_left_for_review(spec_for, admin):
    FakeProvider.script = ["bad_blueprint"]
    run = run_for(spec_for(), admin)
    assert run.status == R.DRAFT_READY, run.error
    assert "Fix exactly these problems" in FakeProvider.calls[1].prompt

    FakeProvider.reset()
    FakeProvider.script = ["bad_blueprint"] * 3
    run = run_for(spec_for("other.test"), admin, key="k2")
    assert run.status == R.AWAITING_BLUEPRINT
    assert run.blueprint().data["_problems"]
    assert not run.pages.exists()
    with pytest.raises(ValidationError):
        services.continue_run(run, admin)  # an invalid plan cannot go on
    fixed = _bp(run.snapshot["spec"]["page_mix"])
    services.save_blueprint(run, fixed, admin)
    services.continue_run(run, admin)
    run.refresh_from_db()
    assert run.status == R.DRAFT_READY and run.pages.count() == 10


def test_review_blueprint_stops_before_any_page_is_written(spec_for, admin):
    run = run_for(spec_for(review_blueprint=True), admin)
    assert run.status == R.AWAITING_BLUEPRINT and len(FakeProvider.calls) == 1
    data = dict(run.blueprint().data)
    data["pages"][1]["title"] = "Edited by the operator"
    services.save_blueprint(run, data, admin)
    services.continue_run(run, admin)
    run.refresh_from_db()
    assert run.status == R.DRAFT_READY
    assert (
        run.pages.get(logical_id=data["pages"][1]["id"]).current_revision.content["title"] == "Edited by the operator"
    )


# --- 3. Claude: failures, batches, accounting -----------------------------------------------------------


def test_a_10_page_draft_with_revisions_qa_and_costs(spec_for, admin):
    run = run_for(spec_for(), admin)
    assert run.status == R.DRAFT_READY, run.error
    assert run.pages.count() == 10
    assert all(p.current_revision for p in run.pages.all())
    assert all(p.qa.get("revision") == p.current_revision_id for p in run.pages.all())
    assert UsageRecord.objects.filter(run=run).count() == 11  # blueprint + 10 pages
    assert run.cost_usd > 0 and run.input_tokens > 0 and run.cache_read_tokens > 0
    assert run.snapshot["prompts"]["content"] == PromptPreset.objects.get(purpose="content").published().pk


def test_a_429_waits_and_resumes_without_paying_twice(spec_for, admin):
    FakeProvider.script = [None, ProviderError("rate limited", transient=True, retry_after=30)]
    FakeProvider.script[0] = lambda r: __import__("apps.aigen.providers", fromlist=["x"]).fake_blueprint(r.context)
    run = run_for(spec_for(), admin)
    assert run.job.status == Job.Status.WAITING and run.retry_count == 1
    run_job(run.job.pk)
    run.refresh_from_db()
    assert run.status == R.DRAFT_READY
    assert UsageRecord.objects.filter(run=run, step="blueprint").count() == 1
    assert run.retry_count == 0


def test_a_permanent_error_fails_the_run(spec_for, admin):
    FakeProvider.script = [ProviderError("400 bad request", transient=False)]
    run = run_for(spec_for(), admin)
    assert run.status == R.FAILED and "400" in run.error


def test_invalid_page_json_is_retried_then_left_for_review(spec_for, admin, settings):
    from apps.aigen.providers import fake_blueprint, fake_content

    settings.AIGEN_PAGE_ATTEMPTS = 2

    def answer(r):
        if r.kind == "blueprint":
            return fake_blueprint(r.context)
        return None if r.context.get("id") == "about" else fake_content(r.context)

    FakeProvider.script = [answer] * 30
    run = run_for(spec_for(), admin)
    assert run.status == R.DRAFT_READY
    failed = run.pages.get(logical_id="about")
    assert failed.status == GeneratedPage.Status.QA_FAILED and failed.current_revision is None
    assert failed.attempts == 2 and "not valid JSON" in failed.error
    assert sum(r.context.get("id") == "about" for r in FakeProvider.calls) == 2


def test_a_crash_after_the_call_reuses_the_paid_answer(spec_for, admin, monkeypatch):
    real = services.accept
    state = {"crashed": False}

    def crash_once(run, page, data, **kw):
        if not state["crashed"]:
            state["crashed"] = True
            raise RuntimeError("worker died after the call")
        return real(run, page, data, **kw)

    monkeypatch.setattr(services.pipeline, "accept", crash_once)
    run = run_for(spec_for(), admin)
    assert run.status == R.FAILED
    calls_before = len(FakeProvider.calls)
    services.resume(run, admin)
    run.refresh_from_db()
    assert run.status == R.DRAFT_READY, run.error
    assert len(FakeProvider.calls) - calls_before == 9, "the crashed page's answer came from the ledger"
    assert UsageRecord.objects.filter(run=run, step="content").count() == 10


def test_the_same_idempotency_key_starts_one_run(spec_for, admin):
    spec = spec_for()
    first = services.start_run(spec, admin, "same")
    assert services.start_run(spec, admin, "same").pk == first.pk
    assert GenerationRun.objects.count() == 1


def test_batches_match_results_by_id_and_retry_partial_failures(spec_for, admin, settings):
    settings.AIGEN_BATCH_MIN_PAGES = 1
    spec = spec_for(extra_locales=["en-US"])
    FakeProvider.polls_until_ended = 2
    run = run_for(spec, admin)
    assert run.job.status == Job.Status.WAITING and run.batch_id  # submitted, polling
    first = run.batch_id
    some = list(run.pages.filter(locale="uk-UA").order_by("position"))[:2]
    FakeProvider.batch_failures = {f"p{p.pk}-a0-r0" for p in some}
    for _ in range(12):
        if run_job(run.job.pk).status == Job.Status.SUCCEEDED:
            break
    run.refresh_from_db()
    assert run.status == R.DRAFT_READY, run.error
    assert run.batch_id == "" and len(FakeProvider.batches) >= 3 and first in FakeProvider.batches
    assert all(p.current_revision for p in run.pages.all())
    assert all(u.batch_id for u in UsageRecord.objects.filter(run=run).exclude(step="blueprint"))
    usd = UsageRecord.objects.filter(run=run, step="batch").first().cost_usd
    assert usd == services.cost(
        run.snapshot["model"],
        **{
            k: getattr(UsageRecord.objects.filter(run=run, step="batch").first(), f)
            for k, f in (
                ("input_tokens", "input_tokens"),
                ("output_tokens", "output_tokens"),
                ("cache_read", "cache_read_tokens"),
                ("cache_write", "cache_write_tokens"),
            )
        },
        batch=True,
    )


# --- budget, pause, cancel ------------------------------------------------------------------------------


def test_the_budget_cap_pauses_and_a_higher_cap_resumes(spec_for, admin, monkeypatch):
    # the estimate is generous on purpose; the guard before each call is what stops spending
    real = services.estimate
    monkeypatch.setattr(services.runs, "estimate", lambda spec: {**real(spec), "within_budget": True})
    run = run_for(spec_for(budget_cap_usd=Decimal("0.12")), admin)
    assert run.status == R.PAUSED_BUDGET, run.error
    assert run.cost_usd <= Decimal("0.12") and "cap" in run.error
    written = run.pages.filter(current_revision__isnull=False).count()
    assert 0 < written < 10
    with pytest.raises(ValidationError, match="above what is spent"):
        services.resume(run, admin, budget_cap=run.cost_usd)
    services.resume(run, admin, budget_cap=Decimal("10"))
    run.refresh_from_db()
    assert run.status == R.DRAFT_READY and run.snapshot["spec"]["budget_cap_usd"] == "10"
    assert run.pages.filter(current_revision__isnull=False).count() == 10


def test_an_estimate_over_the_cap_is_refused_before_spending(spec_for, admin):
    spec = spec_for(budget_cap_usd=Decimal("0.01"))
    est = services.estimate(spec)
    assert est["is_estimate"] and not est["within_budget"] and est["localized_urls"] == 10
    with pytest.raises(ValidationError, match="over the budget"):
        services.start_run(spec, admin, "k")
    assert not FakeProvider.calls


def test_pause_resume_and_cancel(spec_for, admin, monkeypatch):
    real = services.accept

    def pause_after_first(run, page, data, **kw):
        ok = real(run, page, data, **kw)
        GenerationRun.objects.filter(pk=run.pk).update(pause_requested=True)
        return ok

    monkeypatch.setattr(services.pipeline, "accept", pause_after_first)
    run = run_for(spec_for(), admin)
    assert run.status == R.PAUSED and run.job.status == Job.Status.WAITING
    assert run.pages.filter(current_revision__isnull=False).count() == 1
    monkeypatch.setattr(services.pipeline, "accept", real)
    services.resume(run, admin)
    run.refresh_from_db()
    assert run.status == R.DRAFT_READY

    run2 = run_for(spec_for("two.test", review_blueprint=True), admin, key="k2")
    services.cancel(run2, admin)
    run2.refresh_from_db()
    assert run2.status == R.CANCELLED
    with pytest.raises(ValidationError):
        services.continue_run(run2, admin)


def test_cancel_during_a_batch_cancels_it(spec_for, admin, settings):
    settings.AIGEN_BATCH_MIN_PAGES = 1
    FakeProvider.polls_until_ended = 99
    run = run_for(spec_for(), admin)
    batch = run.batch_id
    services.cancel(run, admin)
    run_job(run.job.pk)
    run.refresh_from_db()
    assert run.status == R.CANCELLED and FakeProvider.batches[batch]["canceled"]
    assert "may still be billed" in run.error


# --- 4. Look tokens -------------------------------------------------------------------------------------


def test_only_allowlisted_design_tokens(spec_for, admin):
    assert validate_tokens({"primary_color": "#123456", "radius": 6}) == []
    assert validate_tokens({"custom_css": "body{}"}) == ["custom_css: not an allowed design token"]
    assert validate_tokens({"primary_color": "red; background:url(x)"})
    assert validate_tokens({"primary_color": "#eeeeee", "background_color": "#ffffff"})  # unreadable
    FakeProvider.script = []
    spec = spec_for(design_brief="Calm, deep green, serif headings, rounded corners")
    seed = spec.site.look_seed
    before = Look.from_seed(seed)
    run = run_for(spec, admin)
    tokens = run.look_adaptations.get().tokens
    assert tokens["radius"] == 6 and tokens["primary_color"] == "#1f5f4a"
    assert Look.from_seed(seed) == before, "the base Look never changes"
    assert styled_look(seed, tokens).radius == 6
    design = next(r for r in FakeProvider.calls if r.kind == "design")
    assert "deep green, serif headings" in design.prompt, "Claude gets the operator's instructions"


def test_without_design_instructions_the_site_keeps_its_look(spec_for, admin):
    run = run_for(spec_for(), admin)
    assert not run.look_adaptations.exists() and not [r for r in FakeProvider.calls if r.kind == "design"]
    assert next(s for s in run.estimate["steps"] if s["step"] == "design")["calls"] == 0


def test_bad_tokens_from_claude_are_dropped(spec_for, admin):
    from apps.aigen.providers import fake_blueprint

    FakeProvider.script = [lambda r: fake_blueprint(r.context), lambda r: {"primary_color": "</style><script>"}]
    run = run_for(spec_for(design_brief="anything"), admin)
    assert run.look_adaptations.get().tokens == {}
    assert run.job.steps.get(name="plan").output["design_rejected"]


def test_claude_designs_css_styles_the_operators_buttons_and_says_what_it_could_not(spec_for, admin):
    from apps.aigen.builder import button_classes
    from apps.aigen.providers import fake_blueprint, fake_design

    answer = {
        **fake_design({}),
        "custom_css": "header{background:linear-gradient(#111,#333)}",
        "header_buttons": [{"label": "Invented", "href": "/registro/", "variant": "primary"}],
        "primary_color": "not a colour",
        "not_done": ["Логотип: немає файлу"],
    }
    FakeProvider.script = [lambda r: fake_blueprint(r.context), lambda r: answer]
    spec = spec_for(
        design_brief="стиль казино",
        header_buttons=[
            {"label": "Реєстрація", "href": "https://casino.example/register"},
            {"label": "Вхід", "href": "https://casino.example/login"},
        ],
    )
    run = run_for(spec, admin)
    design = run.look_adaptations.get()
    assert [b["label"] for b in design.tokens["header_buttons"]] == ["Реєстрація", "Вхід"], "never a made-up button"
    assert design.tokens["custom_css"] and "radius" not in design.tokens, "a bad colour costs the tokens, not the CSS"
    assert design.problems and design.not_done == ["Логотип: немає файлу"]
    prompt = next(r for r in FakeProvider.calls if r.kind == "design").prompt
    actions, button = button_classes(spec.site.look_seed)
    assert f".{button}-primary" in prompt and "Top of the search results" in prompt
    assert "Реєстрація → https://casino.example/register (primary)" in prompt

    release = build(run, admin)
    home = open(f"{release.build_path}/index.html").read()
    assert f'<a class="{button} {button}-primary" href="https://casino.example/register">Реєстрація</a>' in home
    assert f'<a class="{button} {button}-secondary" href="https://casino.example/login">Вхід</a>' in home
    css = open(f"{release.build_path}/{Look.from_seed(spec.site.look_seed).css_path}").read()
    assert css.rstrip().endswith("header{background:linear-gradient(#111,#333)}") and f".{actions}{{" in css


def test_header_buttons_need_a_text_and_a_real_link(spec_for):
    spec = spec_for(header_buttons=[{"label": "Go", "href": "javascript:alert(1)"}])
    assert "header_buttons" in validate_spec(spec)
    spec.header_buttons = [{"label": "Go", "href": "https://x.example/"}] * 4
    assert "header_buttons" in validate_spec(spec)
    spec.header_buttons = [{"label": "Go", "href": "https://x.example/"}]
    assert "header_buttons" not in validate_spec(spec)


def test_design_again_redoes_only_the_design_and_shows_a_preview(spec_for, admin):
    spec = spec_for(design_brief="calm")
    run = run_for(spec, admin)
    release = build(run, admin)
    spec.design_brief = "казино"
    spec.header_buttons = [{"label": "Вхід", "href": "https://casino.example/login"}]
    spec.save()
    out = services.redesign(run, admin)
    assert run.look_adaptations.first().revision == 2 and run.pages.count() == 10, "only the design is redone"
    assert "казино" in [r for r in FakeProvider.calls if r.kind == "design"][-1].prompt
    release.refresh_from_db()
    assert release.status == SiteRelease.Status.SUPERSEDED
    preview = SiteRelease.objects.get(pk=out["preview"])
    assert preview.status == SiteRelease.Status.BUILT, "the new look, built"

    def css_link(r):
        return re.search(r'rel="stylesheet" href="([^"]+)"', open(f"{r.build_path}/index.html").read()).group(1)

    assert css_link(preview) != css_link(release), "a new design is a new stylesheet URL: no cache serves the old one"


def test_unsafe_css_from_claude_is_left_out():
    from apps.aigen.validation import validate_design

    for css in ("@import 'x.css';", "body{background:url(https://t.example/p.png)}", "a{}</style><script>", "a{"):
        design, problems, _ = validate_design({"custom_css": css})
        assert "custom_css" not in design and problems, css


def test_a_page_is_as_long_as_the_competitors_pages(spec_for, admin):
    from apps.seo.models import SiteResearch

    spec = spec_for()
    SiteResearch.objects.create(spec=spec, terms={"median_words": 1234})
    run = run_for(spec, admin)
    prompts_by_page = {c.context.get("id"): c.prompt for c in FakeProvider.calls if c.kind == "content"}
    article = next(p for p in run.pages.all() if p.page_type == "article")
    legal = next(p for p in run.pages.all() if p.page_type == "legal")
    assert "Length: about 1234 words of body text" in prompts_by_page[article.logical_id], "the competitors' median"
    assert "Length: as short as this kind of page needs" in prompts_by_page[legal.logical_id]
    assert "Length: medium" not in "".join(prompts_by_page.values()), "no fixed size any more"


# --- 5. languages ---------------------------------------------------------------------------------------


def build(run, user):
    approve_all(run, user)
    return services.build_preview(run, user)


def test_two_locales_paths_hreflang_and_canonical(spec_for, admin):
    run = run_for(spec_for(extra_locales=["en-US"]), admin)
    assert run.pages.count() == 20
    en = run.pages.filter(locale="en-US")
    assert len({p.slug for p in en}) == 10
    release = build(run, admin)
    assert not release.problems, release.problems
    root = release.build_path
    uk_home = open(f"{root}/index.html").read()
    assert "</nav>\n</header>" in uk_home, "without header buttons the header is as before: approved builds still match"
    assert '<html lang="uk-UA">' in uk_home
    assert 'hreflang="en-US" href="https://ai.test/en-us/"' in uk_home
    assert 'hreflang="x-default" href="https://ai.test/"' in uk_home
    en_home = open(f"{root}/en-us/index.html").read()
    assert '<html lang="en-US">' in en_home and '<link rel="canonical" href="https://ai.test/en-us/">' in en_home


def test_a_page_the_model_refuses_fails_alone_and_is_left_out(spec_for, admin):
    from apps.aigen.providers import fake_blueprint, fake_content

    def answer(r):
        if r.kind == "translation" and r.context.get("id") == "about":
            raise ProviderError("refused", transient=False)
        return fake_blueprint(r.context) if r.kind == "blueprint" else fake_content(r.context)

    FakeProvider.script = [answer] * 40
    run = run_for(spec_for(extra_locales=["en-US"]), admin)
    assert run.status == R.DRAFT_READY, run.error
    about_en = run.pages.get(logical_id="about", locale="en-US")
    assert about_en.status == GeneratedPage.Status.QA_FAILED and "refused" in about_en.error
    release = build(run, admin)
    assert any(e["logical_id"] == "about" and e["locale"] == "en-US" for e in release.manifest["excluded"])
    about_uk = run.pages.get(logical_id="about", locale="uk-UA")
    html = open(f"{release.build_path}/{about_uk.slug}/index.html").read()
    assert "hreflang" not in html, "no alternate for a translation that is not published"


def test_untranslated_pages_are_left_out_with_their_hreflang(spec_for, admin):
    run = run_for(spec_for(extra_locales=["en-US"]), admin)
    about_en = run.pages.get(logical_id="about", locale="en-US")
    # make the English about page fail QA: an invented phone is a blocker
    content = dict(about_en.current_revision.content)
    content["blocks"] = [
        *content["blocks"],
        {"type": "paragraph", "text": "Call +380 44 123 45 67", "level": 0, "items": [], "qa": [], "href": ""},
    ]
    services.edit_page(about_en, content, admin, base_revision=about_en.current_revision_id)
    about_en.refresh_from_db()
    assert about_en.status == GeneratedPage.Status.QA_FAILED
    approve_all_without_blockers(run, admin)
    release = services.build_preview(run, admin)
    assert {"logical_id": "about", "locale": "en-US"}.items() <= next(
        e for e in release.manifest["excluded"] if e["logical_id"] == "about"
    ).items()
    about_uk = open(f"{release.build_path}/{run.pages.get(logical_id='about', locale='uk-UA').slug}/index.html").read()
    assert "hreflang" not in about_uk


def deployed(run, user):
    release = build(run, user)
    services.approve_release(release, user, release.content_hash)
    run.refresh_from_db()
    assert services.deploy(run, user).status == Job.Status.SUCCEEDED
    run.refresh_from_db()
    return release


def test_a_language_added_to_a_live_site_is_translated_reviewed_and_deployed(spec_for, admin):
    spec = spec_for()
    run = run_for(spec, admin)
    live = deployed(run, admin)
    assert run.status == R.DEPLOYED
    before = {p.pk: (p.current_revision_id, p.approved_revision_id, p.slug) for p in run.pages.all()}
    FakeProvider.calls.clear()

    est = services.locale_estimate(run, "pl-PL")
    assert est["pages"] == 10 and not est["problems"] and Decimal(est["usd"]) > 0
    run = services.add_locale(run, "pl-PL", admin)
    assert run.status == R.DRAFT_READY, run.error
    assert run.locales == ["uk-UA", "pl-PL"]
    spec.refresh_from_db()
    assert spec.extra_locales == ["pl-PL"], "the drafts after this one have it too"
    assert [r.kind for r in FakeProvider.calls] == ["translation"] * 10, "only the new pages are written"
    pl = run.pages.filter(locale="pl-PL")
    assert pl.count() == 10 and all(p.current_revision_id for p in pl)
    assert {p.pk: (p.current_revision_id, p.approved_revision_id, p.slug) for p in run.pages.filter(locale="uk-UA")} \
        == before, "the primary language is not touched"  # fmt: skip
    live.refresh_from_db()
    assert live.status == SiteRelease.Status.DEPLOYED, "the live site stays as it is until the new release"
    assert AuditLog.objects.filter(details__action="aigen_locale_added", details__locale="pl-PL").exists()

    services.approve_pages([(p, p.current_revision_id) for p in pl], admin)
    release = services.build_preview(run, admin)
    assert not release.problems, release.problems
    assert release.manifest["locales"] == ["uk-UA", "pl-PL"]
    home = open(f"{release.build_path}/index.html").read()
    assert 'hreflang="pl-PL" href="https://ai.test/pl-pl/"' in home
    assert '<a href="/pl-pl/" hreflang="pl-PL" lang="pl-PL">PL</a>' in home, "the language switcher"
    pl_home = open(f"{release.build_path}/pl-pl/index.html").read()
    assert '<html lang="pl-PL">' in pl_home and 'hreflang="uk-UA" href="https://ai.test/"' in pl_home
    sitemap = next(k for k in release.build_files if k.endswith(".xml"))
    assert "https://ai.test/pl-pl/" in open(f"{release.build_path}/{sitemap}").read()
    services.approve_release(release, admin, release.content_hash)
    run.refresh_from_db()
    assert services.deploy(run, admin).status == Job.Status.SUCCEEDED
    release.refresh_from_db()
    assert release.status == SiteRelease.Status.DEPLOYED


def test_a_language_is_refused_twice_over_a_page_or_while_writing(spec_for, admin):
    run = run_for(spec_for(extra_locales=["en-US"]), admin)
    assert "has uk-UA already" in " ".join(services.locale_estimate(run, "uk-UA")["problems"])
    assert "has en-us already" in " ".join(services.locale_estimate(run, "en-us")["problems"]).lower()
    assert "BCP 47" in " ".join(services.locale_estimate(run, "polish")["problems"])
    about = run.pages.get(logical_id="about", locale="uk-UA")
    GeneratedPage.objects.filter(pk=about.pk).update(slug="de")
    assert "/de/ is taken" in " ".join(services.locale_estimate(run, "de")["problems"])
    with pytest.raises(ValidationError, match="taken"):
        services.add_locale(run, "de", admin)
    GenerationRun.objects.filter(pk=run.pk).update(status=R.GENERATING)
    run.refresh_from_db()
    with pytest.raises(ValidationError, match="once it is ready"):
        services.add_locale(run, "pl-PL", admin)
    assert not run.pages.filter(locale="pl-PL").exists()


def test_a_language_raises_the_runs_cap_when_it_needs_to(spec_for, admin, monkeypatch):
    run = run_for(spec_for(budget_cap_usd=Decimal("20")), admin)
    GenerationRun.objects.filter(pk=run.pk).update(cost_usd=Decimal("19.99"))
    run.refresh_from_db()
    est = services.locale_estimate(run, "pl-PL")
    assert Decimal(est["budget_cap_usd"]) > Decimal("20"), "the cap covers what is spent and the new pages"
    run = services.add_locale(run, "pl-PL", admin)
    assert run.status == R.DRAFT_READY, run.error
    assert Decimal(run.snapshot["spec"]["budget_cap_usd"]) > Decimal("20")


def test_a_translation_localizes_the_images_alt_text_and_caption(spec_for, admin):
    from apps.aigen import media
    from apps.aigen.services import with_source_media

    run = run_for(spec_for(), admin)
    asset = media.ingest(run.site, _jpeg(), "a.jpg", admin, source_kind="upload", license="own")
    media.review(asset, admin, approve=True)
    _with_image(run, admin, asset)
    FakeProvider.calls.clear()
    run = services.add_locale(run, "en-US", admin)
    sent = next(r for r in FakeProvider.calls if r.context.get("id") == "about")
    assert '"media": [{"alt": "Чашка кави", "caption": "Ранок"}]' in sent.prompt, "the texts, not the files"
    assert "media" in sent.schema["required"]
    about = run.pages.get(logical_id="about", locale="en-US")
    assert about.current_revision.content["media"] == [
        {"asset": asset.pk, "placement": "hero", "alt": "[en-US] Чашка кави", "caption": "[en-US] Ранок"}
    ]
    assert not [i for i in about.qa["issues"] if i["code"] == "media"]
    # an answer without the images still keeps them, with the source's texts
    source = {"media": [{"asset": 1, "placement": "inline", "alt": "Кава", "caption": ""}]}
    assert with_source_media(source, {"title": "T"})["media"] == [
        {"asset": 1, "placement": "inline", "alt": "Кава", "caption": ""}
    ]
    assert "media" not in with_source_media({}, {"title": "T", "media": [{"alt": "x", "caption": ""}]})


def test_a_language_is_added_through_the_api(spec_for, admin):
    from rest_framework.test import APIClient

    run = run_for(spec_for(), admin)
    api = APIClient()
    api.force_authenticate(admin)
    est = api.post(f"/api/ai-generator/runs/{run.pk}/locale-estimate/", {"locale": "de"}, format="json").json()
    assert est["pages"] == 10 and est["problems"] == []
    r = api.post(f"/api/ai-generator/runs/{run.pk}/add-locale/", {"locale": "de"}, format="json")
    assert r.status_code == 200, r.json()
    assert r.json()["locales"] == ["uk-UA", "de"] and r.json()["status"] == R.DRAFT_READY
    again = api.post(f"/api/ai-generator/runs/{run.pk}/add-locale/", {"locale": "de"}, format="json")
    assert again.status_code == 400 and "already" in again.json()["detail"]


def approve_all_without_blockers(run, user):
    pages = [p for p in run.pages.all() if p.current_revision_id and p.status != GeneratedPage.Status.QA_FAILED]
    services.approve_pages([(p, p.current_revision_id) for p in pages], user)


# --- 7. editorial gates and deploy ----------------------------------------------------------------------


def test_only_permitted_users_approve(spec_for, admin, editor):
    run = run_for(spec_for(), admin)
    page = run.pages.first()
    operator = User.objects.create_user("op", password="x")
    with pytest.raises(PermissionDenied):
        services.approve_pages([(page, page.current_revision_id)], operator)
    services.approve_pages([(page, page.current_revision_id)], editor)
    page.refresh_from_db()
    assert page.is_approved


def test_an_edit_voids_the_approval_and_the_release(spec_for, admin):
    run = run_for(spec_for(), admin)
    release = build(run, admin)
    services.approve_release(release, admin, release.content_hash)
    run.refresh_from_db()
    assert run.status == R.READY_TO_DEPLOY
    page = run.pages.get(logical_id="about")
    content = {**page.current_revision.content, "title": "About the site"}
    with pytest.raises(ValidationError, match="changed since"):
        services.edit_page(page, content, admin, base_revision=page.current_revision_id - 1)
    services.edit_page(page, content, admin, base_revision=page.current_revision_id)
    page.refresh_from_db()
    release.refresh_from_db()
    run.refresh_from_db()
    assert not page.is_approved and page.approved_revision_id != page.current_revision_id
    assert release.status == SiteRelease.Status.SUPERSEDED and run.status == R.DRAFT_READY
    assert PageRevision.objects.filter(page=page).count() == 2


def test_a_release_needs_every_page_approved_at_its_revision(spec_for, admin):
    run = run_for(spec_for(), admin)
    pages = list(run.pages.all())
    services.approve_pages([(p, p.current_revision_id) for p in pages[:-1]], admin)
    release = services.build_preview(run, admin)
    with pytest.raises(ValidationError, match="not approved"):
        services.approve_release(release, admin, release.content_hash)
    services.approve_pages([(pages[-1], pages[-1].current_revision_id)], admin)
    with pytest.raises(ValidationError, match="changed since"):
        services.approve_release(release, admin, "0" * 64)
    services.approve_release(release, admin, release.content_hash)


def test_no_deploy_before_approval_then_the_approved_release_goes_live(spec_for, admin, settings):
    run = run_for(spec_for(), admin)
    site = run.site
    job = create_job("launch_site", site)
    assert run_job(job.pk).status == Job.Status.FAILED
    job.refresh_from_db()
    assert "approved release" in job.error
    with pytest.raises(ValidationError):
        services.deploy(run, admin)

    release = build(run, admin)
    services.approve_release(release, admin, release.content_hash)
    run.refresh_from_db()
    deploy_job = services.deploy(run, admin)
    assert deploy_job.status == Job.Status.SUCCEEDED, deploy_job.error
    site.refresh_from_db()
    release.refresh_from_db()
    run.refresh_from_db()
    assert site.status == Site.Status.LIVE
    assert release.status == SiteRelease.Status.DEPLOYED and run.status == R.DEPLOYED
    assert run.pages.filter(status=GeneratedPage.Status.PUBLISHED).count() == 10
    live = settings.LOCAL_DEPLOY_ROOT / site.server.name / "sites" / "ai.test" / "current"
    import hashlib

    for rel, digest in release.build_files.items():
        assert hashlib.sha256((live / rel).read_bytes()).hexdigest() == digest, rel


def test_a_build_that_differs_from_the_approved_preview_is_not_deployed(spec_for, admin, monkeypatch):
    run = run_for(spec_for(), admin)
    release = build(run, admin)
    services.approve_release(release, admin, release.content_hash)
    SiteRelease.objects.filter(pk=release.pk).update(build_files={**release.build_files, "index.html": "0" * 64})
    run.refresh_from_db()
    job = services.deploy(run, admin)
    assert job.status == Job.Status.FAILED and "differs from the approved preview" in job.error


# --- QA ---------------------------------------------------------------------------------------------------


def test_qa_blocks_invented_contacts_and_forbidden_claims(spec_for, admin):
    run = run_for(spec_for(forbidden_claims="лікує випадіння"), admin)
    page = run.pages.get(logical_id="about")
    content = dict(page.current_revision.content)
    content["blocks"] = [
        *content["blocks"],
        {
            "type": "paragraph",
            "text": "Пишіть нам: hello@example.com. Наш засіб лікує випадіння.",
            "level": 0,
            "items": [],
            "qa": [],
            "href": "",
        },
    ]
    services.edit_page(page, content, admin, base_revision=page.current_revision_id)
    page.refresh_from_db()
    codes = {i["code"] for i in page.qa["issues"]}
    assert {"invented_contact", "forbidden_claim", "health_claim"} <= codes
    assert page.status == GeneratedPage.Status.QA_FAILED
    with pytest.raises(ValidationError, match="blockers"):
        services.approve_pages([(page, page.current_revision_id)], admin)


def test_a_contact_page_needs_verified_contacts(spec_for, admin):
    spec = spec_for(page_target=6, page_mix={"home": 1, "about": 1, "legal": 1, "contact": 1, "article": 2})
    run = run_for(spec, admin)
    contact = run.pages.get(page_type="contact")
    assert any(i["code"] == "no_contacts" for i in contact.qa["issues"])


# --- 8. concurrency -------------------------------------------------------------------------------------


def test_regenerating_a_page_twice_at_once_is_refused(spec_for, admin, settings):
    run = run_for(spec_for(), admin)
    page = run.pages.get(logical_id="about")
    GeneratedPage.objects.filter(pk=page.pk).update(status=GeneratedPage.Status.GENERATING)
    with pytest.raises(ValidationError, match="being written"):
        services.regenerate(page, admin)
    GeneratedPage.objects.filter(pk=page.pk).update(status=GeneratedPage.Status.DRAFT)
    job = services.regenerate(page, admin, notes="shorter")
    assert job.status == Job.Status.SUCCEEDED, job.error
    page.refresh_from_db()
    assert page.current_revision.number == 2 and page.current_revision.note == "regenerated"
    assert "shorter" in FakeProvider.calls[-1].prompt


# --- prompts --------------------------------------------------------------------------------------------


def test_prompt_versions_are_immutable_and_runs_keep_theirs(spec_for, admin):
    version = PromptPreset.objects.get(purpose="content").published()
    version.system = "changed"
    with pytest.raises(Immutable):
        version.save()
    run = run_for(spec_for(), admin)
    pinned = run.snapshot["prompts"]["content"]
    preset = PromptPreset.objects.get(purpose="content")
    PromptVersion.objects.create(preset=preset, number=2, system="v2", template="{title}", status="published")
    page = run.pages.get(logical_id="about")
    assert services.page_request(run, page).system == PromptVersion.objects.get(pk=pinned).system


def test_prompts_without_footprints_go_over_seeded_versions_only(admin):
    """The migration publishes the new texts over a version a migration seeded; a version an operator published
    stays, and the new text waits beside it as a draft."""
    from importlib import import_module

    from django.apps import apps as registry
    from django.utils import timezone

    from apps.aigen import prompts

    content, blueprint = (PromptPreset.objects.get(purpose=p) for p in ("content", "blueprint"))
    content.versions.all().delete()  # a fresh database seeds the new text as version 1
    PromptVersion.objects.create(preset=content, number=7, system="old", template="{title}", status="published")
    blueprint.versions.all().delete()
    PromptVersion.objects.create(preset=blueprint, number=7, system="mine", template="{title}", status="published",
                                 published_by=admin, published_at=timezone.now())  # fmt: skip
    import_module("apps.aigen.migrations.0025_no_footprints_prompts").publish(registry, None)

    assert content.published().number == 8 and content.published().system == prompts.CONTENT_SYSTEM
    assert "NO_FOOTPRINTS" not in content.published().system and "never its content" in content.published().system
    assert blueprint.published().system == "mine"
    assert blueprint.versions.get(number=8).status == PromptVersion.Status.DRAFT


# --- 9. build ---------------------------------------------------------------------------------------------


def test_the_build_is_complete_escaped_and_deterministic(spec_for, admin):
    run = run_for(spec_for(), admin)
    page = run.pages.get(logical_id="about")
    content = dict(page.current_revision.content)
    content["blocks"] = [
        *content["blocks"],
        {"type": "paragraph", "text": "<script>alert(1)</script>", "level": 0, "items": [], "qa": [], "href": ""},
    ]
    services.edit_page(page, content, admin, base_revision=page.current_revision_id)
    first = build(run, admin)
    second = services.build_preview(run, admin)
    assert first.build_files == second.build_files
    look = Look.from_seed(run.snapshot["look_seed"])
    for required in ("index.html", "404.html", "robots.txt", look.sitemap_path, look.css_path):
        assert required in first.build_files
    page.refresh_from_db()
    html = open(f"{first.build_path}/{page.slug}/index.html").read()
    assert "<script>" not in html and "&lt;script&gt;alert(1)&lt;/script&gt;" in html
    sitemap = open(f"{first.build_path}/{look.sitemap_path}").read()
    assert len(re.findall("<loc>", sitemap)) == 10


# --- 10. the whole flow through the API -----------------------------------------------------------------


def test_create_plan_write_review_preview_approve_and_deploy_through_the_api(make_site, admin, editor, settings):
    from rest_framework.test import APIClient

    site = make_site("flow.test")
    api = APIClient()
    api.force_authenticate(admin)
    spec = {
        "brand_name": "Flow",
        "topic": "кава вдома",
        "primary_locale": "uk-UA",
        "extra_locales": ["en-US"],
        "page_target": 6,
        "budget_cap_usd": "15",
        "design_brief": "calm and light",
    }
    r = api.put(f"/api/ai-generator/sites/{site.pk}/spec/", spec, format="json")
    assert r.status_code == 201, r.json()
    assert api.put(f"/api/ai-generator/sites/{site.pk}/spec/", {"page_target": 101}, format="json").status_code == 400
    est = api.post(f"/api/ai-generator/sites/{site.pk}/estimate/").json()
    assert est["localized_urls"] == 12 and est["is_estimate"] and est["within_budget"]

    r = api.post(f"/api/ai-generator/sites/{site.pk}/runs/", {"idempotency_key": "click-1"}, format="json")
    assert r.status_code == 201, r.json()
    run = r.json()
    again = api.post(f"/api/ai-generator/sites/{site.pk}/runs/", {"idempotency_key": "click-1"}, format="json")
    assert again.json()["id"] == run["id"], "a double click starts one run"
    assert run["status"] == "draft_ready" and run["pages_total"] == 12 and run["tokens"]

    page = next(p for p in run["pages"] if p["page_type"] == "about" and p["locale"] == "uk-UA")
    detail = api.get(f"/api/ai-generator/pages/{page['id']}/").json()
    content = {**detail["revisions"][0]["content"], "summary": "Оновлений підсумок"}
    stale = api.patch(f"/api/ai-generator/pages/{page['id']}/", {"content": content, "base_revision": 0}, format="json")
    assert stale.status_code == 400
    r = api.patch(
        f"/api/ai-generator/pages/{page['id']}/",
        {"content": content, "base_revision": detail["current_revision"]},
        format="json",
    )
    assert r.status_code == 200 and r.json()["revisions"][0]["author_kind"] == "operator"

    operator = User.objects.create_user("plain", password="x", is_staff=True)
    from apps.projects.models import Project

    project = Project.objects.create(name="P", owner=operator)
    site.domain.project = project
    site.domain.save()
    as_operator = APIClient()
    as_operator.force_authenticate(operator)
    revisions = [p["current_revision"] for p in api.get(f"/api/ai-generator/runs/{run['id']}/").json()["pages"]]
    r = as_operator.post(f"/api/ai-generator/runs/{run['id']}/approve-pages/", {"revisions": revisions}, format="json")
    assert r.status_code == 403
    r = api.post(f"/api/ai-generator/runs/{run['id']}/approve-pages/", {"revisions": revisions}, format="json")
    assert r.status_code == 200, r.json()
    r = api.post(f"/api/ai-generator/runs/{run['id']}/deploy/")
    assert r.status_code == 400, "no deploy before a release is approved"

    run = api.post(f"/api/ai-generator/runs/{run['id']}/build-preview/").json()
    release = run["releases"][0]
    assert release["status"] == "built" and not release["problems"]
    preview = api.get(release["preview_url"])
    assert preview.status_code == 200
    assert "sandbox" in preview["Content-Security-Policy"] and preview["X-Robots-Tag"] == "noindex, nofollow"
    body = b"".join(preview.streaming_content) if preview.streaming else preview.content
    assert b'rel="stylesheet"' not in body and b"<style>" in body, "the site's stylesheet is inlined"
    assert b'href="/' not in body, "site-root links are relative to the page"
    build = Path(SiteRelease.objects.get(pk=release["id"]).build_path)
    page = next(d.name for d in sorted(build.iterdir()) if (d / "index.html").is_file())
    sub = api.get(release["preview_url"] + page)
    assert sub.status_code == 302 and sub["Location"].endswith("/"), "a directory without its slash is redirected"
    sub = api.get(sub["Location"])
    body = b"".join(sub.streaming_content) if sub.streaming else sub.content
    assert b"<style>" in body and b'href="/' not in body and b'href="../' in body

    r = api.post(f"/api/ai-generator/releases/{release['id']}/approve/", {"content_hash": "nope"}, format="json")
    assert r.status_code == 400
    r = api.post(
        f"/api/ai-generator/releases/{release['id']}/approve/", {"content_hash": release["content_hash"]}, format="json"
    )
    assert r.status_code == 200 and r.json()["status"] == "approved"
    r = api.post(f"/api/ai-generator/runs/{run['id']}/deploy/")
    assert r.status_code == 200 and r.json()["status"] == "succeeded", r.json()
    final = api.get(f"/api/ai-generator/runs/{run['id']}/").json()
    assert final["status"] == "deployed" and final["releases"][0]["status"] == "deployed"
    usage = api.get(f"/api/ai-generator/runs/{run['id']}/usage/").json()
    assert usage and all("cost_usd" in u and u["estimate"] for u in usage)


def test_the_prompt_admin_edits_the_current_text_and_runs_keep_theirs(spec_for, admin):
    from rest_framework.test import APIClient

    api = APIClient()
    api.force_authenticate(admin)
    run = run_for(spec_for(), admin)
    content = next(p for p in api.get("/api/ai-generator/prompts/").json() if p["purpose"] == "content")
    assert content["template"] and "topic" in content["placeholders"] and content["default_template"]
    old = content["template"]
    r = api.put(
        f"/api/ai-generator/prompts/{content['id']}/",
        {"system": content["system"], "template": old + "\nKeep it short."},
        format="json",
    )
    assert (
        r.status_code == 200
        and r.json()["template"].endswith("Keep it short.")
        and r.json()["updated_by"] == admin.username
    )
    assert services.published_prompts()["content"].template.endswith("Keep it short."), "new runs use the edited text"
    assert PromptVersion.objects.get(pk=run.snapshot["prompts"]["content"]).template == old, (
        "a run keeps the text it started with"
    )
    count = PromptVersion.objects.count()
    api.put(
        f"/api/ai-generator/prompts/{content['id']}/",
        {"system": content["system"], "template": old + "\nKeep it short."},
        format="json",
    )
    assert PromptVersion.objects.count() == count, "saving the same text again changes nothing"
    r = api.put(
        f"/api/ai-generator/prompts/{content['id']}/",
        {"system": content["default_system"], "template": content["default_template"]},
        format="json",
    )
    assert r.json()["template"] == content["default_template"], "restore the built-in text"
    assert (
        api.put(
            f"/api/ai-generator/prompts/{content['id']}/", {"system": "", "template": "x"}, format="json"
        ).status_code
        == 400
    )


# --- 11/12. many sites, quotas, the queue ---------------------------------------------------------------


def test_csv_specs_dry_run_then_apply_and_start_a_group(make_site, admin):
    from apps.aigen import bulk
    from apps.sites.models import Site as SiteModel

    for name in ("a.test", "b.test", "c.test"):
        make_site(name)
    csv_text = (
        "domain,brand_name,topic,primary_locale,extra_locales,page_target,budget_cap_usd\n"
        "a.test,A,чай,uk-UA,en-US,6,10\nb.test,B,кава,uk-UA,,5,10\nc.test,C,,uk-UA,,5,10\n"
        "nope.test,N,x,uk-UA,,5,10\nb.test,B2,кава,uk-UA,,2,10\n"
    )
    sites = SiteModel.objects.all()
    r = bulk.import_specs(csv_text, sites, admin, dry_run=True)
    assert r["valid"] == 2 and {e["line"] for e in r["errors"]} == {4, 5, 6} and not GenerationSpec.objects.exists()
    r = bulk.import_specs(csv_text, sites, admin, dry_run=False)
    assert r["applied"] == 0, "a file with errors changes nothing"
    good = "\n".join(csv_text.splitlines()[:3]) + "\n"
    assert bulk.import_specs(good, sites, admin, dry_run=False)["applied"] == 2
    specs = list(GenerationSpec.objects.select_related("site__domain"))
    est = bulk.estimate_group(specs)
    assert est["is_estimate"] and len(est["sites"]) == 2 and not GenerationRun.objects.exists()
    started = bulk.start_group(specs, admin, "g1")
    assert len(started["started"]) == 2 and not started["refused"]
    again = bulk.start_group(specs, admin, "g1")
    assert {s["run"] for s in again["started"]} == {s["run"] for s in started["started"]}, "same key, same runs"
    assert all(r.status == R.DRAFT_READY for r in GenerationRun.objects.all())


def test_the_monthly_claude_quota_refuses_and_pauses(spec_for, admin, monkeypatch):
    from apps.core.models import ApiQuota

    ApiQuota.objects.create(bucket="claude", monthly_limit=Decimal("0.01"))
    with pytest.raises(ValidationError, match="monthly Claude budget"):
        services.start_run(spec_for(), admin, "k")
    real = services.estimate
    monkeypatch.setattr(services.runs, "estimate", lambda spec: {**real(spec), "usd": "0.00"})
    run = run_for(spec_for("q.test"), admin, key="k2")
    assert run.status == R.PAUSED_BUDGET and "monthly Claude budget" in run.error


def test_runs_per_site_per_day(spec_for, admin, settings):
    settings.AIGEN_RUNS_PER_SITE_PER_DAY = 1
    spec = spec_for()
    run_for(spec, admin)
    with pytest.raises(ValidationError, match="per site a day"):
        services.start_run(spec, admin, "k-2")


def test_runs_beyond_the_parallel_limit_wait_their_turn(spec_for, admin, settings):
    settings.AIGEN_MAX_ACTIVE_RUNS = 1
    busy = run_for(spec_for("busy.test", review_blueprint=True), admin)
    GenerationRun.objects.filter(pk=busy.pk).update(status=R.GENERATING)  # writing right now
    waiting = run_for(spec_for("wait.test"), admin, key="k2")
    assert waiting.status == R.QUEUED and waiting.job.status == Job.Status.WAITING
    assert "queued: 1 running" in waiting.job.steps.get(name="plan").error
    GenerationRun.objects.filter(pk=busy.pk).update(status=R.CANCELLED)
    run_job(waiting.job.pk)
    waiting.refresh_from_db()
    assert waiting.status == R.DRAFT_READY


# --- 6. media ---------------------------------------------------------------------------------------------


def _jpeg(width=40, height=30, exif=b"Exif\x00\x00GPS 50.45N camera=X author=Y"):
    import struct

    app1 = b"\xff\xe1" + struct.pack(">H", len(exif) + 2) + exif
    sof = b"\xff\xc0" + struct.pack(">HBHHB", 11, 8, height, width, 1) + b"\x01\x11\x00"
    return b"\xff\xd8" + app1 + sof + b"\xff\xda\x00\x08\x01\x01\x00\x00\x3f\x00" + b"\x12\x34" + b"\xff\xd9"


def _png_with_text():
    import struct
    import zlib

    from apps.aigen.media import _png

    png = _png(8, 8, (1, 2, 3))
    body = b"Author\x00Someone at 50.45N"
    text = struct.pack(">I", len(body)) + b"tEXt" + body + struct.pack(">I", zlib.crc32(b"tEXt" + body))
    return png[:33] + text + png[33:]


def test_images_are_sniffed_by_their_bytes_and_stripped_of_metadata():
    from apps.aigen.media import sniff, strip_metadata

    assert sniff(_jpeg()) == ("image/jpeg", 40, 30)
    clean = strip_metadata(_jpeg(), "image/jpeg")
    assert b"GPS" not in clean and b"author" not in clean and sniff(clean) == ("image/jpeg", 40, 30)
    png = _png_with_text()
    assert b"Someone" in png and b"Someone" not in strip_metadata(png, "image/png")
    assert sniff(strip_metadata(png, "image/png")) == ("image/png", 8, 8)
    for bad in (
        b"<svg xmlns='http://www.w3.org/2000/svg'><script>alert(1)</script></svg>",
        b"  <!DOCTYPE html><img src=x onerror=alert(1)>",
        b"GIF8not really",
        b"\x00" * 100,
    ):
        with pytest.raises(ValidationError):
            sniff(bad)


def test_rights_rules(spec_for, admin, editor):
    from apps.aigen import media

    site = spec_for().site
    asset = media.ingest(site, _jpeg(), "a.jpg", admin, source_kind="upload", license="cc_by")
    assert "the licence requires attribution" in asset.rights_problems("ai.test")
    operator = User.objects.create_user("op2", password="x")
    with pytest.raises(ValidationError, match="permission"):
        media.review(asset, operator, approve=True)
    with pytest.raises(ValidationError, match="attribution"):
        media.review(asset, editor, approve=True)
    asset.attribution = "Photo: Jane / CC BY 4.0"
    asset.save()
    media.review(asset, editor, approve=True)
    assert asset.rights_problems("ai.test") == []
    asset.allowed_domains = ["other.test"]
    assert "not licensed for ai.test" in asset.rights_problems("ai.test")
    gen = media.ingest(
        site, _jpeg(), "g.jpg", admin, source_kind="generated", license="generated", depicts_real_people=True
    )
    with pytest.raises(ValidationError, match="real people"):
        media.review(gen, admin, approve=True)
    stock = media.ingest(site, _jpeg(), "s.jpg", admin, source_kind="stock", license="stock")
    assert "the licence needs a proof (URL)" in stock.rights_problems("ai.test")


def _with_image(run, admin, asset, alt="Чашка кави"):
    page = run.pages.get(logical_id="about")
    content = {
        **page.current_revision.content,
        "media": [{"asset": asset.pk, "placement": "hero", "alt": alt, "caption": "Ранок"}],
    }
    services.edit_page(page, content, admin, base_revision=page.current_revision_id)
    page.refresh_from_db()
    return page


def test_an_image_needs_alt_and_rights_to_be_published(spec_for, admin):
    from datetime import timedelta

    from apps.aigen import media

    run = run_for(spec_for(), admin)
    asset = media.ingest(run.site, _jpeg(), "a.jpg", admin, source_kind="upload", license="own")
    page = _with_image(run, admin, asset, alt="")
    messages = " ".join(i["message"] for i in page.qa["issues"])
    assert "alt text is required" in messages and "rights not confirmed" in messages
    assert page.status == GeneratedPage.Status.QA_FAILED

    media.review(asset, admin, approve=True)
    page = _with_image(run, admin, asset)
    assert not [i for i in page.qa["issues"] if i["code"] == "media"]
    release = build(run, admin)
    src = next(k for k in release.build_files if k.startswith("media/"))
    html = open(f"{release.build_path}/{page.slug}/index.html").read()
    assert f'src="/{src}"' in html and 'alt="Чашка кави"' in html and "<figcaption>Ранок</figcaption>" in html
    assert open(f"{release.build_path}/{src}", "rb").read() == open(asset.path, "rb").read()

    # rights are checked again at approval and at deploy: they can be withdrawn or expire
    media.review(asset, admin, approve=False)
    with pytest.raises(ValidationError, match="Image rights"):
        services.approve_release(release, admin, release.content_hash)
    media.review(asset, admin, approve=True)
    services.approve_release(release, admin, release.content_hash)
    asset.expires_at = timezone_now().date() - timedelta(days=1)
    asset.save()
    run.refresh_from_db()
    job = services.deploy(run, admin)
    assert job.status == Job.Status.FAILED and "expired" in job.error


def test_a_released_image_has_narrower_webp_copies_in_a_srcset(spec_for, admin):
    from pathlib import Path

    from apps.aigen import media

    run = run_for(spec_for(), admin)
    asset = media.ingest(run.site, media._png(1000, 600, (200, 120, 40)), "wide.png", admin, source_kind="upload",
                         license="own")  # fmt: skip
    media.review(asset, admin, approve=True)
    page = _with_image(run, admin, asset)
    release = build(run, admin)
    copies = sorted(k for k in release.build_files if k.endswith("w.webp"))
    assert [c.rsplit("-", 1)[1] for c in copies] == ["480w.webp", "960w.webp"]  # 1440 and 1920: wider than it
    html = open(f"{release.build_path}/{page.slug}/index.html").read()
    original = next(k for k in release.build_files if k.startswith("media/") and k.endswith(".png"))
    assert f'srcset="/{copies[0]} 480w, /{copies[1]} 960w, /{original} 1000w"' in html and 'sizes="(max-width: ' in html
    assert media.sniff(Path(release.build_path, copies[0]).read_bytes()) == ("image/webp", 480, 288)
    made = Path(asset.path).with_name(f"{asset.sha256}-480w.webp")
    assert made.read_bytes() == Path(release.build_path, copies[0]).read_bytes()  # made once, kept beside it

    # a small image, a GIF and the editor's canvas have none
    assert media.variants(media.ingest(run.site, _jpeg(), "a.jpg", admin, source_kind="upload", license="own")) == []
    from apps.aigen.services.release import media_files

    canvas = media_files([{"content": page.current_revision.content}], editor=True, srcset=True)
    assert "variants" not in canvas[asset.pk]

    # the image out of the library takes its copies with it
    for r in run.releases.all():
        r.status = r.Status.SUPERSEDED
        r.save()
    services.edit_page(page, {**page.current_revision.content, "media": []}, admin,
                       base_revision=page.current_revision_id)  # fmt: skip
    media.delete(asset, admin)
    assert not made.exists() and not Path(asset.path).exists()


def timezone_now():
    from django.utils import timezone

    return timezone.now()


def test_media_api_upload_stock_and_generation(spec_for, admin, settings):
    from django.core.files.uploadedfile import SimpleUploadedFile
    from rest_framework.test import APIClient

    settings.AIGEN_STOCK_PROVIDER = settings.AIGEN_IMAGE_PROVIDER = "fake"
    site = spec_for().site
    api = APIClient()
    api.force_authenticate(admin)
    url = f"/api/ai-generator/sites/{site.pk}/media/"
    svg = SimpleUploadedFile("x.svg", b"<svg onload=alert(1)/>", content_type="image/svg+xml")
    assert api.post(url, {"file": svg, "license": "own"}).status_code == 400
    jpg = SimpleUploadedFile("photo.jpg", _jpeg(), content_type="image/jpeg")
    assert api.post(url, {"file": jpg}).status_code == 400, "a licence is required"
    jpg.seek(0)
    r = api.post(url, {"file": jpg, "license": "cc_by", "attribution": "Jane"})
    assert r.status_code == 201 and r.json()["status"] == "pending" and r.json()["width"] == 40
    asset = r.json()
    assert api.post(f"/api/ai-generator/media/{asset['id']}/approve/").json()["status"] == "approved"
    r = api.patch(f"/api/ai-generator/media/{asset['id']}/", {"attribution": "Jane Doe"}, format="json")
    assert r.json()["status"] == "pending", "changing what the rights rest on needs a new confirmation"
    file = api.get(f"/api/ai-generator/media/{asset['id']}/file/")
    assert file["Content-Type"] == "image/jpeg" and file["X-Content-Type-Options"] == "nosniff"

    found = api.post(f"{url}stock/", {"query": "coffee"}, format="json").json()
    assert len(found) == 3 and found[0]["license"] == "stock"
    r = api.post(f"{url}stock/", {"candidate": found[0]["id"]}, format="json").json()
    assert r["source_kind"] == "stock" and r["license_proof_url"] and r["attribution"] and r["status"] == "pending"
    r = api.post(f"{url}generate/", {"prompt": "a cup of coffee on a table"}, format="json").json()
    assert (
        r["source_kind"] == "generated"
        and r["status"] == "pending"
        and "rights not confirmed" in " ".join(r["problems"])
    )
    settings.AIGEN_STOCK_PROVIDER = ""
    assert api.post(f"{url}stock/", {"query": "x"}, format="json").status_code == 503


# --- the real ClaudeProvider against the real SDK, with the HTTP transport mocked (no network, no cost) ------


@pytest.fixture
def claude_http(settings, monkeypatch):
    import json as _json

    import anthropic
    import httpx2

    from apps.ai.models import ClaudeAccount
    from apps.core import ratelimit

    settings.AIGEN_SDK_RETRIES = 0
    seen, answers = [], []

    def handler(request):
        body = _json.loads(request.content) if request.content else None
        seen.append(
            {"method": request.method, "path": request.url.path, "body": body, "headers": dict(request.headers)}
        )
        status, payload, headers = answers.pop(0)
        if isinstance(payload, Exception):
            raise payload
        return httpx2.Response(status, json=payload, headers={"request-id": "req_test", **headers})

    client = anthropic.Anthropic(
        api_key="sk-ant-test", http_client=anthropic.DefaultHttpxClient(transport=httpx2.MockTransport(handler))
    )
    monkeypatch.setattr(ClaudeAccount, "client", lambda self: client)
    ratelimit.reset_memory()
    return seen, answers


def _message(data, stop="end_turn"):
    import json as _json

    return {
        "id": "msg_1",
        "type": "message",
        "role": "assistant",
        "model": "claude-opus-5-5",
        "stop_reason": stop,
        "content": [{"type": "text", "text": _json.dumps(data)}],
        "usage": {
            "input_tokens": 1200,
            "output_tokens": 800,
            "cache_read_input_tokens": 900,
            "cache_creation_input_tokens": 100,
        },
    }


def _req():
    from apps.aigen.providers import Request
    from apps.aigen.validation import CONTENT_SCHEMA

    return Request(kind="content", model="claude-opus-5-5", system="rules", prompt="write", schema=CONTENT_SCHEMA)


def test_claude_provider_sends_structured_output_caching_and_fallback(db, claude_http):
    from apps.aigen.providers import ClaudeProvider

    seen, answers = claude_http
    answers.append((200, _message({"title": "T"}), {}))
    result = ClaudeProvider().complete_json(_req())
    assert result.data == {"title": "T"} and result.request_id == "req_test"
    assert (
        result.usage.input_tokens,
        result.usage.output_tokens,
        result.usage.cache_read_tokens,
        result.usage.cache_write_tokens,
    ) == (1200, 800, 900, 100)
    body = seen[0]["body"]
    assert seen[0]["path"] == "/v1/messages"
    assert body["output_config"]["format"]["type"] == "json_schema" and body["output_config"]["effort"] == "medium"
    assert body["system"][0]["cache_control"] == {"type": "ephemeral"}
    assert body["fallbacks"] == "default" and "server-side-fallback-2026-07-01" in seen[0]["headers"]["anthropic-beta"]
    assert "temperature" not in body and "thinking" not in body


def test_claude_provider_errors_are_transient_or_permanent(db, claude_http):
    import httpx2

    from apps.aigen.providers import ClaudeProvider, ProviderError
    from apps.core import ratelimit

    seen, answers = claude_http
    err = {"type": "error", "error": {"type": "rate_limit_error", "message": "slow down"}}
    answers.append((429, err, {"retry-after": "42"}))
    with pytest.raises(ProviderError) as exc:
        ClaudeProvider().complete_json(_req())
    assert exc.value.transient and exc.value.retry_after == 42
    with pytest.raises(ratelimit.RateLimited):  # the whole family cools down: other runs back off too
        ClaudeProvider().complete_json(_req())
    ratelimit.reset_memory()
    answers.append((529, {"type": "error", "error": {"type": "overloaded_error", "message": "busy"}}, {}))
    with pytest.raises(ProviderError) as exc:
        ClaudeProvider().complete_json(_req())
    assert exc.value.transient
    ratelimit.reset_memory()
    answers.append((400, {"type": "error", "error": {"type": "invalid_request_error", "message": "bad"}}, {}))
    with pytest.raises(ProviderError) as exc:
        ClaudeProvider().complete_json(_req())
    assert not exc.value.transient and "400" in str(exc.value)
    answers.append((0, httpx2.ReadTimeout("timed out"), {}))
    with pytest.raises(ProviderError) as exc:
        ClaudeProvider().complete_json(_req())
    assert exc.value.transient


def test_claude_provider_batches_round_trip(db, claude_http, monkeypatch):
    import json as _json

    import anthropic
    import httpx2

    from apps.ai.models import ClaudeAccount
    from apps.aigen.providers import ClaudeProvider

    seen, answers = claude_http
    batch = {
        "id": "msgbatch_1",
        "type": "message_batch",
        "processing_status": "in_progress",
        "request_counts": {"processing": 2, "succeeded": 0, "errored": 0, "canceled": 0, "expired": 0},
        "created_at": "2026-10-22T00:00:00Z",
        "expires_at": "2026-10-23T00:00:00Z",
        "ended_at": None,
        "cancel_initiated_at": None,
        "archived_at": None,
        "results_url": None,
    }
    answers.append((200, batch, {}))
    r1, r2 = _req(), _req()
    r1.custom_id, r2.custom_id = "p1-a0-r0", "p2-a0-r0"
    assert ClaudeProvider().submit_batch([r1, r2]) == "msgbatch_1"
    sent = seen[-1]["body"]["requests"]
    assert [r["custom_id"] for r in sent] == ["p1-a0-r0", "p2-a0-r0"]
    assert sent[0]["params"]["output_config"]["format"]["type"] == "json_schema"
    assert "fallbacks" not in sent[0]["params"], "the Batches API rejects server-side fallbacks"
    ended = {
        **batch,
        "processing_status": "ended",
        "results_url": "https://api.anthropic.com/v1/messages/batches/msgbatch_1/results",
    }
    answers.append((200, ended, {}))
    assert ClaudeProvider().batch_status("msgbatch_1") == "ended"

    overloaded = {"type": "error", "error": {"type": "overloaded_error", "message": "x"}}
    lines = "\n".join(
        _json.dumps(x)
        for x in [  # out of order, one failure, one expired
            {"custom_id": "p2-a0-r0", "result": {"type": "errored", "error": overloaded}},
            {"custom_id": "p1-a0-r0", "result": {"type": "succeeded", "message": _message({"title": "One"})}},
            {"custom_id": "p3-a0-r0", "result": {"type": "expired"}},
        ]
    )

    def handler(request):
        if request.url.path.endswith("/results"):
            return httpx2.Response(200, text=lines, headers={"content-type": "application/x-jsonl"})
        return httpx2.Response(200, json=ended)

    client = anthropic.Anthropic(
        api_key="sk-ant-test", http_client=anthropic.DefaultHttpxClient(transport=httpx2.MockTransport(handler))
    )
    monkeypatch.setattr(ClaudeAccount, "client", lambda self: client)
    got = dict(ClaudeProvider().batch_results("msgbatch_1"))
    assert got["p1-a0-r0"].data == {"title": "One"} and got["p1-a0-r0"].usage.cache_read_tokens == 900
    assert got["p2-a0-r0"].transient and got["p3-a0-r0"].transient


def test_a_published_prompt_with_a_retired_setting_drops_its_line():
    from apps.aigen.prompts import fill

    template = "Site name: {brand_name}\nSite type: {site_type}\nTopic: {topic}"
    out = fill(template, {"brand_name": "B", "topic": "t"})
    assert out == "Site name: B\nTopic: t", "the line of a retired setting goes"


def test_an_ai_site_keeps_its_facts_contacts_and_name_in_the_spec(spec_for, admin):
    from rest_framework.test import APIClient

    spec = spec_for(
        page_target=6,
        page_mix={"home": 1, "about": 1, "legal": 1, "contact": 1, "article": 2},
        facts={"Founded in 2021": "state register"},
        contacts={"Email": "hello@hair.test"},
        legal_disclosures="Hair Notes LLC",
    )
    spec.site.brand.delete()  # nothing comes from a brand profile any more
    run = run_for(spec, admin)
    contact = run.pages.get(page_type="contact")
    assert not any(i["code"] == "no_contacts" for i in contact.qa["issues"])
    prompt = next(r.prompt for r in FakeProvider.calls if r.kind == "content")
    assert "Founded in 2021" in prompt and "hello@hair.test" in prompt
    assert run.snapshot["brand"]["legal_disclosures"] == "Hair Notes LLC"
    api = APIClient()
    api.force_authenticate(admin)
    site = api.get(f"/api/sites/{spec.site_id}/").json()
    assert site["brand_name"] == "Hair Notes" and site["brand"] is None
    bad = api.put(f"/api/ai-generator/sites/{spec.site_id}/spec/", {"contacts": ["not", "a", "dict"]}, format="json")
    assert bad.status_code == 400 and "contacts" in bad.json()["errors"]
