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
from apps.redirects.models import RedirectRule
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
    "api/auth/password/": {"post": OPEN},
    "api/auth/invite/<str:token>/": {"get": OPEN, "post": OPEN},
    "api/auth/reset/<str:token>/": {"get": OPEN, "post": OPEN},
    "api/settings/claude/": {"get": ADMIN, "put": ADMIN},
    "api/settings/claude/check/": {"post": ADMIN},
    "api/settings/dataforseo/": {"get": ADMIN, "put": ADMIN},
    "api/settings/dataforseo/check/": {"post": ADMIN},
    "api/meta/": {"get": SCOPED},
    "api/dashboard/": {"get": SCOPED},
    "api/monitoring/": {"get": SCOPED},
    "api/monitoring/sites/": {"get": SCOPED},
    "api/monitoring/sites/export/": {"get": SCOPED},
    "api/monitoring/expiring/export/": {"get": SCOPED},
    "api/indexing/": {"get": SCOPED},
    "api/indexing/schedule/": {"put": ADMIN},
    "api/indexing/run/": {"post": ADMIN},
    "api/indexing/check/": {"post": SCOPED},
    "api/indexing/sites/<int:pk>/": {"get": THEIRS},
    "api/indexing/sites/<int:pk>/check/": {"post": THEIRS},
    "api/redirects/": {"get": SCOPED, "post": SCOPED},
    "api/redirects/<int:pk>/": {"patch": THEIRS, "delete": THEIRS},
    "api/redirects/bulk/": {"post": SCOPED},
    "api/redirects/export/": {"get": SCOPED},
    "api/redirects/issues/": {"get": SCOPED},
    "api/redirects/validate/": {"post": THEIRS},
    "api/redirects/deploy/": {"post": THEIRS},
    "api/redirects/test/": {"post": THEIRS},
    "api/redirects/shorten/": {"post": THEIRS},
    "api/redirects/history/": {"get": THEIRS},
    "api/redirects/rollback/": {"post": THEIRS},
    "api/redirects/import/": {"post": THEIRS},
    "api/redirects/import/<int:pk>/apply/": {"post": THEIRS},
    "api/redirects/import/<int:pk>/report/": {"get": THEIRS},
    "api/redirects/suggest/": {"post": THEIRS},
    "api/redirects/settings/": {"get": ADMIN, "put": ADMIN},
    "api/interlinking/overview/": {"get": SCOPED},
    "api/interlinking/runs/": {"get": SCOPED, "post": SCOPED},
    "api/interlinking/runs/<int:pk>/": {"get": THEIRS},
    "api/interlinking/runs/<int:pk>/cancel/": {"post": THEIRS},
    "api/interlinking/suggestions/": {"get": SCOPED},
    "api/interlinking/suggestions/bulk/": {"post": SCOPED},
    "api/interlinking/suggestions/<int:pk>/": {"patch": THEIRS},
    "api/interlinking/suggestions/<int:pk>/preview/": {"get": THEIRS},
    "api/interlinking/suggestions/<int:pk>/page-preview/": {"get": THEIRS},
    "api/interlinking/pages/": {"get": SCOPED},
    "api/interlinking/page-links/": {"get": SCOPED},
    "api/interlinking/graph/": {"get": SCOPED},
    "api/interlinking/settings/<int:pk>/": {"get": THEIRS, "patch": THEIRS},
    "api/publishing/": {"get": SCOPED},
    "api/publishing/sites/<int:pk>/": {"get": THEIRS},
    "api/publishing/sites/<int:pk>/plan/": {"put": ADMIN},
    "api/publishing/posts/<int:pk>/": {"patch": ADMIN},
    "api/publishing/posts/<int:pk>/approve/": {"post": ADMIN},
    "api/publishing/posts/<int:pk>/publish-now/": {"post": ADMIN},
    "api/publishing/posts/<int:pk>/skip/": {"post": ADMIN},
    "api/publishing/posts/<int:pk>/write/": {"post": ADMIN},
    "api/costs/": {"get": ADMIN},
    "api/costs/budgets/<str:bucket>/": {"put": ADMIN},
    "api/costs/sync/": {"post": ADMIN},
    "api/costs/servers/": {"get": ADMIN},
    "api/costs/domains/": {"get": ADMIN},
    "api/costs/domains/export/": {"get": ADMIN},
    "api/costs/usage/": {"get": ADMIN},
    "api/costs/domains/renew/": {"post": ADMIN},
    "api/costs/domains/check/": {"post": ADMIN},
    "api/costs/domains/<int:pk>/renew/": {"post": ADMIN},
    "api/costs/domains/<int:pk>/auto-renew/": {"post": ADMIN},
    "api/sites/<int:site_id>/content/": {"get": THEIRS},
    "api/sites/<int:site_id>/content/page/": {"get": THEIRS, "put": THEIRS},
    "api/sites/<int:site_id>/content/revisions/": {"get": THEIRS},
    **{
        f"api/sites/<int:site_id>/content/{a}/": {"post": THEIRS}
        for a in ("restore", "discard", "revert", "publish", "preview", "css/restore", "css/publish")
    },
    "api/sites/<int:site_id>/content/css/": {"get": THEIRS, "put": THEIRS},
    "api/sites/<int:site_id>/content/css/ai/": {"post": THEIRS},
    "api/sites/<int:site_id>/content/css/ai/<int:run_id>/": {"get": THEIRS},
    "api/sites/<int:site_id>/content/css/ai/<int:run_id>/<str:action>/": {"post": THEIRS},
    "api/sites/<int:site_id>/ai-editor/": {"get": THEIRS},
    "api/sites/<int:site_id>/ai-editor/batches/": {"post": THEIRS},
    "api/sites/<int:site_id>/ai-editor/batches/estimate/": {"post": THEIRS},
    "api/sites/<int:site_id>/ai-editor/batches/<int:batch_id>/": {"get": THEIRS},
    "api/sites/<int:site_id>/ai-editor/batches/<int:batch_id>/<str:action>/": {"post": THEIRS},
    "api/sites/<int:site_id>/visual-editor/": {"get": THEIRS},
    "api/sites/<int:site_id>/visual-editor/page/": {"get": THEIRS, "put": THEIRS},
    "api/sites/<int:site_id>/visual-editor/render/": {"post": THEIRS},
    "api/sites/<int:site_id>/visual-editor/canvas/": {"post": THEIRS},
    "api/sites/<int:site_id>/visual-editor/design/": {"get": THEIRS, "put": THEIRS},
    "api/sites/<int:site_id>/visual-editor/design/restore/": {"post": THEIRS},
    "api/sites/<int:site_id>/visual-editor/design/ai/": {"post": THEIRS},
    "api/sites/<int:site_id>/visual-editor/design/ai/<int:run_id>/": {"get": THEIRS},
    "api/sites/<int:site_id>/visual-editor/design/ai/<int:run_id>/<str:action>/": {"post": THEIRS},
    "api/sites/<int:site_id>/visual-editor/components/": {"get": THEIRS, "post": THEIRS},
    "api/sites/<int:site_id>/visual-editor/components/<str:ref>/": {"patch": THEIRS, "delete": THEIRS},
    "api/sites/<int:site_id>/visual-editor/components/<str:ref>/push/": {"post": THEIRS},
    "api/sites/<int:site_id>/visual-editor/components/<str:ref>/sync/": {"post": THEIRS},
    "api/sites/<int:site_id>/visual-editor/components/<str:ref>/revert/": {"post": THEIRS},
    "api/sites/<int:site_id>/visual-editor/components/<str:ref>/variants/": {"post": THEIRS},
    "api/sites/<int:site_id>/visual-editor/components/<str:ref>/variants/<str:name>/": {"delete": THEIRS},
    "api/sites/<int:site_id>/visual-editor/assets/": {"get": THEIRS},
    "api/sites/<int:site_id>/visual-editor/pages/": {"get": THEIRS, "post": THEIRS},
    "api/sites/<int:site_id>/visual-editor/pages/<str:action>/": {"post": THEIRS},
    "api/sites/<int:site_id>/visual-editor/templates/": {"get": THEIRS, "post": THEIRS},
    "api/sites/<int:site_id>/visual-editor/templates/<int:template_id>/": {"delete": THEIRS},
    "api/sites/<int:site_id>/visual-editor/templates/<int:template_id>/apply/": {"post": THEIRS},
    "api/sites/<int:site_id>/visual-editor/assistant/": {"get": THEIRS, "post": THEIRS},
    "api/sites/<int:site_id>/visual-editor/assistant/variants/": {"post": THEIRS},
    "api/sites/<int:site_id>/visual-editor/assistant/batches/": {"post": THEIRS},
    "api/sites/<int:site_id>/visual-editor/assistant/batches/estimate/": {"post": THEIRS},
    "api/sites/<int:site_id>/visual-editor/assistant/batches/<int:batch_id>/": {"get": THEIRS},
    "api/sites/<int:site_id>/visual-editor/assistant/batches/<int:batch_id>/<str:action>/": {"post": THEIRS},
    "api/sites/<int:site_id>/visual-editor/assistant/<int:run_id>/": {"get": THEIRS},
    "api/sites/<int:site_id>/visual-editor/assistant/<int:run_id>/<str:action>/": {"post": THEIRS},
    "api/sites/<int:site_id>/ai-editor/runs/": {"post": THEIRS},
    "api/sites/<int:site_id>/ai-editor/runs/<int:run_id>/": {"get": THEIRS},
    **{
        f"api/sites/<int:site_id>/ai-editor/runs/<int:run_id>/{a}/": {"post": THEIRS}
        for a in ("apply", "discard", "cancel", "regenerate", "preview")
    },
    "api/monitoring/alerts/<int:pk>/resolve/": {"post": ADMIN},
    "api/providers/": {"get": SCOPED, "post": ADMIN},
    "api/providers/<str:kind>/<int:pk>/": {"patch": ADMIN, "delete": ADMIN},
    "api/providers/<str:kind>/<int:pk>/check/": {"post": ADMIN},
    "api/^domains/$": {"get": SCOPED, "post": SCOPED},
    "api/^domains/approve_purchase/$": {"post": ADMIN},
    "api/^domains/bulk_create/$": {"post": SCOPED},
    "api/^domains/bulk_delete/$": {"post": SCOPED},
    "api/^domains/matching/$": {"get": SCOPED},
    "api/^domains/in_registrar/$": {"get": SCOPED},
    "api/^domains/tag/$": {"post": SCOPED},
    "api/^domains/move/$": {"post": SCOPED},
    "api/^tags/$": {"get": SCOPED, "post": OPEN},
    "api/^tags/(?P<pk>[^/.]+)/$": {"get": OPEN, "patch": ADMIN, "delete": ADMIN},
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
    "api/^jobs/(?P<pk>[^/.]+)/dismiss/$": {"post": THEIRS},
    # Servers are shared infrastructure: operators read a brief view (no addresses) and change nothing.
    "api/^servers/$": {"get": SCOPED, "post": ADMIN},
    "api/^servers/deploy_key/$": {"get": ADMIN},
    "api/^servers/collect_stats/$": {"post": ADMIN},
    "api/^servers/audit_all/$": {"post": ADMIN},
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
    "api/^projects/(?P<pk>[^/.]+)/transfer/$": {"post": THEIRS},
    "api/^users/$": {"get": ADMIN},
    "api/^users/directory/$": {"get": SCOPED},
    "api/^users/(?P<pk>[^/.]+)/$": {"get": ADMIN, "patch": ADMIN, "delete": ADMIN},
    "api/^users/(?P<pk>[^/.]+)/reset-link/$": {"post": ADMIN},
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
    "api/^crawler/network-rules/$": {"get": ADMIN, "post": ADMIN},
    "api/^crawler/network-rules/bulk/$": {"post": ADMIN},
    "api/^crawler/network-rules/(?P<pk>[^/.]+)/$": {m: ADMIN for m in ("get", "put", "patch", "delete")},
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
    "api/^crawler/gates/$": {"get": ADMIN, "post": ADMIN},
    "api/^crawler/gates/(?P<pk>[^/.]+)/$": {m: ADMIN for m in ("get", "put", "patch", "delete")},
    "api/^crawler/ip-lists/$": {"get": ADMIN, "post": ADMIN},
    "api/^crawler/ip-lists/catalogue/$": {"get": ADMIN},
    "api/^crawler/ip-lists/(?P<pk>[^/.]+)/$": {"delete": ADMIN},
    "api/^crawler/ip-lists/(?P<pk>[^/.]+)/refresh/$": {"post": ADMIN},
    "api/^crawler/sources/$": {"get": ADMIN, "post": ADMIN},
    "api/^crawler/sources/bulk/$": {"post": ADMIN},
    "api/^crawler/sources/add_many/$": {"post": ADMIN},
    "api/^crawler/sources/export/$": {"get": ADMIN},
    "api/^crawler/sources/import/$": {"post": ADMIN},
    "api/^crawler/sources/(?P<pk>[^/.]+)/$": {m: ADMIN for m in ("get", "put", "patch", "delete")},
    "api/^crawler/templates/$": {"get": ADMIN, "post": ADMIN},
    "api/^crawler/templates/preview/$": {"post": ADMIN},
    "api/^crawler/templates/(?P<pk>[^/.]+)/$": {m: ADMIN for m in ("get", "put", "patch", "delete")},
    "api/^crawler/templates/(?P<pk>[^/.]+)/default/$": {"post": ADMIN},
    "api/^crawler/templates/(?P<pk>[^/.]+)/rollback/$": {"post": ADMIN},
    "api/^crawler/templates/(?P<pk>[^/.]+)/versions/$": {"get": ADMIN},
    "api/ai-generator/meta/": {"get": OPEN},
    "api/ai-generator/sites/": {"get": SCOPED},
    "api/ai-generator/sites/<int:site_id>/spec/": {"get": THEIRS, "put": THEIRS},
    "api/ai-generator/sites/<int:site_id>/estimate/": {"post": THEIRS},
    "api/ai-generator/sites/<int:site_id>/runs/": {"post": THEIRS},
    "api/ai-generator/runs/<int:pk>/": {"get": THEIRS},
    "api/ai-generator/runs/<int:pk>/blueprint/": {"put": THEIRS},
    "api/ai-generator/runs/<int:pk>/usage/": {"get": THEIRS},
    **{
        f"api/ai-generator/runs/<int:pk>/{a}/": {"post": THEIRS}
        for a in (
            "pause",
            "resume",
            "cancel",
            "continue",
            "build-preview",
            "redesign",
            "deploy",
            "approve-pages",
            "locale-estimate",
            "add-locale",
        )
    },
    "api/ai-generator/pages/<int:pk>/": {"get": THEIRS, "patch": THEIRS},
    **{f"api/ai-generator/pages/<int:pk>/{a}/": {"post": THEIRS} for a in ("regenerate", "approve", "reject")},
    "api/ai-generator/pages/<int:pk>/seo/": {"get": THEIRS, "put": THEIRS},
    **{f"api/ai-generator/pages/<int:pk>/seo/{a}/": {"post": THEIRS} for a in ("analyze", "competitors", "structure")},
    "api/ai-generator/keywords/parse/": {"post": OPEN},
    "api/ai-generator/seo/locations/": {"get": OPEN},
    "api/ai-generator/sites/<int:site_id>/research/": {"get": THEIRS, "put": THEIRS},
    **{f"api/ai-generator/sites/<int:site_id>/research/{a}/": {"post": THEIRS} for a in ("analyze", "competitors")},
    "api/ai-generator/releases/<int:pk>/": {"get": THEIRS},
    "api/ai-generator/releases/<int:pk>/approve/": {"post": THEIRS},
    "api/ai-generator/sites/<int:site_id>/media/": {"get": THEIRS, "post": THEIRS},
    "api/ai-generator/sites/<int:site_id>/media/stock/": {"post": THEIRS},
    "api/ai-generator/sites/<int:site_id>/media/generate/": {"post": THEIRS},
    "api/ai-generator/media/<int:pk>/": {"get": THEIRS, "patch": THEIRS, "delete": THEIRS},
    "api/ai-generator/media/<int:pk>/file/": {"get": THEIRS},
    "api/ai-generator/media/<int:pk>/approve/": {"post": THEIRS},
    "api/ai-generator/media/<int:pk>/reject/": {"post": THEIRS},
    "api/ai-generator/bulk/import/": {"post": SCOPED},
    "api/ai-generator/bulk/start/": {"post": SCOPED},
    "api/ai-generator/prompts/": {"get": ADMIN},
    "api/ai-generator/prompts/<int:pk>/": {"put": ADMIN},
    # Link Placement: admins keep the acceptors (operators read the ones open to them); plans and placements are
    # their author's, on sites they can see.
    "api/link-placement/meta/": {"get": OPEN},
    "api/link-placement/donors/": {"get": SCOPED},
    "api/link-placement/page-check/": {"post": SCOPED},
    "api/link-placement/jobs/": {"get": SCOPED},
    "api/link-placement/settings/": {"get": ADMIN, "put": ADMIN},
    "api/^link-placement/acceptors/$": {"get": SCOPED, "post": ADMIN},
    "api/^link-placement/acceptors/(?P<pk>[^/.]+)/$": {"get": SCOPED, **{m: ADMIN for m in ("put", "patch", "delete")}},
    "api/^link-placement/acceptors/(?P<pk>[^/.]+)/check/$": {"post": ADMIN},
    "api/^link-placement/plans/$": {"get": SCOPED, "post": SCOPED},
    "api/^link-placement/plans/(?P<pk>[^/.]+)/$": {m: THEIRS for m in ("get", "put", "patch", "delete")},
    "api/^link-placement/plans/(?P<pk>[^/.]+)/run/$": {"post": THEIRS},
    "api/^link-placement/plans/(?P<pk>[^/.]+)/import/$": {"post": THEIRS},
    "api/^link-placement/placements/$": {"get": SCOPED, "post": SCOPED},
    "api/^link-placement/placements/bulk/$": {"post": SCOPED},
    "api/^link-placement/placements/(?P<pk>[^/.]+)/$": {m: THEIRS for m in ("get", "put", "patch", "delete")},
    **{
        f"api/^link-placement/placements/(?P<pk>[^/.]+)/{a}/$": {"post": THEIRS}
        for a in (
            "prepare",
            "edit",
            "rebuild-preview",
            "submit",
            "send-back",
            "approve",
            "deploy",
            "rollback",
            "unpublish",
            "verify",
            "use-suggestion",
            "restore",
        )
    },  # fmt: skip
    **{f"api/^link-placement/placements/(?P<pk>[^/.]+)/{a}/$": {"get": THEIRS} for a in ("diff", "revisions")},
    # Notification Center: everyone has only their own notifications, preferences and delivery logs; channels,
    # settings and resending are for admins.
    # Website Migration: on the user's own sites; approving for deploy is an admin's
    "api/sites/<int:pk>/hreflang/": {"get": THEIRS, "post": THEIRS, "patch": THEIRS},
    "api/sites/<int:pk>/hreflang/check/": {"post": THEIRS},
    "api/sites/<int:pk>/migration/": {"get": THEIRS},
    "api/sites/<int:pk>/migration/start/": {"post": THEIRS},
    "api/sites/<int:pk>/migration/pages/": {"get": THEIRS},
    "api/sites/<int:pk>/migration/select/": {"post": THEIRS},
    "api/sites/<int:pk>/migration/import/": {"post": THEIRS},
    "api/sites/<int:pk>/migration/approve/": {"post": ADMIN},
    "api/sites/<int:pk>/migration/settings/": {"patch": THEIRS},
    "api/sites/<int:pk>/migration/rules/": {"get": THEIRS, "post": THEIRS},
    "api/sites/<int:pk>/migration/rules/bulk/": {"post": THEIRS},
    "api/sites/<int:pk>/migration/rules/<int:rule_id>/": {"patch": THEIRS, "delete": THEIRS},
    "api/sites/<int:pk>/migration/translation/": {"patch": THEIRS},
    "api/sites/<int:pk>/migration/translation/estimate/": {"get": THEIRS},
    "api/sites/<int:pk>/migration/translation/<int:page_id>/": {"get": THEIRS, "post": THEIRS},
    "api/sites/<int:pk>/migration/translate/": {"post": THEIRS},
    "api/sites/<int:pk>/migration/blocks/<int:page_id>/": {"get": THEIRS},
    "api/sites/<int:pk>/migration/rewrites/": {"post": THEIRS},
    "api/sites/<int:pk>/migration/rewrites/<int:rewrite_id>/": {"patch": THEIRS},
    "api/sites/<int:pk>/migration/dry-run/": {"get": THEIRS},
    "api/sites/<int:pk>/migration/diff/<int:page_id>/": {"get": THEIRS},
    "api/migration/profiles/": {"get": SCOPED, "post": OPEN},
    "api/migration/profiles/<int:pk>/": {"patch": THEIRS, "delete": THEIRS},
    # Traffic: sums over the sites the user sees; one site's page is theirs
    "api/traffic/": {"get": SCOPED},
    "api/traffic/sites/": {"get": SCOPED},
    "api/traffic/sites/export/": {"get": SCOPED},
    "api/traffic/site/<int:pk>/": {"get": THEIRS},
    "api/traffic/googlebot-gone/dismiss/": {"post": SCOPED},  # another's site is passed over (test_traffic)
    "api/notifications/": {"get": SCOPED},
    "api/notifications/meta/": {"get": OPEN},
    "api/notifications/unread-count/": {"get": SCOPED},
    "api/notifications/read/": {"post": SCOPED},
    "api/notifications/<int:pk>/acknowledge/": {"post": THEIRS},
    "api/notifications/preferences/": {"get": OPEN, "put": OPEN},
    "api/notifications/mutes/<int:pk>/": {"delete": OPEN},
    "api/notifications/telegram/link/": {"post": OPEN, "delete": OPEN},
    "api/notifications/telegram/link/check/": {"post": OPEN},
    "api/notifications/test/": {"post": OPEN},
    "api/notifications/deliveries/": {"get": SCOPED},
    "api/notifications/deliveries/resend/": {"post": ADMIN},
    "api/notifications/channels/": {"get": ADMIN, "put": ADMIN},
    "api/notifications/channels/<str:channel>/": {"get": ADMIN, "put": ADMIN},
    "api/notifications/channels/<str:channel>/check/": {"post": ADMIN},
    "api/notifications/settings/": {"get": ADMIN, "put": ADMIN},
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


