from django.urls import include, path
from rest_framework.routers import DefaultRouter

from . import accounts, costs, crawler_library, crawlers, files, monitoring, providers, views

router = DefaultRouter(trailing_slash=True)
router.register("domains", views.DomainViewSet, basename="domain")
router.register("sites", views.SiteViewSet, basename="site")
router.register("jobs", views.JobViewSet, basename="job")
router.register("servers", views.ServerViewSet, basename="server")
router.register(r"servers/(?P<server_pk>\d+)/files", files.ServerFilesViewSet, basename="server-files")
router.register("projects", accounts.ProjectViewSet, basename="project")
router.register("users", accounts.UserViewSet, basename="user")
router.register("invites", accounts.InviteViewSet, basename="invite")
router.register("crawler/rules", crawlers.RuleViewSet, basename="crawler-rule")
router.register("crawler/rollouts", crawlers.RolloutViewSet, basename="crawler-rollout")
router.register("crawler/experiments", crawlers.ExperimentViewSet, basename="crawler-experiment")
router.register("crawler/sources", crawler_library.SourceViewSet, basename="crawler-source")
router.register("crawler/templates", crawler_library.TemplateViewSet, basename="crawler-template")

urlpatterns = [
    path("auth/me/", views.me),
    path("auth/login/", views.login_view),
    path("auth/logout/", views.logout_view),
    path("auth/2fa/setup/", views.twofactor_setup),
    path("auth/2fa/confirm/", views.twofactor_confirm),
    path("auth/2fa/disable/", views.twofactor_disable),
    path("auth/invite/<str:token>/", accounts.accept_invite),
    path("settings/claude/", accounts.claude_settings),
    path("settings/claude/check/", accounts.claude_check),
    path("meta/", views.meta),
    path("dashboard/", views.dashboard),
    path("monitoring/", monitoring.monitoring),
    path("costs/", costs.costs),
    path("costs/budgets/<str:bucket>/", costs.budget),
    path("costs/sync/", costs.sync),
    path("costs/servers/", costs.servers),
    path("costs/domains/", costs.domains),
    path("monitoring/alerts/<int:pk>/resolve/", monitoring.resolve_alert),
    path("providers/", providers.providers),
    path("providers/<str:kind>/<int:pk>/", providers.provider_detail),
    path("providers/<str:kind>/<int:pk>/check/", providers.provider_check),
    path("crawler/", crawlers.overview),
    path("crawler/apply/", crawlers.apply),
    path("crawler/changes/", crawlers.changes),
    path("crawler/simulate/", crawler_library.simulate),
    path("crawler/sites/", crawlers.sites),
    path("crawler/overrides/bulk/", crawlers.bulk_overrides),
    path("", include(router.urls)),
]
