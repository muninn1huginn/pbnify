"""Roles, invites, projects and the Claude API key: who sees and may change what."""

from types import SimpleNamespace

import pytest
from django.contrib.auth import get_user_model
from django.core.exceptions import ValidationError
from django.utils import timezone
from rest_framework.test import APIClient

from apps.ai.models import ClaudeAccount
from apps.core.jobs import create_job
from apps.core.models import AuditLog
from apps.domains.models import Domain, domain_dir
from apps.projects.models import Project
from apps.sites.models import Site

pytestmark = pytest.mark.django_db
User = get_user_model()


def client_for(user):
    c = APIClient()
    c.force_authenticate(user)
    return c


@pytest.fixture
def admin(db):
    return User.objects.create_user("boss", password="pw-12345", is_staff=True, is_superuser=True)


@pytest.fixture
def alice(db):
    return User.objects.create_user("alice", password="pw-12345", is_staff=True)


@pytest.fixture
def bob(db):
    return User.objects.create_user("bob", password="pw-12345", is_staff=True)


def _site(api, name, **extra):
    r = api.post("/api/sites/", {"new_domain": name, "registrar": extra.pop("registrar"), "kind": "generated",
                                 **extra}, format="json")  # fmt: skip
    assert r.status_code == 201, r.json()
    return r.json()


def test_operator_sees_only_own_and_shared_projects(admin, alice, bob, fakes):
    a, b = client_for(alice), client_for(bob)
    reg = fakes["registrar"].pk
    mine = _site(a, "alice.test", registrar=reg)
    theirs = _site(b, "bob.test", registrar=reg)
    assert Site.objects.get(pk=mine["id"]).domain.project.owner == alice, "a default project is made for her"

    assert [s["domain_name"] for s in a.get("/api/sites/").json()["results"]] == ["alice.test"]
    assert a.get(f"/api/sites/{theirs['id']}/").status_code == 404
    assert [d["name"] for d in a.get("/api/domains/").json()["results"]] == ["alice.test"]
    assert a.post("/api/sites/redeploy/", {"ids": [theirs["id"]]}, format="json").json() == []
    assert a.get("/api/dashboard/").json()["kpis"]["sites_total"] == 1
    assert client_for(admin).get("/api/sites/").json()["count"] == 2

    # bob shares his project with alice: now she sees his site too, and can work on it
    project = Site.objects.get(pk=theirs["id"]).domain.project
    assert a.post(f"/api/projects/{project.pk}/share/", {"user": alice.pk}, format="json").status_code == 404
    assert b.post(f"/api/projects/{project.pk}/share/", {"user": alice.pk}, format="json").status_code == 200
    assert {s["domain_name"] for s in a.get("/api/sites/").json()["results"]} == {"alice.test", "bob.test"}
    shared = a.get(f"/api/projects/{project.pk}/").json()
    assert shared["can_manage"] is False and shared["members"] == [{"id": alice.pk, "username": "alice"}]
    assert a.patch(f"/api/projects/{project.pk}/", {"name": "x"}, format="json").status_code == 403

    b.post(f"/api/projects/{project.pk}/share/", {"user": alice.pk, "remove": True}, format="json")
    assert [s["domain_name"] for s in a.get("/api/sites/").json()["results"]] == ["alice.test"]


def test_operator_cannot_take_or_target_a_domain_in_someone_elses_project(alice, bob, fakes):
    reg = fakes["registrar"].pk
    _site(client_for(bob), "bob.test", registrar=reg)
    r = client_for(alice).post("/api/sites/", {"new_domain": "bob.test", "registrar": reg}, format="json")
    assert r.status_code == 400 and "no access" in str(r.json())
    hidden = Domain.objects.create(name="free.test", registrar=fakes["registrar"], project=Project.objects.create(
        name="p", owner=bob))  # fmt: skip
    r = client_for(alice).post("/api/sites/", {"domain": hidden.pk}, format="json")
    assert r.status_code == 400
    other = Project.objects.filter(owner=bob).first()
    r = client_for(alice).post("/api/sites/", {"new_domain": "a2.test", "registrar": reg, "project": other.pk},
                               format="json")  # fmt: skip
    assert r.status_code == 400 and "project" in r.json()


def test_infrastructure_and_people_are_for_admins(alice, admin):
    op = client_for(alice)
    assert op.get("/api/servers/").status_code == 200  # placement pickers need the list
    assert op.post("/api/servers/test_connection/", {}, format="json").status_code == 403
    assert op.get("/api/users/").status_code == 403
    assert op.post("/api/invites/", {"role": "admin"}, format="json").status_code == 403
    assert op.get("/api/settings/claude/").status_code == 403
    assert op.get("/api/users/directory/").status_code == 200
    me = op.get("/api/auth/me/").json()
    assert me["role"] == "operator" and client_for(admin).get("/api/auth/me/").json()["role"] == "admin"