@pytest.fixture(autouse=True)
def unthrottled(monkeypatch):
    """Access, not rate limits, is tested here: Alice calls every route, a few of them throttled (Heavy, a few a
    minute), and a run that took its time elsewhere could see a 429 instead of the 404 it checks for."""
    from apps.api.permissions import Heavy

    monkeypatch.setattr(Heavy, "allow_request", lambda self, request, view: True)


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
    ai = bobs_ai(site, bob)
    return {
        "ai": ai,
        "lp": bobs_placement(site, bob),
        "notification": bobs_notification(site, bob),
        "redirects": bobs_redirects(site, bob),
        "interlinking": bobs_links(site, bob),
        "alice": alice, "bob": bob, "site": site, "domain": site.domain, "server": server,
        "project": Project.objects.get(owner=bob), "job": create_job("redeploy_site", site),
        "registrar": fakes["registrar"],
    }  # fmt: skip


def bobs_redirects(site, bob) -> dict:
    """A rule and a CSV import on Bob's site, so the redirects routes have real targets."""
    from apps.redirects.models import RedirectImportBatch, RedirectRule

    rule = RedirectRule.objects.create(site=site, source_path="/old/", destination_url="/new/", created_by=bob)
    return {"rule": rule, "batch": RedirectImportBatch.objects.create(site=site, created_by=bob)}


