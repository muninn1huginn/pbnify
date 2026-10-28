from unittest.mock import patch

import pytest
from django.contrib.auth import get_user_model
from rest_framework.test import APIClient

from apps.builder.look import Look
from apps.core.jobs import create_job, run_job
from apps.dns.models import DnsProvider
from apps.domains.models import Domain
from apps.sites.models import Site
from apps.wayback import cdx
from apps.wayback.models import WaybackSnapshotPlan

from .fake_archive import FakeArchive

pytestmark = pytest.mark.django_db


@pytest.fixture
def staff(db):
    return get_user_model().objects.create_user("op", password="pw-12345", is_staff=True, is_superuser=True)


@pytest.fixture
def api(staff):
    c = APIClient()
    c.force_authenticate(staff)
    c.force_login(staff)  # session too, for preview views
    return c


@pytest.fixture
def archive(settings, tmp_path):
    settings.WAYBACK_ROOT = tmp_path / "wayback"
    settings.WAYBACK_MAX_BROKEN_LINKS = 0.5
    cdx.TRANSPORT_OVERRIDE = FakeArchive().transport()
    yield
    cdx.TRANSPORT_OVERRIDE = None


def test_auth_required_and_login(staff):
    c = APIClient(enforce_csrf_checks=True)
    assert c.get("/api/domains/").status_code == 403
    assert c.get("/api/auth/me/").status_code == 401
    csrf = c.cookies["csrftoken"].value
    assert c.post("/api/auth/login/", {"username": "op", "password": "bad"}, HTTP_X_CSRFTOKEN=csrf).status_code == 400
    r = c.post("/api/auth/login/", {"username": "op", "password": "pw-12345"}, format="json", HTTP_X_CSRFTOKEN=csrf)
    assert r.status_code == 200 and r.json()["username"] == "op"
    assert c.get("/api/domains/").status_code == 200


def test_non_staff_cannot_login(db):
    get_user_model().objects.create_user("viewer", password="pw-12345")
    r = APIClient().post("/api/auth/login/", {"username": "viewer", "password": "pw-12345"}, format="json")
    assert r.status_code == 400


def test_domains_bulk_create_filter_approve(api, fakes):
    payload = {"names": ["A.test", "b.test", "a.test."], "registrar": fakes["registrar"].pk}
    r = api.post("/api/domains/bulk_create/", payload, format="json")
    assert r.json()["created"] == 2
    assert api.post("/api/domains/bulk_create/", {"names": ["b.test", "c.test"]}, format="json").json() == {
        "created": 1, "skipped_existing": ["b.test"]}  # fmt: skip
    rows = api.get("/api/domains/?q=a.test").json()["results"]
    assert [d["name"] for d in rows] == ["a.test"]
    ids = [d["id"] for d in api.get("/api/domains/").json()["results"]]
    assert api.post("/api/domains/approve_purchase/", {"ids": ids, "max_price": "12"}, format="json").json() == {
        "approved": 3
    }
    assert set(Domain.objects.values_list("status", flat=True)) == {"approved"}


def test_generated_site_flow(api, fakes):
    domain = Domain.objects.create(name="glow.test", registrar=fakes["registrar"], status="approved",
                                   purchase_price=10, purchase_approved_at="2026-10-01T00:00:00Z")  # fmt: skip
    site = api.post("/api/sites/", {"domain": domain.pk, "kind": "generated", "locale": "en"}, format="json").json()
    brand = {"brand_name": "Glow Notes", "cosmetic_niche": "skincare", "market": "PL", "locale": "en"}
    assert api.put(f"/api/sites/{site['id']}/brand/", brand, format="json").status_code == 200
    refused = api.post("/api/sites/launch/", {"ids": [site["id"]]}, format="json")
    assert refused.status_code == 400 and "not approved" in refused.json()["detail"], "said at once, no job to fail"
    api.post(f"/api/sites/{site['id']}/approve_brand/")
    job = api.post("/api/sites/launch/", {"ids": [site["id"]]}, format="json").json()[0]
    launched = api.get(f"/api/jobs/{job['id']}/").json()
    assert launched["status"] == "succeeded", launched["error"]
    assert [st["status"] for st in launched["steps"]] == ["done"] * 9
    detail = api.get(f"/api/sites/{site['id']}/").json()
    assert detail["status"] == "live" and detail["brand"]["brand_name"] == "Glow Notes"
    # editing an approved brand requires re-approval
    api.put(f"/api/sites/{site['id']}/brand/", {**brand, "tagline": "new"}, format="json")
    assert api.get(f"/api/sites/{site['id']}/brand/").json()["approval_status"] == "proposed"
    # build preview: links relative to the page, the site's stylesheet inlined, sandboxed
    url = detail["preview_urls"]["build"]
    r = APIClient().get(url)  # no session: the signed token is the credential
    html = r.content.decode()
    assert r.status_code == 200 and "sandbox" in r["Content-Security-Policy"]
    css = Look.for_site(Site.objects.get(pk=site["id"])).css_path
    assert 'rel="stylesheet"' not in html and "<style>" in html and 'href="/' not in html
    assert APIClient().get(url + css).status_code == 200
    dash = api.get("/api/dashboard/").json()
    assert dash["sites_by_status"] == {"live": 1} and sum(x["sites"] for x in dash["servers"]) == 1
    assert dash["server_totals"]["sites"] == 1 and "security" not in dash


