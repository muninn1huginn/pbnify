"""Every API route, as an operator: someone else's objects stay out of reach, admin-only routes stay closed.

The routes come from the URL configuration itself, so a new route or method fails here until it is given a
rule below: that is the point — each one gets a decision about who may use it.
"""

import pytest
from django.contrib.auth import get_user_model
from django.urls import get_resolver
from rest_framework.test import APIClient

from apps.core.jobs import create_job
from apps.domains.models import Domain
from apps.infra.models import HostingProvider, Server
from apps.projects.models import Project
from apps.sites.models import Site

pytestmark = pytest.mark.django_db
User = get_user_model()
METHODS = ("get", "post", "put", "patch", "delete")


def api_routes() -> dict[str, set[str]]:
    """{route: methods} for everything under /api/."""

    def walk(patterns, prefix=""):
        for p in patterns:
            if hasattr(p, "url_patterns"):
                yield from walk(p.url_patterns, prefix + str(p.pattern))
            else:
                yield prefix + str(p.pattern), p.callback

    routes = {}
    for route, view in walk(get_resolver().url_patterns):
        if not route.startswith("api/") or "format" in route or route == "api/":
            continue
        actions = getattr(view, "actions", None)
        # (DRF adds "head" to a viewset's actions after its first request: only the real methods count)
        methods = set(actions) & set(METHODS) if actions else {m for m in METHODS if hasattr(view.cls, m)}
        methods &= set(view.cls.http_method_names)  # the router lists PUT even where the view refuses it
        routes[route] = routes.get(route, set()) | methods
    return routes


THEIRS = "theirs"  # someone else's object: 404 (or 403), nothing changes
ADMIN = "admin"  # closed to operators: 403
SCOPED = "scoped"  # open to operators, answers only about what they may see (checked in its own test below)
OPEN = "open"  # sign-in, own account, reference data: no objects of anyone else in it