def bobs_links(site, bob) -> dict:
    """A run of the Internal Linking Engine on Bob's site and its proposal."""
    from apps.interlinking.models import LinkRun, LinkSuggestion

    run = LinkRun.objects.create(site=site, kind="suggest", started_by=bob)
    suggestion = LinkSuggestion.objects.create(site=site, run=run, source_path="/", target_path="/a/", anchor="a",
                                               anchor_type="natural", score=0.5)  # fmt: skip
    return {"run": run, "suggestion": suggestion}


def bobs_ai(site, bob) -> dict:
    """An AI spec, run, page, revision and release on Bob's site, so the ai-generator routes have real targets."""
    from apps.aigen.models import GeneratedPage, GenerationRun, GenerationSpec, PageRevision, SiteRelease

    spec = GenerationSpec.objects.create(site=site, owner=bob, brand_name="B", topic="t")
    run = GenerationRun.objects.create(
        site=site,
        spec=spec,
        idempotency_key="bob",
        status="draft_ready",
        snapshot={"spec": {"primary_locale": "en", "extra_locales": []}},
    )
    page = GeneratedPage.objects.create(
        run=run, site=site, logical_id="home", locale="en", page_type="home", title="Home"
    )
    rev = PageRevision.objects.create(page=page, number=1, content={"title": "Home"}, author_kind="ai")
    GeneratedPage.objects.filter(pk=page.pk).update(current_revision=rev)
    release = SiteRelease.objects.create(run=run, number=1, manifest={"pages": []}, content_hash="x")
    from apps.aigen.models import MediaAsset

    media = MediaAsset.objects.create(
        site=site,
        source_kind="upload",
        filename="a.png",
        path="/nonexistent",
        sha256="0" * 64,
        mime="image/png",
        license="own",
    )
    return {"run": run, "page": page, "release": release, "media": media}