def test_wayback_flow_and_preview_security(api, fakes, archive):
    domain = Domain.objects.create(name="glow.test", registrar=fakes["registrar"], source="owned")
    site = api.post("/api/sites/", {"domain": domain.pk, "kind": "wayback"}, format="json").json()
    assert WaybackSnapshotPlan.objects.filter(site_id=site["id"]).exists(), "plan auto-created"
    bad = api.patch(f"/api/sites/{site['id']}/wayback/", {"target_timestamp": "2016", "timestamp_set_manually": True},
                    format="json")  # fmt: skip
    assert bad.status_code == 400
    api.patch(f"/api/sites/{site['id']}/wayback/", {"target_timestamp": "20160301", "timestamp_set_manually": True},
              format="json")  # fmt: skip
    job = api.post(f"/api/sites/{site['id']}/wayback/restore/").json()
    assert job["status"] == "succeeded", job["error"]
    plan = api.get(f"/api/sites/{site['id']}/wayback/").json()
    assert plan["review_status"] == "passed" and plan["files_summary"]["saved"] >= 5

    url = api.get(f"/api/sites/{site['id']}/").json()["preview_urls"]["wayback"]
    anon = APIClient()  # no session: the signed token is the credential
    r = anon.get(url)
    assert r.status_code == 200 and b"Glow Notes" in b"".join(r.streaming_content)
    csp = r["Content-Security-Policy"]
    assert csp.startswith("sandbox") and "allow-same-origin" not in csp
    assert anon.get(url + "about/").status_code == 200
    assert anon.get(url + "css/site.css").status_code == 200
    assert anon.get(url + "../../../../etc/passwd").status_code == 404
    assert anon.get(url + "%2e%2e/%2e%2e/cdx.json").status_code == 404
    assert anon.get(f"/preview/sites/{site['id']}/wayback/").status_code == 404  # unsigned path
    token = url.split("/")[2]
    assert anon.get(url.replace(token, token[:-2] + "xx")).status_code == 404  # forged signature


def test_preview_token_expires(api, make_site, settings, monkeypatch):
    from django.core import signing

    from apps.api import preview

    token = signing.dumps({"s": 1, "k": "wayback"}, salt=preview.SALT, compress=True)
    # older than the age a token may have (never the clock patched: a class that keeps time.time, as DRF's
    # throttling does when it is imported meanwhile, would keep the patched one for every test after)
    monkeypatch.setattr(preview, "TOKEN_MAX_AGE", -1)
    assert APIClient().get(f"/preview/{token}/").status_code == 404


def test_jobs_list_and_detail(api, make_site):
    site = make_site()
    run_job(create_job("launch_site", site).pk)
    rows = api.get("/api/jobs/?status=succeeded").json()["results"]
    assert len(rows) == 1 and rows[0]["target_model"] == "site"
    detail = api.get(f"/api/jobs/{rows[0]['id']}/").json()
    assert len(detail["steps"]) == 9 and "done" in detail["log"]
    assert api.post(f"/api/jobs/{rows[0]['id']}/retry/").status_code == 400
    assert api.get("/api/servers/").json()["results"][0]["site_count"] == 1


