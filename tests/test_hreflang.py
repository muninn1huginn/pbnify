"""Hreflang copies (apps.sites.hreflang): made from a main site, built from its live release with the addresses moved,
tied to it by a Link header on both, kept on its release, untied when deleted."""

import pytest
from django.contrib.auth import get_user_model
from rest_framework.test import APIClient

from apps.core.jobs import create_job, run_job
from apps.core.models import Job
from apps.deploy.deployers import get_deployer
from apps.deploy.models import Release
from apps.deploy.services import BuildFailed, SiteBusy, delete_site, rollback
from apps.domains.adapters import DomainInfo, FakeRegistrar
from apps.sites import hreflang
from apps.sites.hreflang import HreflangError
from apps.sites.models import Site

pytestmark = pytest.mark.django_db


@pytest.fixture
def staff(db):
    return get_user_model().objects.create_user("op", password="pw-12345", is_staff=True, is_superuser=True)


@pytest.fixture
def api(staff):
    c = APIClient()
    c.force_authenticate(staff)
    return c


def launch(site):
    job = create_job("launch_site", site)
    run_job(job.pk)
    job.refresh_from_db()
    site.refresh_from_db()
    assert job.status == Job.Status.SUCCEEDED, job.error
    return site


def snippet(site) -> str:
    site.refresh_from_db()
    return (get_deployer(site.server).node_root / "caddy" / f"{site.domain.name}.caddy").read_text()


def live(site, rel="index.html") -> str:
    site.refresh_from_db()
    return (get_deployer(site.server).site_root(site.domain.name) / "current" / rel).read_text()


def post_copy(api, main, name="glow-ca.test", **extra):
    FakeRegistrar._owned[name] = DomainInfo(True)  # already in the account: its launch buys nothing
    body = {"new_domain": name, "registrar": main.domain.registrar_id, "main_code": "en-zw", "code": "en-ca", **extra}
    return api.post(f"/api/sites/{main.pk}/hreflang/", body, format="json")


def make_copy(api, main, name="glow-ca.test", **extra) -> Site:
    resp = post_copy(api, main, name, **extra)
    assert resp.status_code == 201, resp.data
    return Site.objects.get(pk=resp.data["id"])


@pytest.fixture
def main(make_site):
    return launch(make_site("glow.test"))


# --- codes and addresses -----------------------------------------------------------------------------------------


def test_codes_are_language_country_of_one_language():
    assert hreflang.normalize_code(" en_ca ") == "en-CA"
    for bad in ("en", "english-CA", "en-CAN", ""):
        with pytest.raises(HreflangError):
            hreflang.normalize_code(bad)
    assert hreflang.codes_problem("en-ZW", "en-CA") is None
    assert "different countries" in hreflang.codes_problem("en-CA", "en-CA")
    assert "language" in hreflang.codes_problem("en-ZW", "fr-CA")


def test_the_main_domain_is_moved_only_where_it_is_the_host():
    pattern = hreflang.address_pattern("glow.test")
    text = ('<link rel="canonical" href="https://glow.test/a/"> <a href="//www.glow.test/b">'
            ' share?u=https%3A%2F%2Fglow.test%2Fc http://GLOW.test/'
            ' https://glow.test.ua/ https://notglow.test/ glow.test in a sentence')  # fmt: skip
    assert hreflang.rewrite(text, pattern, "glow-ca.test") == (
        '<link rel="canonical" href="https://glow-ca.test/a/"> <a href="//glow-ca.test/b">'
        " share?u=https%3A%2F%2Fglow-ca.test%2Fc http://glow-ca.test/"
        " https://glow.test.ua/ https://notglow.test/ glow.test in a sentence"
    )


# --- making a copy -------------------------------------------------------------------------------------------------


