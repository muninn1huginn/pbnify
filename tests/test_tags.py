"""Tags on domains and their sites: one name space, each person sees what is theirs; a filter and bulk tagging."""

import pytest
from django.contrib.auth import get_user_model
from django.db import connection
from django.test.utils import CaptureQueriesContext
from rest_framework.test import APIClient

from apps.core.models import AuditLog
from apps.domains.models import Domain, Tag
from apps.projects.models import Project

pytestmark = pytest.mark.django_db
User = get_user_model()


def client_for(user):
    c = APIClient()
    c.force_authenticate(user)
    return c


@pytest.fixture
def people(settings):
    settings.REQUIRE_2FA = False
    admin = User.objects.create_user("boss", password="x", is_staff=True, is_superuser=True)
    alice = User.objects.create_user("alice", password="x", is_staff=True)
    bob = User.objects.create_user("bob", password="x", is_staff=True)
    return admin, alice, bob


def domains_of(user, *names):
    project = Project.objects.create(name=f"{user.username}'s", owner=user)
    return [Domain.objects.create(name=n, project=project) for n in names]


def names(api, query=""):
    return [d["name"] for d in api.get(f"/api/domains/?{query}").json()["results"]]


def test_bulk_tagging_filters_and_select_all(people):
    _, alice, _ = people
    a, b, c = domains_of(alice, "a.test", "b.test", "c.test")
    api = client_for(alice)
    r = api.post("/api/domains/tag/", {"ids": [a.pk, b.pk], "add": ["  Beauty   PL ", "client x"]}, format="json")
    assert r.status_code == 200 and r.json()["domains"] == 2
    beauty = Tag.objects.get(name="Beauty PL")  # spaces collapsed
    assert beauty.created_by == alice
    api.post("/api/domains/tag/", {"ids": [c.pk], "add": ["beauty pl"]}, format="json")  # any case: the same tag
    assert Tag.objects.filter(name__iexact="beauty pl").count() == 1

    assert names(api, f"tags={beauty.pk}") == ["a.test", "b.test", "c.test"]
    client_x = Tag.objects.get(name="client x")
    assert names(api, f"tags={client_x.pk}") == ["a.test", "b.test"]
    rows = api.get("/api/domains/").json()["results"]
    assert {t["name"] for t in rows[0]["tags"]} == {"Beauty PL", "client x"}

    api.post("/api/domains/tag/", {"ids": [a.pk], "remove": [client_x.pk]}, format="json")
    assert names(api, f"tags={client_x.pk}") == ["b.test"]
    assert names(api, "tags=none") == []
    api.post("/api/domains/tag/", {"ids": [c.pk], "remove": [beauty.pk]}, format="json")
    assert names(api, "tags=none") == ["c.test"]
    assert {t["name"]: t["count"] for t in api.get("/api/tags/").json()} == {"Beauty PL": 2, "client x": 1}

    # "select all": every matching row across pages, for the bulk actions
    assert [d["name"] for d in api.get(f"/api/domains/matching/?tags={beauty.pk}").json()] == ["a.test", "b.test"]
    assert api.get("/api/domains/matching/?q=c.").json() == [{"id": c.pk, "name": "c.test", "status": "candidate",
                                                              "site": None}]  # fmt: skip
    # the CSV carries them
    csv = b"".join(api.get("/api/domains/export/").streaming_content).decode()
    assert "Tags" in csv.splitlines()[0] and "Beauty PL" in csv

    assert api.post("/api/domains/tag/", {"ids": [a.pk], "add": [" "]}, format="json").status_code == 400
    assert api.post("/api/domains/tag/", {"ids": [a.pk], "add": ["x" * 41]}, format="json").status_code == 400
    assert api.post("/api/domains/tag/", {"ids": [a.pk]}, format="json").status_code == 400


