"""Roles, invites, projects and the Claude API key: who sees and may change what."""

from types import SimpleNamespace

import pytest
from django.contrib.auth import get_user_model
from rest_framework.test import APIClient

from apps.ai.models import ClaudeAccount
from apps.core.models import AuditLog
from apps.domains.models import Domain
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
    r = anon.post(f"/api/auth/invite/{token}/", {"username": "nina", "password": "Str0ng-pass-99"}, format="json")
    assert r.status_code == 201 and r.json()["role"] == "operator"
    nina = User.objects.get(username="nina")
    assert nina.is_staff and not nina.is_superuser and project.memberships.filter(user=nina).exists()
    assert anon.get("/api/auth/me/").json()["username"] == "nina", "signed in right away"
    assert APIClient().get(f"/api/auth/invite/{token}/").status_code == 404, "the link works once"

    revoked = client_for(admin).post("/api/invites/", {"role": "admin"}, format="json").json()
    client_for(admin).delete(f"/api/invites/{revoked['id']}/")
    assert APIClient().get(f"/api/auth/invite/{revoked['url'].rsplit('/', 1)[-1]}/").status_code == 404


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
    assert dash["security"] is None and dash["servers"] == [] and dash["spend"] == []


def test_site_cannot_be_repointed_at_another_domain(alice, bob, fakes):
    op = client_for(alice)
    site = _site(op, "alice.test", registrar=fakes["registrar"].pk)
    theirs = _site(client_for(bob), "bob.test", registrar=fakes["registrar"].pk)
    op.patch(f"/api/sites/{site['id']}/", {"domain": theirs["domain"]}, format="json")
    assert Site.objects.get(pk=site["id"]).domain.name == "alice.test"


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