def bobs_placement(site, bob) -> dict:
    """An acceptor open to everybody, Bob's anchor plan and a placement on his site."""
    from apps.linkplacement.models import Acceptor, AnchorPlan, Placement

    acceptor = Acceptor.objects.create(name="Shop", target_url="https://shop.example.com/")
    plan = AnchorPlan.objects.create(name="Bob's plan", created_by=bob)
    placement = Placement.objects.create(plan=plan, acceptor=acceptor, donor_site=site, anchor_text="shop",
                                         placement_type="homepage", created_by=bob)  # fmt: skip
    return {"acceptors": acceptor, "plans": plan, "placements": placement}


def bobs_notification(site, bob):
    """A critical notification of Bob's (acknowledging it is his alone)."""
    from apps.notifications.models import Notification, NotificationEvent

    event = NotificationEvent.objects.create(event_type="deploy.failed", source_module="deploy", severity="critical",
                                             title="Deployment failed", deduplication_key="bob")  # fmt: skip
    return Notification.objects.create(event=event, recipient=bob)


def url_for(route: str, w) -> str:
    if route.startswith("api/^link-placement/"):
        target = w["lp"].get(route.replace("^", "").split("/")[2])
        path = "/" + route.replace("(?P<pk>[^/.]+)", str(target.pk if target else 1))
        return path.replace("^", "").replace("$", "")
    if route.startswith("api/ai-generator/"):
        kind = route.split("/")[2]
        target = {
            "runs": w["ai"]["run"],
            "pages": w["ai"]["page"],
            "releases": w["ai"]["release"],
            "media": w["ai"]["media"],
        }.get(kind)
        path = "/" + route.replace("<int:site_id>", str(w["site"].pk)).replace("<int:version_pk>", "1")
        return path.replace("<int:pk>", str(target.pk if target else 1))
    target = {"sites": w["site"], "domains": w["domain"], "jobs": w["job"], "projects": w["project"],
              "servers": w["server"], "users": w["bob"], "invites": None, "crawler": None,
              "notifications": w["notification"]}  # fmt: skip
    kind = route.replace("^", "").split("/")[1]
    pk = target[kind].pk if target.get(kind) is not None else 1
    path = "/" + route.replace("(?P<pk>[^/.]+)", str(pk)).replace(r"(?P<server_pk>\d+)", str(pk))
    path = path.replace(r"(?P<version_pk>\d+)", "1").replace("^", "").replace("$", "")
    path = path.replace("<str:kind>", "registrar").replace("<str:channel>", "telegram")
    path = path.replace("<int:site_id>", str(w["site"].pk)).replace("<int:run_id>", "1")
    if kind == "redirects":
        target = w["redirects"]["batch" if "/import/" in route else "rule"]
        return path.replace("<int:pk>", str(target.pk))
    if kind == "interlinking":
        target = w["site"] if "/settings/" in route else w["interlinking"][
            "suggestion" if "/suggestions/" in route else "run"]  # fmt: skip
        return path.replace("<int:pk>", str(target.pk))
    if kind in ("indexing", "publishing", "traffic", "sites"):
        return path.replace("<int:pk>", str(w["site"].pk))
    return path.replace("<int:pk>", str((w["notification"] if kind == "notifications" else w["registrar"]).pk))