S = "api/^sites/(?P<pk>[^/.]+)/"
F = r"api/^servers/(?P<server_pk>\d+)/files/"
RULES: dict[str, dict[str, str]] = {
    "api/auth/me/": {"get": OPEN},
    "api/auth/login/": {"post": OPEN},
    "api/auth/logout/": {"post": OPEN},
    "api/auth/2fa/setup/": {"get": OPEN},
    "api/auth/2fa/confirm/": {"post": OPEN},
    "api/auth/2fa/disable/": {"post": OPEN},
    "api/auth/invite/<str:token>/": {"get": OPEN, "post": OPEN},
    "api/settings/claude/": {"get": ADMIN, "put": ADMIN},
    "api/settings/claude/check/": {"post": ADMIN},
    "api/meta/": {"get": SCOPED},
    "api/dashboard/": {"get": SCOPED},
    "api/monitoring/": {"get": SCOPED},
    "api/costs/": {"get": ADMIN},
    "api/costs/budgets/<str:bucket>/": {"put": ADMIN},
    "api/costs/sync/": {"post": ADMIN},
    "api/costs/servers/": {"get": ADMIN},
    "api/costs/domains/": {"get": ADMIN},
    "api/monitoring/alerts/<int:pk>/resolve/": {"post": ADMIN},
    "api/providers/": {"get": SCOPED, "post": ADMIN},
    "api/providers/<str:kind>/<int:pk>/": {"patch": ADMIN, "delete": ADMIN},
    "api/providers/<str:kind>/<int:pk>/check/": {"post": ADMIN},
    "api/^domains/$": {"get": SCOPED, "post": SCOPED},
    "api/^domains/approve_purchase/$": {"post": ADMIN},
    "api/^domains/bulk_create/$": {"post": SCOPED},
    "api/^domains/bulk_delete/$": {"post": SCOPED},
    "api/^domains/export/$": {"get": SCOPED},
    "api/^domains/(?P<pk>[^/.]+)/$": {m: THEIRS for m in ("get", "patch", "delete")},
    "api/^sites/$": {"get": SCOPED, "post": SCOPED},
    "api/^sites/launch/$": {"post": SCOPED},
    "api/^sites/redeploy/$": {"post": SCOPED},
    "api/^sites/wayback_start_over/$": {"post": SCOPED},
    S + "$": {m: THEIRS for m in ("get", "put", "patch", "delete")},
    S + "approve_brand/$": {"post": THEIRS},
    S + "brand/$": {"get": THEIRS, "put": THEIRS},
    S + "change_dns/$": {"post": THEIRS},
    S + "crawler_policy/$": {"get": THEIRS, "put": THEIRS},
    S + "crawler_rollback/$": {"post": THEIRS},
    S + "dns_check/$": {"post": THEIRS},
    S + "health_check/$": {"post": THEIRS},
    S + "jobs/$": {"get": THEIRS},
    S + "move/$": {"post": THEIRS},
    S + "new_look/$": {"post": THEIRS},
    S + "placement/$": {"get": THEIRS, "post": THEIRS},
    S + "rollback/$": {"post": THEIRS},
    S + "wayback/$": {"get": THEIRS, "patch": THEIRS},
    S + "wayback/analyze/$": {"post": THEIRS},
    S + "wayback/approve_quality/$": {"post": THEIRS},
    S + "wayback/reset/$": {"post": THEIRS},
    S + "wayback/restore/$": {"post": THEIRS},
    "api/^jobs/$": {"get": SCOPED},
    "api/^jobs/summary/$": {"get": SCOPED},
    "api/^jobs/export/$": {"get": SCOPED},
    "api/^jobs/(?P<pk>[^/.]+)/$": {"get": THEIRS},
    "api/^jobs/(?P<pk>[^/.]+)/retry/$": {"post": THEIRS},
    # Servers are shared infrastructure: operators read a brief view (no addresses) and change nothing.
    "api/^servers/$": {"get": SCOPED, "post": ADMIN},
    "api/^servers/deploy_key/$": {"get": ADMIN},
    "api/^servers/collect_stats/$": {"post": ADMIN},
    "api/^servers/placement_policy/$": {"get": SCOPED, "put": ADMIN},
    "api/^servers/test_connection/$": {"post": ADMIN},
    "api/^servers/(?P<pk>[^/.]+)/$": {"get": SCOPED, "delete": ADMIN},
    "api/^servers/(?P<pk>[^/.]+)/audit/$": {"post": ADMIN},
    "api/^servers/(?P<pk>[^/.]+)/capacity/$": {"post": ADMIN},
    "api/^servers/(?P<pk>[^/.]+)/cost/$": {"post": ADMIN},
    "api/^servers/(?P<pk>[^/.]+)/prepare/$": {"post": ADMIN},
    # The file manager reaches into servers: admins only, every route.
    **{
        F + r: {m: ADMIN for m in methods}
        for r, methods in {
            "$": ["get"],
            "read/$": ["get"],
            "search/$": ["get"],
            "download/$": ["get"],
            "versions/$": ["get"],
            r"versions/(?P<version_pk>\d+)/$": ["get"],
            r"versions/(?P<version_pk>\d+)/restore/$": ["post"],
            "roots/$": ["get", "put"],
            "save/$": ["post"],
            "make/$": ["post"],
            "rename/$": ["post"],
            "move/$": ["post"],
            "copy/$": ["post"],
            "remove/$": ["post"],
            "upload/$": ["post"],
        }.items()
    },
    "api/^projects/$": {"get": SCOPED, "post": SCOPED},
    "api/^projects/(?P<pk>[^/.]+)/$": {m: THEIRS for m in ("get", "patch", "delete")},
    "api/^projects/(?P<pk>[^/.]+)/share/$": {"post": THEIRS},
    "api/^users/$": {"get": ADMIN},
    "api/^users/directory/$": {"get": SCOPED},
    "api/^users/(?P<pk>[^/.]+)/$": {"get": ADMIN, "patch": ADMIN},
    "api/^invites/$": {"get": ADMIN, "post": ADMIN},
    "api/^invites/(?P<pk>[^/.]+)/$": {m: ADMIN for m in ("get", "delete")},
    # Crawler access is platform-wide configuration: admins only (a site's own policy is a site route above).
    "api/crawler/": {"get": ADMIN},
    "api/crawler/apply/": {"post": ADMIN},
    "api/crawler/changes/": {"get": ADMIN},
    "api/crawler/overrides/bulk/": {"post": ADMIN},
    "api/^crawler/rules/$": {"get": ADMIN, "post": ADMIN},
    "api/^crawler/rules/bulk/$": {"post": ADMIN},
    "api/^crawler/rules/(?P<pk>[^/.]+)/$": {m: ADMIN for m in ("get", "put", "patch", "delete")},
    "api/^crawler/rollouts/$": {"get": ADMIN},
    "api/^crawler/rollouts/(?P<pk>[^/.]+)/$": {"get": ADMIN},
    "api/^crawler/experiments/$": {"get": ADMIN, "post": ADMIN},
    "api/^crawler/experiments/(?P<pk>[^/.]+)/$": {m: ADMIN for m in ("get", "put", "patch", "delete")},
    "api/^crawler/experiments/(?P<pk>[^/.]+)/collect/$": {"post": ADMIN},
    "api/^crawler/experiments/(?P<pk>[^/.]+)/results/$": {"get": ADMIN},
    "api/^crawler/experiments/(?P<pk>[^/.]+)/start/$": {"post": ADMIN},
    "api/^crawler/experiments/(?P<pk>[^/.]+)/stop/$": {"post": ADMIN},
    "api/crawler/simulate/": {"post": ADMIN},
    "api/crawler/sites/": {"get": ADMIN},
    "api/^crawler/sources/$": {"get": ADMIN, "post": ADMIN},
    "api/^crawler/sources/bulk/$": {"post": ADMIN},
    "api/^crawler/sources/export/$": {"get": ADMIN},
    "api/^crawler/sources/import/$": {"post": ADMIN},
    "api/^crawler/sources/(?P<pk>[^/.]+)/$": {m: ADMIN for m in ("get", "put", "patch", "delete")},
    "api/^crawler/templates/$": {"get": ADMIN, "post": ADMIN},
    "api/^crawler/templates/preview/$": {"post": ADMIN},
    "api/^crawler/templates/(?P<pk>[^/.]+)/$": {m: ADMIN for m in ("get", "put", "patch", "delete")},
    "api/^crawler/templates/(?P<pk>[^/.]+)/default/$": {"post": ADMIN},
    "api/^crawler/templates/(?P<pk>[^/.]+)/rollback/$": {"post": ADMIN},
    "api/^crawler/templates/(?P<pk>[^/.]+)/versions/$": {"get": ADMIN},
}