def test_invite_link_creates_the_account_once(admin, settings):
    settings.REQUIRE_2FA = False
    project = Project.objects.create(name="Beauty PL", owner=admin)
    r = client_for(admin).post("/api/invites/", {"role": "operator", "email": "new@example.com",
                                                 "projects": [project.pk]}, format="json")  # fmt: skip
    assert r.status_code == 201
    token = r.json()["url"].rsplit("/", 1)[-1]
    assert token not in str(AuditLog.objects.values_list("details", flat=True))

    anon = APIClient()
    assert anon.get(f"/api/auth/invite/{token}/").json()["role"] == "operator"
    assert anon.post(f"/api/auth/invite/{token}/", {"username": "boss", "password": "Str0ng-pass-99"},
                     format="json").status_code == 400  # taken  # fmt: skip
    assert anon.post(f"/api/auth/invite/{token}/", {"username": "nina", "password": "123"},
                     format="json").status_code == 400  # weak  # fmt: skip
    assert anon.post(f"/api/auth/invite/{token}/", {"username": "<b>x</b>", "password": "Str0ng-pass-99"},
                     format="json").status_code == 400  # not a user name  # fmt: skip
    r = anon.post(f"/api/auth/invite/{token}/", {"username": "nina", "password": "Str0ng-pass-99"}, format="json")
    assert r.status_code == 201 and r.json()["role"] == "operator"
    nina = User.objects.get(username="nina")
    assert nina.is_staff and not nina.is_superuser and project.memberships.filter(user=nina).exists()
    assert anon.get("/api/auth/me/").json()["username"] == "nina", "signed in right away"
    assert APIClient().get(f"/api/auth/invite/{token}/").status_code == 404, "the link works once"

    revoked = client_for(admin).post("/api/invites/", {"role": "admin"}, format="json").json()
    client_for(admin).delete(f"/api/invites/{revoked['id']}/")
    assert APIClient().get(f"/api/auth/invite/{revoked['url'].rsplit('/', 1)[-1]}/").status_code == 404


def test_a_password_is_changed_with_the_current_one_and_other_sessions_end(alice, settings):
    settings.REQUIRE_2FA = False
    mine, other = APIClient(), APIClient()
    for c in (mine, other):
        assert (
            c.post("/api/auth/login/", {"username": "alice", "password": "pw-12345"}, format="json").status_code == 200
        )
    change = lambda **body: mine.post("/api/auth/password/", body, format="json")  # noqa: E731
    assert change(current="wrong", new="Str0ng-pass-99").json() == {"current": ["Wrong password"]}
    assert "new" in change(current="pw-12345", new="123").json()  # weak
    assert change(current="pw-12345", new="Str0ng-pass-99").json() == {"ok": True}
    alice.refresh_from_db()
    assert alice.check_password("Str0ng-pass-99")
    assert mine.get("/api/auth/me/").json()["username"] == "alice", "this session stays"
    assert other.get("/api/auth/me/").status_code == 401, "the others end"
    assert AuditLog.objects.filter(details__action="password_changed").exists()


def test_a_reset_link_sets_a_new_password_once_and_can_reset_the_second_factor(admin, alice, settings):
    from apps.core.models import OperatorOTP

    settings.REQUIRE_2FA = True
    for user in (admin, alice):
        OperatorOTP.objects.create(user=user, secret="JBSWY3DPEHPK3PXP", confirmed_at=timezone.now())
    link = lambda **body: client_for(admin).post(f"/api/users/{alice.pk}/reset-link/", body, format="json")  # noqa: E731
    first = link().json()["url"].rsplit("/", 1)[-1]
    r = link(reset_2fa=True)
    assert r.status_code == 201 and r.json()["hours"] == 24
    token = r.json()["url"].rsplit("/", 1)[-1]
    assert token not in str(AuditLog.objects.values_list("details", flat=True))

    anon = APIClient()
    assert anon.get(f"/api/auth/reset/{first}/").status_code == 404, "a newer link replaces it"
    assert anon.get(f"/api/auth/reset/{token}/").json() == {"username": "alice", "reset_2fa": True}
    assert anon.post(f"/api/auth/reset/{token}/", {"password": "123"}, format="json").status_code == 400
    assert anon.post(f"/api/auth/reset/{token}/", {"password": "Str0ng-pass-99"}, format="json").json()["ok"]
    assert anon.get("/api/auth/me/").status_code == 401, "not a sign-in"
    alice.refresh_from_db()
    assert alice.check_password("Str0ng-pass-99") and not OperatorOTP.objects.filter(user=alice).exists()
    assert anon.get(f"/api/auth/reset/{token}/").status_code == 404, "the link works once"
    me = anon.post("/api/auth/login/", {"username": "alice", "password": "Str0ng-pass-99"}, format="json").json()
    assert me["needs_2fa_setup"], "a new authenticator before anything else"

    assert client_for(alice).post(f"/api/users/{admin.pk}/reset-link/", {}, format="json").status_code == 403
    alice.is_active = False
    alice.save()
    assert link().status_code == 400