def test_site_overview_shows_domain_dns_server_and_launch_path(api, make_site, settings):
    from datetime import timedelta

    from django.utils import timezone

    from apps.dns.models import DnsProvider

    site = make_site("glow.test")
    site.domain.expires_at = timezone.localdate() + timedelta(days=10)
    site.domain.save()
    ov = api.get(f"/api/sites/{site.pk}/").json()["overview"]
    assert ov["domain"]["registrar"]["name"] == "fr" and ov["domain"]["expiry_warning"] is True
    assert ov["server"] is None and [p["state"] for p in ov["launch_path"]][2] == "pending"

    job = create_job("launch_site", site)
    assert run_job(job.pk).status == "succeeded"
    ov = api.get(f"/api/sites/{site.pk}/").json()["overview"]
    assert ov["server"]["site_count"] == 1 and ov["server"]["provider"]["name"] == "fh"
    assert {r["type"] for r in ov["dns"]["records"]} == {"A"} and ov["dns"]["zone_id"]
    assert all(p["state"] == "done" for p in ov["launch_path"]), ov["launch_path"]

    # a failed launch points at its stage; Cloudflare zones link to the dashboard
    cf = DnsProvider.objects.create(name="cf", api_type="cloudflare", credentials={"account_id": "acc1"})
    site.domain.refresh_from_db()  # the launch filled in the zone
    site.domain.dns_provider = cf
    site.domain.save()
    job = create_job("launch_site", site)
    job.status = "failed"
    job.save()
    job.steps.filter(name="build_and_upload").update(status="failed", error="broken internal link /x.css\ntrace")
    ov = api.get(f"/api/sites/{site.pk}/").json()["overview"]
    release = next(p for p in ov["launch_path"] if p["key"] == "release")
    assert release == {"key": "release", "label": "Release", "state": "failed",
                       "error": "broken internal link /x.css", "job": job.pk}  # fmt: skip
    assert ov["dns"]["dashboard_url"] == "https://dash.cloudflare.com/acc1/glow.test/dns/records"


def test_uptime_card_and_check_now(api, make_site):
    from datetime import timedelta

    from django.utils import timezone

    from apps.monitoring.alerts import open_alert
    from apps.monitoring.models import SiteCheck

    site = make_site("glow.test")
    assert api.post(f"/api/sites/{site.pk}/health_check/").status_code == 400  # not placed yet
    job = create_job("launch_site", site)
    assert run_job(job.pk).status == "succeeded"
    SiteCheck.objects.create(site=site, ok=False, response_ms=900, checked_at=timezone.now() - timedelta(days=3))
    SiteCheck.objects.create(site=site, ok=True, response_ms=100, ssl_days_left=60)
    open_alert(f"site:{site.pk}:down", "Site glow.test is down", ["glow.test"],
               event_type="monitoring.site_down", obj=site)  # fmt: skip
    up = api.post(f"/api/sites/{site.pk}/health_check/").json()["overview"]["uptime"]  # adds an OK local probe
    assert up["last"]["ok"] is True
    assert up["windows"]["24h"]["checks"] == 2 and up["windows"]["24h"]["uptime_pct"] == 100.0
    assert up["windows"]["7d"]["checks"] == 3 and up["windows"]["7d"]["uptime_pct"] == 66.67
    assert up["ssl_days_left"] == 60
    assert [a["message"] for a in up["open_alerts"]] == ["Site glow.test is down"]


def test_release_history_and_rollback_to_a_chosen_release(api, make_site, settings):
    settings.DEPLOY_KEEP_RELEASES = 2
    site = make_site("glow.test")
    assert run_job(create_job("launch_site", site).pk).status == "succeeded"
    for _ in range(2):
        assert run_job(create_job("redeploy_site", site).pk).status == "succeeded"
    rel = api.get(f"/api/sites/{site.pk}/").json()["overview"]["releases"]
    assert len(rel) == 3 and rel[0]["current"] and rel[1]["previous"] and rel[0]["files"] > 0
    assert [r["on_server"] for r in rel] == [True, True, False]  # the node keeps the newest 2
    r = api.post(f"/api/sites/{site.pk}/rollback/", {"release": rel[2]["name"]}, format="json")
    assert r.status_code == 400 and "no longer on the server" in r.json()["detail"]
    r = api.post(f"/api/sites/{site.pk}/rollback/", {"release": rel[1]["name"]}, format="json")
    assert r.status_code == 200 and r.json()["release"] == rel[1]["name"]
    rel = api.get(f"/api/sites/{site.pk}/").json()["overview"]["releases"]
    assert rel[1]["current"] and rel[0]["previous"] and rel[1]["activated_at"]


def test_delete_site_everywhere_but_keep_the_domain(api, make_site, settings):
    from apps.core.models import AuditLog
    from apps.deploy.deployers import get_deployer
    from apps.monitoring.alerts import open_alert
    from apps.monitoring.models import Alert
    from apps.sites.models import Site

    site = make_site("glow.test")
    assert run_job(create_job("launch_site", site).pk).status == "succeeded"
    site.refresh_from_db()
    node = get_deployer(site.server).site_root("glow.test")
    assert node.exists() and (settings.BUILD_ROOT / "glow.test").exists()
    open_alert(f"site:{site.pk}:down", "Site glow.test is down", ["glow.test"],
               event_type="monitoring.site_down", obj=site)  # fmt: skip

    assert api.delete(f"/api/sites/{site.pk}/").status_code == 400  # no confirmation
    busy = create_job("redeploy_site", site)
    assert api.delete(f"/api/sites/{site.pk}/?confirm=glow.test").status_code == 409
    busy.status = "cancelled"
    busy.save()

    r = api.delete(f"/api/sites/{site.pk}/?confirm=GLOW.test")
    assert r.status_code == 200 and r.json()["undeployed"] is True, r.json()
    assert not Site.objects.filter(pk=site.pk).exists()
    assert not node.exists() and not (settings.BUILD_ROOT / "glow.test").exists()
    assert not Alert.objects.filter(resolved_at__isnull=True).exists()
    assert AuditLog.objects.filter(details__action="site_deleted", details__domain="glow.test").exists()
    domain = Domain.objects.get(name="glow.test")
    assert domain.status == "configured" and domain.dns_zone_id  # the domain and its zone stay


