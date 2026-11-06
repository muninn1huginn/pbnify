"""The domain field of a new site: the domains in the chosen registrar account a site can go on
(apps.domains.account), read from its API and cached."""

from unittest.mock import patch

import pytest
from django.contrib.auth import get_user_model
from rest_framework.test import APIClient

from apps.domains.adapters import DomainInfo, FakeRegistrar, HostingerRegistrar
from apps.domains.models import Domain, Registrar
from apps.projects.access import default_project
from apps.sites.models import Site

pytestmark = pytest.mark.django_db
User = get_user_model()


def client(user) -> APIClient:
    c = APIClient()
    c.force_authenticate(user)
    return c


@pytest.fixture
def account(fakes):
    """In the fake account: new.test (not on the platform), free.test (Bob's, no site), used.test (Bob's, a site),
    alices.test (Alice's, no site)."""
    alice = User.objects.create_user("alice", password="pw-12345", is_staff=True)
    bob = User.objects.create_user("bob", password="pw-12345", is_staff=True)
    registrar = fakes["registrar"]
    for name in ("new.test", "free.test", "used.test", "alices.test"):
        FakeRegistrar._owned[name] = DomainInfo(True)
    for name, owner in (("free.test", bob), ("used.test", bob), ("alices.test", alice)):
        Domain.objects.create(name=name, registrar=registrar, project=default_project(owner))
    Site.objects.create(domain=Domain.objects.get(name="used.test"))
    return {"registrar": registrar, "alice": alice, "bob": bob}


def names(user, registrar, **params) -> list[str]:
    resp = client(user).get("/api/domains/in_registrar/", {"registrar": registrar.pk, **params})
    assert resp.status_code == 200, resp.data
    return [d["name"] for d in resp.data["domains"]]


def test_a_person_sees_the_free_domains_of_the_account_they_may_use(account):
    registrar, bob = account["registrar"], account["bob"]
    assert names(bob, registrar) == ["free.test", "new.test"], "no site on it; another project's stays hidden"
    assert names(account["alice"], registrar) == ["alices.test", "new.test"]
    admin = User.objects.create_user("root", password="pw-12345", is_staff=True, is_superuser=True)
    assert names(admin, registrar) == ["alices.test", "free.test", "new.test"]
    assert names(bob, registrar, q="FRE") == ["free.test"]
    rows = client(bob).get("/api/domains/in_registrar/", {"registrar": registrar.pk}).data["domains"]
    assert {r["name"]: r["on_platform"] for r in rows} == {"free.test": True, "new.test": False}


def test_the_account_is_asked_once_in_a_while(account):
    registrar, bob = account["registrar"], account["bob"]
    with patch.object(FakeRegistrar, "account_domains", autospec=True, return_value=["new.test"]) as asked:
        names(bob, registrar)
        names(bob, registrar, q="new")
        assert asked.call_count == 1, "typing in the field reads the cache"
        names(bob, registrar, fresh="1")
        assert asked.call_count == 2


def test_a_registrar_that_cannot_list_says_so(account):
    with patch.object(FakeRegistrar, "account_domains", side_effect=NotImplementedError):
        data = client(account["bob"]).get("/api/domains/in_registrar/", {"registrar": account["registrar"].pk}).data
    assert data["supported"] is False and data["domains"] == [] and "cannot list" in data["error"]
    other = Registrar.objects.create(name="off", api_type="fake", is_active=False)
    assert client(account["bob"]).get("/api/domains/in_registrar/", {"registrar": other.pk}).status_code == 404


def test_hostinger_lists_its_portfolio_without_billing(db):
    registrar = Registrar.objects.create(name="hg", api_type="hostinger", credentials={"api_token": "t"})
    rows = [{"domain": "Live.com", "type": "domain", "status": "active"},
            {"domain": "gone.com", "type": "domain", "status": "deleted"},
            {"domain": "free.hostingersite.com", "type": "free_subdomain", "status": "active"},
            {"domain": None, "type": "domain", "status": "pending_setup"}]  # fmt: skip
    with patch.object(HostingerRegistrar, "_all", autospec=True, return_value=rows) as calls:
        assert registrar.adapter().account_domains() == ["live.com"]
    assert [c.args[1] for c in calls.call_args_list] == ["/portfolio"]