def snapshot(w) -> tuple:
    site = Site.objects.filter(pk=w["site"].pk).values().first()
    domain = Domain.objects.filter(pk=w["domain"].pk).values().first()
    ai = tuple(type(o).objects.filter(pk=o.pk).values().first() for o in [*w["ai"].values(), *w["lp"].values()])
    return site, domain, Project.objects.filter(pk=w["project"].pk).values().first(), w["job"].steps.count(), ai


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
    assert alice.get("/api/monitoring/sites/").json()["count"] == 0 and mon["summary"]["sites"] == 0
    assert all(domain.name not in a["affected"] for a in mon["alerts"]), "nothing of Bob's"
    assert len(bob.get("/api/monitoring/").json()["alerts"]) == 2
    # Redirects: Bob's rules out of sight, his site out of reach whatever the body names
    rule = world["redirects"]["rule"]
    assert alice.get("/api/redirects/").json()["count"] == 0 and bob.get("/api/redirects/").json()["count"] == 1
    assert alice.post("/api/redirects/bulk/", {"ids": [rule.pk], "action": "delete"}, format="json").json()[
        "rules"] == 0  # fmt: skip
    on_bobs = (("validate", {"site": site.pk}), ("deploy", {"site": site.pk}), ("test", {"rule": rule.pk}),
               ("import", {"site": site.pk, "csv": "source_url,destination_url\n/a,/b\n"}),
               ("suggest", {"site": site.pk}), ("shorten", {"rule": rule.pk, "destination": "/x"}))  # fmt: skip
    for path, body in on_bobs:
        assert alice.post(f"/api/redirects/{path}/", body, format="json").status_code == 404, path
    assert alice.post("/api/redirects/", {"site": site.pk, "source": "/z", "destination_url": "/"},
                      format="json").status_code == 404  # fmt: skip
    assert RedirectRule.objects.filter(pk=rule.pk).exists()
    # Internal Linking: Bob's runs, proposals and pages out of sight and out of reach
    links = world["interlinking"]
    assert alice.get("/api/interlinking/overview/").json()["sites"] == []
    assert alice.get("/api/interlinking/overview/").json()["count"] == 0
    for path in ("/api/interlinking/runs/", "/api/interlinking/suggestions/"):
        assert alice.get(path).json()["count"] == 0 and bob.get(path).json()["count"] == 1, path
    for path in ("overview", "pages", "graph"):
        assert alice.get(f"/api/interlinking/{path}/?site={site.pk}").status_code == 404, path
    assert alice.get(f"/api/interlinking/page-links/?site={site.pk}&path=/").status_code == 404
    assert alice.post("/api/interlinking/runs/", {"site": site.pk, "kind": "analyze"},
                      format="json").status_code == 404  # fmt: skip
    assert alice.post("/api/interlinking/suggestions/bulk/", {"ids": [links["suggestion"].pk], "action": "reject"},
                      format="json").json()["changed"] == 0  # fmt: skip
    assert alice.post("/api/interlinking/suggestions/bulk/", {"ids": [links["suggestion"].pk], "action": "delete"},
                      format="json").json()["changed"] == 0  # fmt: skip
    links["suggestion"].refresh_from_db()
    assert links["suggestion"].status == "proposed"
    r = alice.post("/api/indexing/check/", {"ids": [site.pk]}, format="json")
    assert r.status_code == 200 and r.json()["queued"] == [] and r.json()["skipped"] == [], "Bob's site: not hers"
    lp = world["lp"]["placements"]
    for action in ("delete", "prepare"):
        r = alice.post("/api/link-placement/placements/bulk/", {"ids": [lp.pk], "action": action}, format="json")
        assert r.status_code == 200 and r.json()["done"] == [] and r.json()["skipped"] == [], action
    lp.refresh_from_db()
    assert lp.status == "draft"
    Site.objects.filter(pk=site.pk).update(status=Site.Status.LIVE)  # Publishing lists live sites only
    assert alice.get("/api/publishing/").json()["count"] == 0 and bob.get("/api/publishing/").json()["count"] == 1
    assert alice.get("/api/jobs/summary/").json()["total"] == 0 and bob.get("/api/jobs/summary/").json()["total"] >= 1
    # Traffic: Bob's site counted for him alone
    from django.utils import timezone

    from apps.traffic.models import TrafficDay

    Site.objects.filter(pk=site.pk).update(current_release="r1", server=world["server"])
    TrafficDay.objects.create(site=site, day=timezone.localdate(), pageviews=7)
    assert alice.get("/api/traffic/").json()["now"]["pageviews"] == 0
    assert bob.get("/api/traffic/").json()["now"]["pageviews"] == 7
    assert alice.get("/api/traffic/sites/").json()["count"] == 0 and bob.get("/api/traffic/sites/").json()["count"] == 1
    for path in ("/api/domains/export/", "/api/jobs/export/"):  # CSV: the same rows as the list, no more
        alice_csv, bob_csv = (b"".join(c.get(path).streaming_content).decode().splitlines() for c in (alice, bob))
        assert len(alice_csv) == 1 and len(bob_csv) >= 2, path

    # AI Generator: Bob's specs are invisible and untouchable in lists and group actions
    assert alice.get("/api/ai-generator/sites/").json() == [] and len(bob.get("/api/ai-generator/sites/").json()) == 1
    assert alice.get("/api/ai-generator/sites/?page=1").json()["count"] == 0
    assert bob.get("/api/ai-generator/sites/?page=1").json()["count"] == 1
    r = alice.post(
        "/api/ai-generator/bulk/start/",
        {"site_ids": [site.pk], "dry_run": False, "idempotency_key": "x"},
        format="json",
    ).json()
    assert r["started"] == [] and r["without_spec"] == [site.pk]
    r = alice.post(
        "/api/ai-generator/bulk/import/",
        {"csv": f"domain,brand_name,topic\n{domain.name},X,Y\n", "dry_run": False},
        format="json",
    ).json()
    assert r["applied"] == 0 and r["errors"][0]["errors"]["domain"] == "No such site of yours"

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
        "max_sites_per_subnet24", "max_sites_per_asn", "max_sites_per_provider", "max_sites_per_dns_account",
        "failover_after_hours", "updated_at"}  # fmt: skip
    assert all(set(r) <= {"id", "name", "api_type"} for r in alice.get("/api/meta/").json()["registrars"])
    assert all(set(u) == {"id", "username"} for u in alice.get("/api/users/directory/").json())