def test_a_copy_is_made_from_its_main_site_only(api, main, make_site, staff):
    from apps.projects.access import default_project

    main.domain.project = default_project(staff)
    main.domain.save()
    resp = api.post("/api/sites/", {"new_domain": "x.test", "registrar": main.domain.registrar_id,
                                    "kind": "hreflang"}, format="json")  # fmt: skip
    assert resp.status_code == 400 and "main site" in str(resp.data["kind"])

    copy = make_copy(api, main)
    main.refresh_from_db()
    assert (copy.kind, copy.hreflang_of, copy.hreflang_code, main.hreflang_code) == ("hreflang", main, "en-CA", "en-ZW")
    assert copy.look_seed == main.look_seed and copy.domain.project_id == main.domain.project_id

    again = post_copy(api, main, "y.test", main_code="en-ZW", code="en-GB")
    assert again.status_code == 400 and "already has" in again.data["detail"]
    assert post_copy(api, copy, "z.test", main_code="en-CA", code="en-GB").status_code == 400
    wrong = post_copy(api, make_site("other.test"), "o-ca.test", code="fr-CA")
    assert wrong.status_code == 400 and "language" in wrong.data["detail"]
    assert not Site.objects.filter(domain__name="o-ca.test").exists(), "a refused copy leaves no site behind"


def test_a_site_with_several_languages_cannot_have_a_copy(main):
    from apps.aigen.models import GenerationSpec

    GenerationSpec.objects.create(site=main, brand_name="B", topic="t", primary_locale="en-ZW", extra_locales=["fr-FR"])
    main.refresh_from_db()
    assert "several languages" in hreflang.main_blocker(main)


def test_the_copy_waits_for_its_main_site(api, make_site):
    main = make_site("glow.test")
    copy = make_copy(api, main)
    resp = api.post("/api/sites/launch/", {"ids": [copy.pk]}, format="json")
    assert resp.status_code == 400 and "not deployed yet" in resp.data["detail"]


# --- deploying it --------------------------------------------------------------------------------------------------


def test_the_copy_serves_the_main_release_on_its_own_addresses(api, main):
    copy = launch(make_copy(api, main))
    page = live(copy)
    assert 'href="https://glow-ca.test/"' in page and "https://glow.test" not in page
    assert "https://glow-ca.test/" in live(copy, "robots.txt")
    assert Release.objects.get(site=copy, name=copy.current_release).source == main.current_release
    assert hreflang.in_step(copy)


def test_both_sites_send_the_link_header_once_the_copy_is_live(api, main):
    assert "Link" not in snippet(main)
    copy = make_copy(api, main)
    assert "Link" not in snippet(main), "no header naming a copy that does not answer yet"
    launch(copy)
    value = ('<https://glow.test{http.request.uri}>; rel="alternate"; hreflang="en-ZW", '
             '<https://glow-ca.test{http.request.uri}>; rel="alternate"; hreflang="en-CA", '
             '<https://glow.test{http.request.uri}>; rel="alternate"; hreflang="x-default"')  # fmt: skip
    for site in (main, copy):
        conf = snippet(site)
        assert f"header @hreflang_page Link `{value}`" in conf
        assert "@hreflang_page {\n\t\tpath */\n\t\tfile {path}index.html\n" in conf
        assert "handle_errors" in conf and "Link" not in conf.split("handle_errors")[1], "never on an error page"
    state = api.get(f"/api/sites/{copy.pk}/").data["hreflang"]
    assert state["role"] == "copy" and state["main"]["domain"] == "glow.test" and len(state["header"]) == 3


def test_the_copy_follows_its_main_site(api, main, django_capture_on_commit_callbacks):
    copy = launch(make_copy(api, main))
    with django_capture_on_commit_callbacks(execute=True):
        run_job(create_job("redeploy_site", main).pk)
    main.refresh_from_db()
    copy.refresh_from_db()
    assert hreflang.copied_release(copy) == main.current_release
    with django_capture_on_commit_callbacks(execute=True):
        rollback(main)
    main.refresh_from_db()
    copy.refresh_from_db()
    assert hreflang.copied_release(copy) == main.current_release, "back with it"
    with pytest.raises(BuildFailed, match="follows its main site"):
        rollback(copy)


def test_the_sweep_brings_a_copy_its_deploy_missed(api, main):
    copy = launch(make_copy(api, main))
    run_job(create_job("redeploy_site", main).pk)  # its on-commit sync never ran (a worker down, say)
    copy.refresh_from_db()
    assert not hreflang.in_step(copy)
    busy = create_job("move_site", copy, params={"server_id": copy.server_id})
    Job.objects.filter(pk=busy.pk).update(status=Job.Status.RUNNING)
    assert hreflang.sync_all() == {"started": []}, "a job of the copy is running: the next sweep"
    Job.objects.filter(pk=busy.pk).update(status=Job.Status.SUCCEEDED)
    assert hreflang.sync_all() == {"started": [copy.pk]}
    copy.refresh_from_db()
    assert hreflang.in_step(copy) and hreflang.sync_all() == {"started": []}