def test_an_operator_sees_and_tags_only_what_is_theirs(people):
    _, alice, bob = people
    (mine,) = domains_of(alice, "mine.test")
    (his,) = domains_of(bob, "his.test")
    client_for(bob).post("/api/domains/tag/", {"ids": [his.pk], "add": ["Secret client"]}, format="json")
    secret = Tag.objects.get(name="Secret client")
    alice_api = client_for(alice)
    assert alice_api.get("/api/tags/").json() == [], "another's client name is not shown"
    assert alice_api.get(f"/api/tags/{secret.pk}/").status_code == 404
    r = alice_api.post("/api/domains/tag/", {"ids": [mine.pk, his.pk], "add": ["Mine"]}, format="json")
    assert r.json()["domains"] == 1 and not his.tags.filter(name="Mine").exists()
    alice_api.post("/api/domains/tag/", {"ids": [his.pk], "remove": [secret.pk]}, format="json")
    assert his.tags.filter(pk=secret.pk).exists()
    assert alice_api.patch(f"/api/tags/{secret.pk}/", {"name": "x"}, format="json").status_code == 403
    assert alice_api.delete(f"/api/tags/{secret.pk}/").status_code == 403
    assert [t["name"] for t in alice_api.get("/api/tags/").json()] == ["Mine"]
    r = alice_api.post("/api/tags/", {"name": "Empty one"}, format="json")
    assert r.status_code == 201 and "Empty one" in [t["name"] for t in alice_api.get("/api/tags/").json()]


def test_an_admin_renames_recolours_and_deletes_a_tag_for_everyone(people):
    admin, alice, _ = people
    (d,) = domains_of(alice, "d.test")
    client_for(alice).post("/api/domains/tag/", {"ids": [d.pk], "add": ["Niche"]}, format="json")
    tag = Tag.objects.get(name="Niche")
    api = client_for(admin)
    assert api.patch(f"/api/tags/{tag.pk}/", {"color": "purple"}, format="json").status_code == 400
    Tag.objects.create(name="Taken")
    assert api.patch(f"/api/tags/{tag.pk}/", {"name": "taken"}, format="json").status_code == 400
    r = api.patch(f"/api/tags/{tag.pk}/", {"name": "Niche: beauty", "color": "pink"}, format="json")
    assert r.json() == {"id": tag.pk, "name": "Niche: beauty", "color": "pink"}
    assert [t["name"] for t in client_for(alice).get("/api/tags/").json()] == ["Niche: beauty"]
    assert api.delete(f"/api/tags/{tag.pk}/").status_code == 204
    assert not d.tags.exists()
    actions = set(AuditLog.objects.values_list("details__action", flat=True))
    assert {"tag_updated", "tag_deleted"} <= actions


def test_the_sites_list_reads_its_tags_in_one_query(people):
    _, alice, _ = people
    domains = domains_of(alice, *(f"s{i}.test" for i in range(12)))
    api = client_for(alice)
    api.post("/api/domains/tag/", {"ids": [d.pk for d in domains], "add": ["one", "two"]}, format="json")
    api.get("/api/domains/")
    with CaptureQueriesContext(connection) as few:
        api.get("/api/domains/")
    Domain.objects.bulk_create([Domain(name=f"t{i}.test", project=domains[0].project) for i in range(12)])
    api.post("/api/domains/tag/", {"ids": list(Domain.objects.values_list("pk", flat=True)), "add": ["one"]},
             format="json")  # fmt: skip
    with CaptureQueriesContext(connection) as many:
        api.get("/api/domains/")
    assert len(many) == len(few)


def test_the_traffic_page_narrows_by_the_same_tags(people):
    from apps.sites.models import Site

    _, alice, _ = people
    a, b = domains_of(alice, "a.test", "b.test")
    for d in (a, b):
        Site.objects.create(domain=d, current_release="r1", server=_server())
    api = client_for(alice)
    api.post("/api/domains/tag/", {"ids": [a.pk], "add": ["Beauty"]}, format="json")
    beauty = Tag.objects.get(name="Beauty").pk
    rows = lambda q: [r["domain"] for r in api.get(f"/api/traffic/sites/?{q}").json()["results"]]  # noqa: E731
    assert rows(f"tags={beauty}") == ["a.test"] and rows("tags=none") == ["b.test"]


def _server():
    from apps.infra.models import HostingProvider, Server

    provider, _ = HostingProvider.objects.get_or_create(name="own", defaults={"api_type": "manual"})
    return Server.objects.get_or_create(provider=provider, name="node-t", defaults={"ipv4": "203.0.113.9"})[0]