def test_a_new_site_with_a_deleted_sites_id_shows_only_its_own_jobs(api, make_site):
    from datetime import timedelta

    from apps.core.models import Job

    old = make_site("old.test")
    old_job = create_job("launch_site", old)
    old_job.status = "failed"
    old_job.save()
    assert api.delete(f"/api/sites/{old.pk}/?confirm=old.test").status_code == 200
    old_job.refresh_from_db()
    assert old_job.object_id == "" and old_job.object_repr == "old.test"  # kept as history, no longer on the id

    # An older job still on the new site's id (as after a sequence reset gave a deleted site's id out again).
    new = make_site("new.test")
    stale = Job.objects.create(
        job_type="launch_site", content_type=old_job.content_type, object_id=str(new.pk), status="failed"
    )
    Job.objects.filter(pk=stale.pk).update(created_at=new.created_at - timedelta(days=1))
    own = create_job("launch_site", new)
    assert [j["id"] for j in api.get(f"/api/sites/{new.pk}/jobs/").json()] == [own.pk]


def test_delete_refused_when_the_server_cannot_be_cleaned(api, make_site, monkeypatch):
    from apps.deploy import deployers
    from apps.sites.models import Site

    site = make_site("glow.test")
    assert run_job(create_job("launch_site", site).pk).status == "succeeded"

    def boom(self, domain):
        raise OSError("ssh: connect to host 192.0.2.10 port 22: Connection refused")

    monkeypatch.setattr(deployers.LocalDeployer, "remove", boom)
    r = api.delete(f"/api/sites/{site.pk}/?confirm=glow.test")
    assert r.status_code == 502 and "nothing was deleted" in r.json()["detail"]
    assert Site.objects.filter(pk=site.pk).exists()


def test_site_with_a_new_domain_in_one_step(api, fakes):
    cf = DnsProvider.objects.create(name="cf", api_type="cloudflare")
    payload = {"new_domain": " https://PCLightning.com/ ", "registrar": fakes["registrar"].pk,
               "dns_provider": cf.pk, "kind": "wayback"}  # fmt: skip
    r = api.post("/api/sites/", payload, format="json")
    assert r.status_code == 201, r.json()
    domain = Domain.objects.get(name="pclightning.com")
    assert domain.registrar == fakes["registrar"] and domain.dns_provider == cf
    assert r.json()["domain_name"] == "pclightning.com" and r.json()["wayback_plan"]

    again = api.post("/api/sites/", {"new_domain": "pclightning.com", "kind": "generated"}, format="json")
    assert again.status_code == 400 and "already has a site" in str(again.json())
    assert api.post("/api/sites/", {"new_domain": "free.test", "kind": "generated"}, format="json").status_code == 400
    assert api.post("/api/sites/", {"new_domain": "not a domain", "registrar": fakes["registrar"].pk,
                                    "kind": "generated"}, format="json").status_code == 400  # fmt: skip
    assert api.post("/api/sites/", {"kind": "generated"}, format="json").status_code == 400


def test_site_on_an_existing_domain_keeps_its_zone(api, fakes):
    cf = DnsProvider.objects.create(name="cf", api_type="cloudflare")
    zoned = Domain.objects.create(name="zoned.test", registrar=fakes["registrar"], dns_provider=fakes["dns"],
                                  dns_zone_id="z1")  # fmt: skip
    r = api.post("/api/sites/", {"domain": zoned.pk, "dns_provider": cf.pk, "kind": "generated"}, format="json")
    assert r.status_code == 400 and "already has a zone" in str(r.json())
    free = Domain.objects.create(name="free.test", registrar=fakes["registrar"])
    r = api.post("/api/sites/", {"domain": free.pk, "dns_provider": cf.pk, "kind": "generated"}, format="json")
    assert r.status_code == 201
    free.refresh_from_db()
    assert free.dns_provider == cf