def test_every_route_has_a_rule():
    routes = api_routes()
    missing = {r: sorted(m - set(RULES.get(r, {}))) for r, m in routes.items() if m - set(RULES.get(r, {}))}
    stale = sorted(set(RULES) - set(routes))
    assert not missing, f"routes without an access rule (add them to RULES): {missing}"
    assert not stale, f"rules for routes that no longer exist: {stale}"


def client(user):
    c = APIClient()
    c.force_authenticate(user)
    return c


@pytest.fixture
def world(fakes):
    """Bob's project, domain, archive site and job; Alice is another operator with nothing of his."""
    alice = User.objects.create_user("alice", password="pw-12345", is_staff=True)
    bob = User.objects.create_user("bob", password="pw-12345", is_staff=True)
    r = client(bob).post("/api/sites/", {"new_domain": "bobs.test", "registrar": fakes["registrar"].pk,
                                         "kind": "wayback"}, format="json")  # fmt: skip
    assert r.status_code == 201, r.json()
    site = Site.objects.get(pk=r.json()["id"])
    own = HostingProvider.objects.create(name="own", api_type="manual")
    server = Server.objects.create(provider=own, name="node-x", ipv4="203.0.113.7", status=Server.Status.ACTIVE)
    return {
        "alice": alice, "bob": bob, "site": site, "domain": site.domain, "server": server,
        "project": Project.objects.get(owner=bob), "job": create_job("redeploy_site", site),
        "registrar": fakes["registrar"],
    }  # fmt: skip


def url_for(route: str, w) -> str:
    target = {"sites": w["site"], "domains": w["domain"], "jobs": w["job"], "projects": w["project"],
              "servers": w["server"], "users": w["bob"], "invites": None, "crawler": None}  # fmt: skip
    kind = route.replace("^", "").split("/")[1]
    pk = target[kind].pk if target.get(kind) is not None else 1
    path = "/" + route.replace("(?P<pk>[^/.]+)", str(pk)).replace(r"(?P<server_pk>\d+)", str(pk))
    path = path.replace(r"(?P<version_pk>\d+)", "1").replace("^", "").replace("$", "")
    return path.replace("<str:kind>", "registrar").replace("<int:pk>", str(w["registrar"].pk))


def snapshot(w) -> tuple:
    site = Site.objects.filter(pk=w["site"].pk).values().first()
    domain = Domain.objects.filter(pk=w["domain"].pk).values().first()
    return site, domain, Project.objects.filter(pk=w["project"].pk).values().first(), w["job"].steps.count()