# --- changing and deleting -----------------------------------------------------------------------------------------


def test_new_codes_go_live_on_both(api, main):
    copy = launch(make_copy(api, main))
    resp = api.patch(f"/api/sites/{main.pk}/hreflang/", {"code": "en-au", "x_default": False}, format="json")
    assert resp.status_code == 200, resp.data
    assert [h["hreflang"] for h in resp.data["header"]] == ["en-ZW", "en-AU"]
    for site in (main, copy):
        assert 'hreflang="en-AU"' in snippet(site) and "x-default" not in snippet(site)
    bad = api.patch(f"/api/sites/{copy.pk}/hreflang/", {"main_code": "en-AU"}, format="json")
    assert bad.status_code == 400
    copy.refresh_from_db()
    assert copy.hreflang_code == "en-AU", "a refused change saves nothing"


def test_deleting_the_copy_takes_the_header_off_its_main_site(api, main, staff):
    copy = launch(make_copy(api, main))
    with pytest.raises(SiteBusy, match="delete it first"):
        delete_site(main, staff)
    delete_site(copy, staff)
    assert "Link" not in snippet(main)
    main.refresh_from_db()
    assert hreflang.pair(main) is None and hreflang.main_blocker(main) is None


def test_a_copy_is_not_edited_nor_given_links(api, main):
    from apps.cms.sources import NoContent, source_for
    from apps.linkplacement.donors import buildable

    copy = launch(make_copy(api, main))
    with pytest.raises(NoContent, match="main site"):
        source_for(copy)
    assert "main site" in buildable(copy)
    assert api.post(f"/api/sites/{copy.pk}/new_look/").status_code == 400


def test_posts_are_planned_on_the_main_site(api, main):
    copy = launch(make_copy(api, main))
    assert api.put(f"/api/publishing/sites/{copy.pk}/plan/", {"enabled": False}, format="json").status_code == 400
    listed = [r["site"] for r in api.get("/api/publishing/").data["results"]]
    assert main.pk in listed and copy.pk not in listed


def test_a_link_header_is_read_link_by_link():
    value = ('<https://glow.test/>; rel="alternate"; hreflang="en-ZW", <https://glow-ca.test/>; rel=alternate; '
             'hreflang="en-CA",<https://glow.test/>;rel="alternate";hreflang="x-default", '
             "<https://x.test/s.css>; rel=preload")  # fmt: skip
    assert hreflang.parse_links(value) == [
        {"url": "https://glow.test/", "rel": "alternate", "hreflang": "en-ZW"},
        {"url": "https://glow-ca.test/", "rel": "alternate", "hreflang": "en-CA"},
        {"url": "https://glow.test/", "rel": "alternate", "hreflang": "x-default"},
        {"url": "https://x.test/s.css", "rel": "preload"},
    ]
    assert hreflang.parse_links("") == []


def test_the_live_check_asks_both_home_pages(api, main, monkeypatch):
    import httpx

    from apps.core import http
    from apps.infra.models import HostingProvider, Server

    copy = launch(make_copy(api, main))
    own = HostingProvider.objects.create(name="own", api_type="manual")
    real = Server.objects.create(provider=own, name="node-real", ipv4="203.0.113.9", status=Server.Status.ACTIVE)
    Site.objects.filter(pk__in=[main.pk, copy.pk]).update(server=real)
    sent = link_header(main.pk)

    def answer(request: httpx.Request) -> httpx.Response:
        assert request.url.path == "/"
        link = sent if request.url.host == "glow.test" else sent.split(", <https://glow.test/>")[0]
        return httpx.Response(200, headers={"Link": link})

    monkeypatch.setattr(http, "TRANSPORT_OVERRIDE", httpx.MockTransport(answer))
    rows = {r["site"]: r for r in api.post(f"/api/sites/{main.pk}/hreflang/check/").data["sites"]}
    assert rows["glow.test"]["ok"] is True and len(rows["glow.test"]["found"]) == 3
    assert rows["glow-ca.test"]["ok"] is False, "x-default missing on the copy"
    assert [f["hreflang"] for f in rows["glow-ca.test"]["found"]] == ["en-CA", "en-ZW"]


def link_header(site_id: int) -> str:
    return hreflang.link_header(Site.objects.get(pk=site_id), "/")