def test_delete_everything_gives_the_domain_back(api, make_site, monkeypatch):
    from apps.dns.adapters import FakeDns
    from apps.domains.adapters import FakeRegistrar
    from apps.sites.models import Site

    site = make_site("gone.test")
    assert run_job(create_job("launch_site", site).pk).status == "succeeded"
    domain = Domain.objects.get(name="gone.test")
    assert domain.original_nameservers == FakeRegistrar.default_nameservers  # recorded before switching to DNS
    assert FakeRegistrar._owned["gone.test"].nameservers != FakeRegistrar.default_nameservers
    assert "gone.test" in FakeDns.zones

    def broken(self, zone_id):
        raise OSError("Cloudflare is down")

    monkeypatch.setattr(FakeDns, "delete_zone", broken)
    r = api.delete(f"/api/sites/{site.pk}/?confirm=gone.test&everything=1")
    assert r.status_code == 502 and "nothing was deleted" in r.json()["detail"]
    assert Site.objects.filter(pk=site.pk).exists() and Domain.objects.filter(name="gone.test").exists()  # retry

    monkeypatch.undo()
    r = api.delete(f"/api/sites/{site.pk}/?confirm=gone.test&everything=1")
    assert r.status_code == 200 and r.json()["domain_removed"], r.json()
    assert not Domain.objects.filter(name="gone.test").exists() and "gone.test" not in FakeDns.zones
    assert FakeRegistrar._owned["gone.test"].nameservers == FakeRegistrar.default_nameservers


def test_bulk_delete_goes_on_past_a_failure(api, make_site, fakes, monkeypatch):
    from apps.deploy import deployers
    from apps.sites.models import Site

    sites = [make_site(f"bulk{i}.test") for i in range(3)]
    for site in sites:
        assert run_job(create_job("launch_site", site).pk).status == "succeeded"
    bare = Domain.objects.create(name="bare.test", registrar=fakes["registrar"])
    ids = [s.domain_id for s in sites] + [bare.pk]
    wrong = api.post("/api/domains/bulk_delete/", {"ids": ids, "confirm": "delete 3"}, format="json")
    assert wrong.status_code == 400

    kept = api.post("/api/domains/bulk_delete/", {"ids": [bare.pk], "confirm": "delete 1"}, format="json").json()
    assert kept["kept"] == ["bare.test"] and Domain.objects.filter(pk=bare.pk).exists()  # no site, domain stays

    original = deployers.LocalDeployer.remove

    def flaky(self, domain):
        if domain == "bulk1.test":
            raise OSError("ssh: Connection refused")
        return original(self, domain)

    monkeypatch.setattr(deployers.LocalDeployer, "remove", flaky)
    r = api.post("/api/domains/bulk_delete/", {"ids": ids, "confirm": "Delete 4", "everything": True},
                 format="json").json()  # fmt: skip
    # One background job per domain: the failing one fails on its own and says why.
    by_domain = {j["object_repr"]: j for j in r["jobs"]}
    assert sorted(by_domain) == ["bare.test", "bulk0.test", "bulk1.test", "bulk2.test"] and r["kept"] == []
    assert {d: j["status"] for d, j in by_domain.items()} == {
        "bare.test": "succeeded",
        "bulk0.test": "succeeded",
        "bulk1.test": "failed",
        "bulk2.test": "succeeded",
    }
    assert "Connection refused" in by_domain["bulk1.test"]["error"]
    assert list(Site.objects.values_list("domain__name", flat=True)) == ["bulk1.test"]
    assert list(Domain.objects.values_list("name", flat=True)) == ["bulk1.test"]


def test_domains_list_carries_sites_and_their_filters(api, make_site, fakes):
    site = make_site("shop.test", brand_name="Glow Shop")
    Domain.objects.create(name="spare.test", registrar=fakes["registrar"])
    rows = api.get("/api/domains/").json()["results"]
    by_name = {r["name"]: r for r in rows}
    assert by_name["shop.test"]["site"]["id"] == site.pk and by_name["shop.test"]["site"]["brand_name"] == "Glow Shop"
    assert by_name["spare.test"]["site"] is None
    names = lambda q: [r["name"] for r in api.get(f"/api/domains/?{q}").json()["results"]]  # noqa: E731
    assert names("has_site=false") == ["spare.test"] and names(f"site_status={site.status}") == ["shop.test"]
    assert names("q=glow") == ["shop.test"] and names("site_kind=wayback") == []


def test_dashboard_series_kpis_and_attention(api, make_site):
    from django.utils import timezone

    from apps.core.models import Job
    from apps.monitoring.models import SiteCheck

    site = make_site("dash.test")
    now = timezone.now()
    fixed = create_job("launch_site", site)
    Job.objects.filter(pk=fixed.pk).update(status="failed", finished_at=now, error="dns: boom")
    assert run_job(create_job("launch_site", site).pk).status == "succeeded"  # a later success fixes it
    other = create_job("redeploy_site", site)
    Job.objects.filter(pk=other.pk).update(status="failed", finished_at=now, error="rsync: gone")
    SiteCheck.objects.create(site=site, ok=True, response_ms=100)
    SiteCheck.objects.create(site=site, ok=False, response_ms=300)

    d = api.get("/api/dashboard/?days=7").json()
    assert d["days"] == 7 and len(d["daily"]) == 7 and len(d["traffic_daily"]) == 7
    assert d["daily"][-1]["uptime_pct"] == 50.0 and d["kpis"]["uptime"]["avg_response_ms"] == 200
    assert [j["id"] for j in d["attention"]["failed_jobs"]] == [other.pk]  # the fixed failure is not news
    assert d["kpis"]["sites_live"] == 1 and d["daily"][-1]["sites_live"] == 1
    assert api.get("/api/dashboard/?days=11").json()["days"] == 30  # only 7/30/90