def test_a_reset_link_keeps_the_second_factor_unless_asked(admin, alice):
    from apps.core.models import OperatorOTP

    OperatorOTP.objects.create(user=alice, secret="JBSWY3DPEHPK3PXP", confirmed_at=timezone.now())
    token = (
        client_for(admin).post(f"/api/users/{alice.pk}/reset-link/", {}, format="json").json()["url"].rsplit("/", 1)[-1]
    )
    APIClient().post(f"/api/auth/reset/{token}/", {"password": "Str0ng-pass-99"}, format="json")
    r = APIClient().post("/api/auth/login/", {"username": "alice", "password": "Str0ng-pass-99"}, format="json")
    assert r.json().get("otp_required"), "a leaked link alone does not get past the second factor"


def test_deleting_someone_hands_their_projects_on_and_keeps_what_they_did(admin, alice, bob):
    from apps.core.models import Job

    mine = Project.objects.create(name="Alice's", owner=alice)
    shared = Project.objects.create(name="Bob's", owner=bob)
    shared.memberships.create(user=alice)
    mine.memberships.create(user=bob)  # bob gets alice's project: an owner, no longer a member
    site = Site.objects.create(domain=Domain.objects.create(name="kept.test"))
    job = create_job("redeploy_site", site, user=alice)
    AuditLog.record(AuditLog.Kind.CONFIG, None, actor=alice, action="something")
    api = client_for(admin)

    assert api.delete(f"/api/users/{admin.pk}/").status_code == 400, "never oneself"
    assert api.delete(f"/api/users/{alice.pk}/", {"transfer_to": alice.pk}, format="json").status_code == 400
    assert client_for(bob).delete(f"/api/users/{alice.pk}/").status_code == 403
    r = api.delete(f"/api/users/{alice.pk}/", {"transfer_to": bob.pk}, format="json")
    assert r.json() == {"deleted": "alice", "projects_to": "bob", "projects": ["Alice's"]}
    assert not User.objects.filter(username="alice").exists()
    mine.refresh_from_db()
    assert mine.owner == bob and not mine.memberships.exists() and not shared.memberships.exists()
    assert Job.objects.get(pk=job.pk).started_by is None
    assert AuditLog.objects.filter(actor_label="alice", details__action="something").exists(), "history stays"
    assert api.delete(f"/api/users/{bob.pk}/").json()["projects_to"] == "boss", "to the admin by default"


def test_admin_cannot_lock_themself_out(admin, alice):
    api = client_for(admin)
    assert api.patch(f"/api/users/{admin.pk}/", {"role": "operator"}, format="json").status_code == 400
    assert api.patch(f"/api/users/{alice.pk}/", {"role": "admin"}, format="json").json()["role"] == "admin"


def test_claude_key_is_write_only_and_checked(admin, monkeypatch):
    api = client_for(admin)
    assert api.put("/api/settings/claude/", {"api_key": "not-a-key"}, format="json").status_code == 400
    key = {"api_key": "sk-ant-api03-SECRETSECRETSECRET-abcd", "model": "claude-opus-5-5"}
    r = api.put("/api/settings/claude/", key, format="json").json()
    assert r["has_key"] and "SECRET" not in str(r) and r["key_hint"].endswith("abcd")
    assert "SECRET" not in str(AuditLog.objects.values_list("details", flat=True))

    class FakeModels:
        def retrieve(self, model_id):
            return SimpleNamespace(id=model_id, display_name="Claude Opus 5.5")

    monkeypatch.setattr(ClaudeAccount, "client", lambda self: SimpleNamespace(models=FakeModels()))
    check = api.post("/api/settings/claude/check/").json()["last_check"]
    assert check["ok"] and check["display_name"] == "Claude Opus 5.5"
    assert api.put("/api/settings/claude/", {"remove_key": True}, format="json").json()["has_key"] is False