def test_a_shared_server_down_names_no_one_elses_domains(world, monkeypatch):
    """Alice and Bob each have a site on one server that goes down: both are told, neither sees the other's domain."""
    from apps.monitoring import tasks
    from apps.notifications import dispatch
    from apps.notifications.models import Notification, NotificationEvent

    r = client(world["alice"]).post("/api/sites/", {"new_domain": "alices.test", "registrar": world["registrar"].pk,
                                                    "kind": "wayback"}, format="json")  # fmt: skip
    Site.objects.filter(pk__in=[r.json()["id"], world["site"].pk]).update(server=world["server"], status="live")
    monkeypatch.setattr(tasks, "_probe", lambda site, cert: {"ok": False, "problems": ["timeout"], "checked_at": "x"})
    tasks._check_all_sites()
    for event in NotificationEvent.objects.all():
        dispatch.dispatch(event.pk)
    told = Notification.objects.filter(recipient=world["alice"], event__event_type="monitoring.server_down")
    assert told.count() == 1
    event = told.get().event
    assert "bobs.test" not in f"{event.title} {event.message} {event.metadata}", "the count, not the names"
    alerts = client(world["alice"]).get("/api/monitoring/").json()["alerts"]
    assert [a["affected"] for a in alerts] == [["alices.test"]], "Monitoring lists her own"