def test_a_dismissed_failure_leaves_the_dashboard_until_it_fails_again(api, make_site):
    from django.utils import timezone

    from apps.core.models import Job

    site = make_site("dismiss.test")
    job = create_job("redeploy_site", site)
    Job.objects.filter(pk=job.pk).update(status="failed", finished_at=timezone.now(), error="rsync: gone")
    failed = lambda: [j["id"] for j in api.get("/api/dashboard/").json()["attention"]["failed_jobs"]]  # noqa: E731
    assert failed() == [job.pk]
    assert api.post(f"/api/jobs/{job.pk}/dismiss/").json()["dismissed_at"]
    assert failed() == []
    assert [j["id"] for j in api.get("/api/jobs/?status=failed").json()["results"]] == [job.pk]  # still a failure
    with patch("apps.api.views.enqueue_job"):
        api.post(f"/api/jobs/{job.pk}/retry/")
    Job.objects.filter(pk=job.pk).update(status="failed", finished_at=timezone.now())
    assert failed() == [job.pk]  # retried and failed again: news again
    ok = create_job("redeploy_site", site)
    assert api.post(f"/api/jobs/{ok.pk}/dismiss/").status_code == 400  # only failures


def test_new_look_gives_the_site_a_new_seed(api, make_site):
    site = make_site()
    seed = site.look_seed
    assert api.post(f"/api/sites/{site.pk}/new_look/").status_code == 200
    site.refresh_from_db()
    assert site.look_seed and site.look_seed != seed


def test_jobs_summary_counts_states_and_types(api, make_site):
    from datetime import timedelta

    from django.utils import timezone

    from apps.core.models import Job

    site = make_site("tally.test")
    done = create_job("redeploy_site", site)
    Job.objects.filter(pk=done.pk).update(status="succeeded", finished_at=timezone.now())
    old = create_job("launch_site", site)
    Job.objects.filter(pk=old.pk).update(status="failed", finished_at=timezone.now() - timedelta(days=2))
    create_job("wayback_analyze", site)  # pending
    r = api.get("/api/jobs/summary/").json()
    assert (r["running"], r["waiting"], r["failed_24h"], r["succeeded_24h"], r["total"]) == (1, 0, 0, 1, 3)
    assert {t["value"] for t in r["types"]} == {"redeploy_site", "launch_site", "wayback_analyze"}


def test_the_dashboard_shows_the_busiest_servers_and_counts_them_all(api, fakes):
    from apps.infra.models import Server

    for i in range(10):
        Server.objects.create(provider=fakes["hosting"], name=f"n{i}", ipv4=f"203.0.113.{i + 1}", status="active",
                              capacity=10, monthly_cost=5, security={"ok": i != 9, "checks": []})  # fmt: skip
    d = api.get("/api/dashboard/").json()
    assert len(d["servers"]) == 8 and d["servers"][0]["name"] == "n9", "a failing audit first, then the busiest"
    assert d["server_totals"] == {"servers": 10, "sites": 0, "capacity": 100} and d["monthly_cost"] == "50.00"