def test_operator_gets_no_infrastructure_details_or_money(alice, admin, fakes):
    op = client_for(alice)
    site = _site(op, "alice.test", registrar=fakes["registrar"].pk)
    from apps.infra.models import Server

    server = Server.objects.create(name="n1", provider=fakes["hosting"], ipv4="203.0.113.5", ssh_host="10.0.0.5",
                                   status="active", monthly_cost=7)  # fmt: skip
    Site.objects.filter(pk=site["id"]).update(server=server)

    row = op.get("/api/servers/").json()["results"][0]
    assert row["name"] == "n1" and not {"ipv4", "ssh_host", "ssh_user", "security", "monthly_cost"} & set(row)
    assert op.get("/api/servers/deploy_key/").status_code == 403
    overview = op.get(f"/api/sites/{site['id']}/").json()["overview"]["server"]
    assert "ssh_address" not in overview and "monthly_cost" not in overview
    assert "ssh_address" in client_for(admin).get(f"/api/sites/{site['id']}/").json()["overview"]["server"]

    providers = op.get("/api/providers/").json()["providers"]
    assert providers and all(set(p) == {"kind", "id", "name", "api_type", "is_active"} for p in providers)
    assert all("balance" not in r for r in op.get("/api/meta/").json()["registrars"])
    dash = op.get("/api/dashboard/").json()
    assert dash["servers"] == [] and dash["server_totals"]["servers"] == 0 and dash["spend"] == []


def test_site_cannot_be_repointed_at_another_domain(alice, bob, fakes):
    op = client_for(alice)
    site = _site(op, "alice.test", registrar=fakes["registrar"].pk)
    theirs = _site(client_for(bob), "bob.test", registrar=fakes["registrar"].pk)
    op.patch(f"/api/sites/{site['id']}/", {"domain": theirs["domain"]}, format="json")
    assert Site.objects.get(pk=site["id"]).domain.name == "alice.test"
    op.patch(f"/api/sites/{site['id']}/", {"remote_path": "/etc", "previous_release": "x", "last_health": {"ok": 1}},
             format="json")  # fmt: skip
    after = Site.objects.get(pk=site["id"])
    assert (after.remote_path, after.previous_release, after.last_health) == ("", "", {}), "platform records stay"


def test_django_admin_is_for_admins_only(alice, admin):
    c = APIClient()
    c.force_login(alice)
    assert c.get("/admin/").status_code == 302  # to the sign-in page, not into the admin
    c.force_login(admin)
    assert c.get("/admin/").status_code == 200


def test_operators_spend_no_money(alice, admin, fakes):
    from apps.core.jobs import create_job, run_job
    from apps.core.models import Job
    from apps.infra.models import Server

    op = client_for(alice)
    site = _site(op, "alice.test", registrar=fakes["registrar"].pk)
    domain = Site.objects.get(pk=site["id"]).domain
    assert op.post("/api/domains/approve_purchase/", {"ids": [domain.pk]}, format="json").status_code == 403
    assert op.patch(f"/api/domains/{domain.pk}/", {"purchase_price": "99"}, format="json").status_code == 400
    domain.refresh_from_db()
    assert domain.purchase_approved_at is None

    # No server has room: an operator's launch stops instead of ordering a VPS
    Domain.objects.filter(pk=domain.pk).update(source="owned")
    from apps.sites.models import BrandProfile

    BrandProfile.objects.create(site_id=site["id"], brand_name="A", cosmetic_niche="skincare", market="UA",
                                locale="uk", approval_status="approved")  # fmt: skip
    job = create_job("launch_site", Site.objects.get(pk=site["id"]), user=alice)
    assert run_job(job.pk).status == Job.Status.FAILED
    job.refresh_from_db()
    assert "Ask an admin" in job.error and not Server.objects.exists()


def test_project_filter_scopes_dashboard_and_jobs(alice, bob, fakes):
    a = client_for(alice)
    reg = fakes["registrar"].pk
    _site(a, "one.test", registrar=reg)  # makes her default project
    other = a.post("/api/projects/", {"name": "Other"}, format="json").json()
    _site(a, "two.test", registrar=reg, project=other["id"])
    _site(client_for(bob), "bob.test", registrar=reg)
    for site in Site.objects.all():
        create_job("redeploy_site", site)

    assert a.get("/api/dashboard/").json()["kpis"]["sites_total"] == 2
    assert a.get(f"/api/dashboard/?project={other['id']}").json()["kpis"]["sites_total"] == 1
    jobs = a.get(f"/api/jobs/?project={other['id']}").json()["results"]
    assert jobs and {j["object_repr"] for j in jobs} == {"two.test"}
    bobs = Project.objects.get(owner=bob).pk
    assert a.get(f"/api/dashboard/?project={bobs}").json()["kpis"]["sites_total"] == 0, "not someone else's project"
    assert a.get(f"/api/jobs/?project={bobs}").json()["count"] == 0