def test_the_project_alone_decides_not_who_added_the_domain(world):
    """Bob's domain moved to Alice's project is hers to see, not his any more; an operator cannot take a domain out
    of every project (only admins would see it)."""
    alice, bob = client(world["alice"]), client(world["bob"])
    site, domain = world["site"], world["domain"]
    hers = Project.objects.create(name="Alice's", owner=world["alice"])
    assert bob.patch(f"/api/domains/{domain.pk}/", {"project": None}, format="json").status_code == 400
    Domain.objects.filter(pk=domain.pk).update(project=hers)  # an admin moved it
    assert bob.get(f"/api/sites/{site.pk}/").status_code == 404 and bob.get("/api/domains/").json()["count"] == 0
    assert alice.get(f"/api/sites/{site.pk}/").status_code == 200
    from apps.notifications.targets import audience_of_domains

    domain.refresh_from_db()
    assert set(audience_of_domains([domain]).values_list("username", flat=True)) == {"alice"}


def test_a_project_changes_hands_and_domains_move_between_projects(world):
    """Transfer: the new owner has it all, the previous one keeps access only if asked. Move: into one's own or a
    shared project, out of a project only by its owner."""
    alice, bob = client(world["alice"]), client(world["bob"])
    site, domain, project = world["site"], world["domain"], world["project"]
    assert alice.post(f"/api/projects/{project.pk}/transfer/", {"user": world["alice"].pk},
                      format="json").status_code == 404, "not hers to give"  # fmt: skip
    body = {"user": world["alice"].pk, "keep_access": True}
    r = bob.post(f"/api/projects/{project.pk}/transfer/", body, format="json")
    assert r.status_code == 200 and r.json()["owner"] == world["alice"].pk
    assert [m["username"] for m in r.json()["members"]] == ["bob"], "Bob stays, as a member"
    assert {c.get(f"/api/sites/{site.pk}/").status_code for c in (alice, bob)} == {200}
    assert bob.post(f"/api/projects/{project.pk}/transfer/", {"user": world["bob"].pk},
                    format="json").status_code == 403, "a member cannot take it back"  # fmt: skip

    bobs = Project.objects.create(name="Bob's new", owner=world["bob"])
    r = bob.post("/api/domains/move/", {"ids": [domain.pk], "project": bobs.pk}, format="json").json()
    assert r == {"moved": 0, "refused": [domain.name]}, "a member does not take a domain out of Alice's project"
    r = alice.post("/api/domains/move/", {"ids": [domain.pk], "project": bobs.pk}, format="json")
    assert r.status_code == 400, "not into a project she cannot see"
    hers = Project.objects.create(name="Alice's", owner=world["alice"])
    r = alice.post("/api/domains/move/", {"ids": [domain.pk], "project": hers.pk}, format="json").json()
    assert r == {"moved": 1, "refused": []}
    assert bob.get(f"/api/sites/{site.pk}/").status_code == 404, "out of the shared project: out of Bob's sight"

    r = alice.post(f"/api/projects/{project.pk}/transfer/", {"user": world["bob"].pk}, format="json")
    assert r.status_code == 200 and r.json()["members"] == [], "without keep_access she leaves it"