def test_monitoring_uptime_expiry_and_alerts(api, make_site, fakes, monkeypatch):
    from datetime import timedelta

    from django.utils import timezone

    from apps.infra.models import Server
    from apps.monitoring.models import Alert, SiteCheck

    server = Server.objects.create(provider=fakes["hosting"], name="mon-1", ipv4="203.0.113.9", status="active")
    site = make_site("watch.test", status=Domain.Status.LIVE)
    health = {"ok": False, "status_code": 502, "ssl_days_left": 12}
    Site.objects.filter(pk=site.pk).update(server=server, status="live", last_health=health)
    for ok in (True, True, True, False):
        SiteCheck.objects.create(site=site, ok=ok, response_ms=200)
    Domain.objects.filter(pk=site.domain_id).update(expires_at=timezone.localdate() + timedelta(days=20))
    Alert.objects.create(key=f"site:{site.pk}:down", message="Site watch.test is down", affected=["watch.test"])

    r = api.get("/api/monitoring/?days=7").json()
    row = api.get("/api/monitoring/sites/?days=7").json()["results"][0]
    assert (row["domain"], row["up"], row["uptime_pct"], row["checks"]) == ("watch.test", False, 75.0, 4)
    assert len(row["daily"]) == 7 and row["daily"][-1] == 75.0
    assert r["summary"]["down"] == 1 and r["summary"]["open_alerts"] == 1 and r["summary"]["expiring_30"] == 2
    assert {(e["kind"], e["days_left"]) for e in r["expiring"]} == {("domain", 20), ("ssl", 12)}

    alert = r["alerts"][0]["id"]
    assert api.post(f"/api/monitoring/alerts/{alert}/resolve/").status_code == 200
    assert api.get("/api/monitoring/").json()["summary"]["open_alerts"] == 0

    # a certificate that could not be read (null) is not "expiring", and does not break the sort (it gave a 500)
    unread = make_site("nocert.test", status=Domain.Status.LIVE)
    Site.objects.filter(pk=unread.pk).update(
        server=server, status="live", last_health={"ok": False, "ssl_days_left": None}
    )
    r = api.get("/api/monitoring/?days=7")
    assert r.status_code == 200
    assert {(e["kind"], e["days_left"]) for e in r.json()["expiring"]} == {("domain", 20), ("ssl", 12)}
    assert r.json()["expiring_total"] == 2

    # the page lists the soonest few, the CSV every one
    monkeypatch.setattr("apps.api.monitoring.EXPIRING_SHOWN", 1)
    r = api.get("/api/monitoring/?days=7").json()
    assert [(e["kind"], e["days_left"]) for e in r["expiring"]] == [("ssl", 12)]
    assert r["expiring_total"] == 2 and r["summary"]["expiring_30"] == 2
    csv = b"".join(api.get("/api/monitoring/expiring/export/").streaming_content).decode("utf-8-sig").splitlines()
    expires = timezone.localdate() + timedelta(days=20)
    assert csv[1:] == ["certificate,watch.test,,12,yes", f"domain,watch.test,{expires},20,yes"]


def test_monitoring_site_list_filters_sorts_and_pages_in_the_database(api, make_site, fakes):
    from django.utils import timezone

    from apps.infra.models import Server
    from apps.monitoring.models import DailySiteStat

    server = Server.objects.create(provider=fakes["hosting"], name="mon-2", ipv4="203.0.113.10", status="active")
    today = timezone.localdate()
    plan = {"down.test": ({"ok": False, "problems": ["HTTP 502"]}, 10, 5, 900),
            "fast.test": ({"ok": True}, 10, 10, 100), "slow.test": ({"ok": True}, 10, 9, 700),
            "new.test": ({}, 0, 0, 0)}  # fmt: skip
    for name, (health, n, ok, ms) in plan.items():
        site = make_site(name, status=Domain.Status.LIVE)
        Site.objects.filter(pk=site.pk).update(server=server, status="live", last_health=health)
        if n:
            DailySiteStat.objects.create(site=site, day=today, checks=n, ok=ok, response_ms_sum=ms * n,
                                         response_ms_count=n)  # fmt: skip

    def names(**params):
        query = "&".join(f"{k}={v}" for k, v in params.items())
        return [r["domain"] for r in api.get(f"/api/monitoring/sites/?{query}").json()["results"]]

    assert names() == ["down.test", "slow.test", "fast.test", "new.test"], "problems first, then lowest uptime"
    assert names(sort="slow") == ["down.test", "slow.test", "fast.test", "new.test"]
    assert names(sort="uptime") == ["down.test", "slow.test", "fast.test", "new.test"]
    assert names(sort="name") == ["down.test", "fast.test", "new.test", "slow.test"]
    assert names(state="down") == ["down.test"] and names(state="unchecked") == ["new.test"]
    assert names(state="up", sort="name") == ["fast.test", "slow.test"] and names(q="fast") == ["fast.test"]
    page = api.get("/api/monitoring/sites/?state=up").json()
    assert page["count"] == 2 and page["results"][0]["daily"][-1] == 90.0 and page["results"][0]["uptime_pct"] == 90.0
    head = api.get("/api/monitoring/?days=7").json()["summary"]
    assert (head["sites"], head["up"], head["down"], head["unchecked"]) == (4, 2, 1, 1)
    csv = b"".join(api.get("/api/monitoring/sites/export/?state=up&sort=name").streaming_content).decode()
    lines = csv.splitlines()
    assert lines[0].lstrip("\ufeff").startswith("Site,Site status,Server,Up") and len(lines) == 3
    assert lines[1].startswith("fast.test")