# --- what an operator sends cannot reach outside the data it is about ---
BAD_NAMES = ["..", "../x.test", "/data", "a.test/../../b", "a.test\n}", "a b.test", "a.test;x", "UPPER..test"]


@pytest.mark.parametrize("name", BAD_NAMES)
def test_domain_names_must_be_domain_names(alice, fakes, name):
    a = client_for(alice)
    assert a.post("/api/domains/", {"name": name}, format="json").status_code == 400
    r = a.post("/api/domains/bulk_create/", {"names": ["ok.test", name]}, format="json")
    assert r.status_code == 400, "one bad name refuses the whole batch"
    assert not Domain.objects.exists()


def test_bulk_create_normalises_names(alice, fakes):
    r = client_for(alice).post("/api/domains/bulk_create/", {"names": [" Mixed.Test. ", "mixed.test"]}, format="json")
    assert r.json()["created"] == 1 and Domain.objects.get().name == "mixed.test"


@pytest.mark.parametrize("name", BAD_NAMES)
def test_paths_refuse_a_name_that_is_not_a_domain(tmp_path, name):
    with pytest.raises(ValidationError):
        domain_dir(tmp_path, name)
    assert domain_dir(tmp_path, "fine.test") == tmp_path / "fine.test"


def test_only_admins_mark_domains_as_already_owned(alice, admin, fakes):
    a = client_for(alice)
    assert a.post("/api/domains/", {"name": "mine.test", "source": "owned"}, format="json").status_code == 400
    r = a.post("/api/domains/bulk_create/", {"names": ["mine.test"], "source": "owned"}, format="json")
    assert r.status_code == 400 and not Domain.objects.exists()
    d = a.post("/api/domains/", {"name": "mine.test"}, format="json").json()
    assert a.patch(f"/api/domains/{d['id']}/", {"source": "owned"}, format="json").status_code == 400
    assert client_for(admin).patch(f"/api/domains/{d['id']}/", {"source": "owned"}, format="json").status_code == 200


def test_a_shared_project_keeps_its_domains(alice, bob, fakes):
    a, b = client_for(alice), client_for(bob)
    site = _site(b, "bobs.test", registrar=fakes["registrar"].pk)
    project = Project.objects.get(owner=bob)
    b.post(f"/api/projects/{project.pk}/share/", {"user": alice.pk}, format="json")
    hers = a.post("/api/projects/", {"name": "Hers"}, format="json").json()["id"]
    domain = Domain.objects.get(name="bobs.test")

    assert a.patch(f"/api/domains/{domain.pk}/", {"project": hers}, format="json").status_code == 400
    assert a.patch(f"/api/domains/{domain.pk}/", {"notes": "ok"}, format="json").status_code == 200, "may still work"
    client_for(bob).delete(f"/api/sites/{site['id']}/?confirm=bobs.test")
    r = a.post("/api/sites/", {"domain": domain.pk, "kind": "generated", "project": hers}, format="json")
    assert r.status_code == 400 and "project" in r.json()
    domain.refresh_from_db()
    assert domain.project_id == project.pk
    theirs = b.post("/api/projects/", {"name": "Second"}, format="json").json()["id"]
    assert b.patch(f"/api/domains/{domain.pk}/", {"project": theirs}, format="json").status_code == 200, "owner may"


def test_archive_hosts_are_host_names(alice, fakes):
    a = client_for(alice)
    r = a.post("/api/sites/", {"new_domain": "old.test", "registrar": fakes["registrar"].pk, "kind": "wayback"},
               format="json")  # fmt: skip
    url = f"/api/sites/{r.json()['id']}/wayback/"
    for host in ("../../x", "a/b.test", "a b.test"):
        assert a.patch(url, {"source_host": host}, format="json").status_code == 400, host
    assert a.patch(url, {"subdomains": ["x/../../y.old.test"]}, format="json").status_code == 400
    ok = a.patch(url, {"source_host": "WWW.Older.test.", "subdomains": ["blog.older.test"]}, format="json")
    assert ok.status_code == 200 and ok.json()["source_host"] == "www.older.test"