@pytest.mark.parametrize("access", [THEIRS, ADMIN])
def test_operator_cannot_reach_what_is_not_theirs(world, access):
    alice = client(world["alice"])
    before = snapshot(world)
    checked = 0
    for route, methods in RULES.items():
        for method, rule in methods.items():
            if rule != access:
                continue
            path = url_for(route, world)
            if route.startswith(S) and method == "delete":
                path += f"?confirm={world['domain'].name}"
            r = getattr(alice, method)(path, {}, format="json")
            expected = (404,) if access == THEIRS else (403,)
            if access == THEIRS and route.startswith("api/^projects/"):
                expected = (403, 404)
            assert r.status_code in expected, f"{method.upper()} {path}: {r.status_code}"
            checked += 1
    assert checked > 10
    assert snapshot(world) == before, "nothing of Bob's changed"


def test_scoped_routes_answer_only_about_what_the_operator_sees(world):
    alice, bob = client(world["alice"]), client(world["bob"])
    site, domain, project = world["site"], world["domain"], world["project"]
    for path in ("/api/domains/", "/api/sites/", "/api/jobs/", "/api/projects/"):
        assert alice.get(path).json()["count"] == 0, path
        assert bob.get(path).json()["count"] >= 1, path
    assert alice.get(f"/api/dashboard/?project={project.pk}").json()["kpis"]["sites_total"] == 0
    assert alice.get(f"/api/jobs/?project={project.pk}").json()["count"] == 0
    from apps.monitoring.models import Alert

    Alert.objects.create(key=f"site:{site.pk}:down", message="down", affected=[domain.name])
    Alert.objects.create(key="domains:expiring:30d:x", message="expiring", affected=[domain.name, "mine.test"])
    mon = alice.get("/api/monitoring/").json()
    assert mon["sites"] == [] and all(domain.name not in a["affected"] for a in mon["alerts"]), "nothing of Bob's"
    assert len(bob.get("/api/monitoring/").json()["alerts"]) == 2
    assert alice.get("/api/jobs/summary/").json()["total"] == 0 and bob.get("/api/jobs/summary/").json()["total"] >= 1
    for path in ("/api/domains/export/", "/api/jobs/export/"):  # CSV: the same rows as the list, no more
        alice_csv, bob_csv = (b"".join(c.get(path).streaming_content).decode().splitlines() for c in (alice, bob))
        assert len(alice_csv) == 1 and len(bob_csv) >= 2, path

    ids = {"ids": [site.pk]}
    assert alice.post("/api/sites/launch/", ids, format="json").json() == []
    assert alice.post("/api/sites/redeploy/", ids, format="json").json() == []
    assert alice.post("/api/sites/wayback_start_over/", ids, format="json").json() == {"done": [], "skipped": {}}
    r = alice.post("/api/domains/bulk_delete/", {"ids": [domain.pk], "confirm": "delete 0"}, format="json")
    assert Domain.objects.filter(pk=domain.pk).exists() and Site.objects.filter(pk=site.pk).exists(), r.json()

    # Creating cannot land in or take from someone else's project.
    assert alice.post("/api/domains/", {"name": "x.test", "project": project.pk}, format="json").status_code == 400
    assert alice.post("/api/sites/", {"domain": domain.pk, "kind": "generated"}, format="json").status_code == 400
    r = alice.post("/api/domains/bulk_create/", {"names": ["bobs.test"]}, format="json").json()
    assert r["created"] == 0 and Domain.objects.get(name="bobs.test").project_id == project.pk
    assert alice.post("/api/projects/", {"name": "Mine"}, format="json").json()["owner"] == world["alice"].pk

    # Shared reference data: names, never settings, addresses or secrets.
    providers = alice.get("/api/providers/").json()
    assert providers["can_edit"] is False and all(set(p) <= {"kind", "id", "name", "api_type", "is_active"}
                                                  for p in providers["providers"])  # fmt: skip
    one = alice.get(f"/api/servers/{world['server'].pk}/").json()
    for server in [*alice.get("/api/servers/").json()["results"], one]:
        assert not {"ipv4", "ipv6", "ssh_host", "ssh_user", "security", "monthly_cost"} & set(server)
    assert set(alice.get("/api/servers/placement_policy/").json()) <= {
        "max_sites_per_subnet24", "max_sites_per_asn", "max_sites_per_provider", "updated_at"}  # fmt: skip
    assert all(set(r) <= {"id", "name", "api_type"} for r in alice.get("/api/meta/").json()["registrars"])
    assert all(set(u) == {"id", "username"} for u in alice.get("/api/users/directory/").json())