def test_costs_recurring_spend_renewals_and_budgets(api, make_site, fakes):
    from datetime import timedelta
    from decimal import Decimal

    from django.utils import timezone

    from apps.core.models import ApiQuota
    from apps.costs.charges import charge
    from apps.infra.models import Server

    busy = Server.objects.create(provider=fakes["hosting"], name="c-1", ipv4="203.0.113.1", monthly_cost=Decimal("6"))
    Server.objects.create(provider=fakes["hosting"], name="c-2", ipv4="203.0.113.2", monthly_cost=Decimal("4"))
    site = make_site("paid.test", status=Domain.Status.LIVE)
    Site.objects.filter(pk=site.pk).update(server=busy, status="live")
    Domain.objects.filter(pk=site.domain_id).update(expires_at=timezone.localdate() + timedelta(days=40))
    charge("domains", "purchase", Decimal("10"), ref="test:purchase", domain=site.domain)
    ApiQuota.objects.create(bucket="domains", monthly_limit=Decimal("50"))

    r = api.get("/api/costs/").json()
    s = r["summary"]
    # servers 10/month; the domain has no price recorded (make_site sets a purchase price of 10 a year)
    assert (s["servers_monthly"], s["idle_monthly"], s["spent_month"]) == ("10.00", "4.00", "10.00")
    assert s["run_rate_monthly"] == "10.83" and s["per_live_site"] == "10.83" and s["annual"] == "130.00"
    assert r["history"][-1]["values"] == {"domains": 10.0} and len(r["history"]) == 12
    assert {b["bucket"]: (b["limit"], b["spent"]) for b in r["budgets"]}["domains"] == ("50.00", "10.00")
    assert r["providers"][0]["idle_servers"] == 1
    assert api.put("/api/costs/budgets/servers/", {"limit": "25"}, format="json").json()["limit"] == "25.00"
    assert api.put("/api/costs/budgets/servers/", {"limit": "-1"}, format="json").status_code == 400
    api.put("/api/costs/budgets/domains/", {"limit": None}, format="json")
    assert set(ApiQuota.objects.values_list("bucket", flat=True)) == {"servers"}


def test_dashboard_answers_are_reused_briefly_per_scope(api, make_site, settings):
    from django.core.cache import cache

    from apps.projects.models import Project

    settings.DASHBOARD_CACHE_SECONDS = 20
    cache.clear()
    operator = get_user_model().objects.create_user("lena", password="pw-12345", is_staff=True)
    mine = APIClient()
    mine.force_authenticate(operator)
    make_site("one.test")
    assert api.get("/api/dashboard/?days=7").json()["kpis"]["sites_total"] == 1
    site = make_site("two.test")
    assert api.get("/api/dashboard/?days=7").json()["kpis"]["sites_total"] == 1, "the cached answer"
    assert api.get("/api/dashboard/?days=30").json()["kpis"]["sites_total"] == 2, "another period: its own entry"
    site.domain.project = Project.objects.create(name="Lena's", owner=operator)
    site.domain.save()
    assert mine.get("/api/dashboard/?days=7").json()["kpis"]["sites_total"] == 1, "an operator: their own entry"
    cache.clear()  # the entry expired
    assert api.get("/api/dashboard/?days=7").json()["kpis"]["sites_total"] == 2


def test_healthz_answers_the_proxy_and_the_deploy_never_the_outside(client, settings):
    settings.ADMIN_IP_ALLOWLIST = ["10.9.9.0/24"]  # the allowlist does not stand in its way
    r = client.get("/healthz")
    assert r.status_code == 200 and r.content == b"ok"
    assert client.get("/healthz", HTTP_X_FORWARDED_FOR="203.0.113.5").status_code == 404, "came through the proxy"


def test_the_scanned_sites_are_listed_a_page_at_a_time(api, make_site, monkeypatch):
    from django.utils import timezone

    from apps.interlinking.models import LinkPage

    for name in ("a.test", "b.test", "c.test"):
        site = make_site(name)
        for path, inbound in (("/", 0), ("/lone/", 0), ("/read/", 2)):
            LinkPage.objects.create(site=site, path=path, file="x.html", content_hash="x", inbound=inbound,
                                    scanned_at=timezone.now())  # fmt: skip
    make_site("never.test")  # not scanned: not listed
    monkeypatch.setattr("apps.api.interlinking.OVERVIEW_PAGE", 2)
    first = api.get("/api/interlinking/overview/").json()
    assert first["count"] == 3 and [s["domain"] for s in first["sites"]] == ["a.test", "b.test"]
    assert (first["sites"][0]["pages"], first["sites"][0]["orphans"]) == (3, 1), "the home page is no orphan"
    last = api.get("/api/interlinking/overview/?page=9").json()
    assert last["page"] == 2 and [s["domain"] for s in last["sites"]] == ["c.test"]
    assert [s["domain"] for s in api.get("/api/interlinking/overview/?q=B.T").json()["sites"]] == ["b.test"]
