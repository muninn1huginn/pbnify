from django.urls import include, path
from rest_framework.routers import DefaultRouter

from . import (
    accounts,
    aigen,
    costs,
    crawler_library,
    crawlers,
    files,
    link_placement,
    monitoring,
    notifications,
    providers,
    seo,
    views,
)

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
router.register("crawler/network-rules", crawlers.NetworkRuleViewSet, basename="crawler-network-rule")
router.register("crawler/rollouts", crawlers.RolloutViewSet, basename="crawler-rollout")
router.register("crawler/experiments", crawlers.ExperimentViewSet, basename="crawler-experiment")
router.register("crawler/sources", crawler_library.SourceViewSet, basename="crawler-source")
router.register("crawler/templates", crawler_library.TemplateViewSet, basename="crawler-template")
router.register("link-placement/acceptors", link_placement.AcceptorViewSet, basename="lp-acceptor")
router.register("link-placement/plans", link_placement.PlanViewSet, basename="lp-plan")
router.register("link-placement/placements", link_placement.PlacementViewSet, basename="lp-placement")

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
    path("settings/dataforseo/", seo.dataforseo_settings),
    path("settings/dataforseo/check/", seo.dataforseo_check),
    path("meta/", views.meta),
    path("dashboard/", views.dashboard),
    path("monitoring/", monitoring.monitoring),
    path("monitoring/sites/", monitoring.monitoring_sites),
    path("monitoring/sites/export/", monitoring.monitoring_sites_export),
    path("costs/", costs.costs),
    path("costs/budgets/<str:bucket>/", costs.budget),
    path("costs/sync/", costs.sync),
    path("costs/servers/", costs.servers),
    path("costs/domains/", costs.domains),
    path("costs/usage/", costs.usage),
    path("monitoring/alerts/<int:pk>/resolve/", monitoring.resolve_alert),
    path("notifications/", notifications.notifications),
    path("notifications/meta/", notifications.meta),
    path("notifications/unread-count/", notifications.unread_count),
    path("notifications/read/", notifications.mark_read),
    path("notifications/<int:pk>/acknowledge/", notifications.acknowledge),
    path("notifications/preferences/", notifications.preferences),
    path("notifications/telegram/link/", notifications.telegram_link_view),
    path("notifications/telegram/link/check/", notifications.telegram_link_check),
    path("notifications/test/", notifications.send_test),
    path("notifications/deliveries/", notifications.deliveries),
    path("notifications/deliveries/resend/", notifications.resend_deliveries),
    path("notifications/channels/", notifications.channels),
    path("notifications/channels/<str:channel>/", notifications.channels),
    path("notifications/channels/<str:channel>/check/", notifications.channel_check),
    path("notifications/settings/", notifications.center_settings),
    path("providers/", providers.providers),
    path("providers/<str:kind>/<int:pk>/", providers.provider_detail),
    path("providers/<str:kind>/<int:pk>/check/", providers.provider_check),
    path("crawler/", crawlers.overview),
    path("crawler/apply/", crawlers.apply),
    path("crawler/changes/", crawlers.changes),
    path("crawler/simulate/", crawler_library.simulate),
    path("crawler/sites/", crawlers.sites),
    path("crawler/overrides/bulk/", crawlers.bulk_overrides),
    path("link-placement/meta/", link_placement.meta),
    path("link-placement/donors/", link_placement.donor_sites),
    path("link-placement/page-check/", link_placement.check_page),
    path("link-placement/jobs/", link_placement.jobs),
    path("link-placement/settings/", link_placement.module_settings),
    path("ai-generator/meta/", aigen.meta),
    path("ai-generator/sites/", aigen.site_ai_summary),
    path("ai-generator/sites/<int:site_id>/spec/", aigen.site_spec),
    path("ai-generator/sites/<int:site_id>/estimate/", aigen.site_estimate),
    path("ai-generator/sites/<int:site_id>/runs/", aigen.site_runs),
    path("ai-generator/runs/<int:pk>/", aigen.run_detail),
    path("ai-generator/runs/<int:pk>/blueprint/", aigen.run_blueprint),
    path("ai-generator/runs/<int:pk>/usage/", aigen.run_usage),
    path("ai-generator/runs/<int:pk>/pause/", aigen.run_action, {"action": "pause"}),
    path("ai-generator/runs/<int:pk>/resume/", aigen.run_action, {"action": "resume"}),
    path("ai-generator/runs/<int:pk>/cancel/", aigen.run_action, {"action": "cancel"}),
    path("ai-generator/runs/<int:pk>/continue/", aigen.run_action, {"action": "continue"}),
    path("ai-generator/runs/<int:pk>/build-preview/", aigen.run_action, {"action": "build-preview"}),
    path("ai-generator/runs/<int:pk>/redesign/", aigen.run_action, {"action": "redesign"}),
    path("ai-generator/runs/<int:pk>/deploy/", aigen.run_action, {"action": "deploy"}),
    path("ai-generator/runs/<int:pk>/approve-pages/", aigen.run_action, {"action": "approve-pages"}),
    path("ai-generator/pages/<int:pk>/", aigen.page_detail),
    path("ai-generator/pages/<int:pk>/regenerate/", aigen.page_action, {"action": "regenerate"}),
    path("ai-generator/pages/<int:pk>/approve/", aigen.page_action, {"action": "approve"}),
    path("ai-generator/pages/<int:pk>/reject/", aigen.page_action, {"action": "reject"}),
    path("ai-generator/pages/<int:pk>/seo/", seo.page_seo),
    path("ai-generator/pages/<int:pk>/seo/analyze/", seo.page_seo_start, {"stage": "serp"}),
    path("ai-generator/pages/<int:pk>/seo/competitors/", seo.page_seo_start, {"stage": "pages"}),
    path("ai-generator/pages/<int:pk>/seo/structure/", seo.page_seo_start, {"stage": "structure"}),
    path("ai-generator/keywords/parse/", seo.parse_keywords),
    path("ai-generator/seo/locations/", seo.locations),
    path("ai-generator/sites/<int:site_id>/research/", seo.site_research),
    path("ai-generator/sites/<int:site_id>/research/analyze/", seo.site_research_start, {"stage": "serp"}),
    path("ai-generator/sites/<int:site_id>/research/competitors/", seo.site_research_start, {"stage": "pages"}),
    path("ai-generator/releases/<int:pk>/", aigen.release_detail),
    path("ai-generator/releases/<int:pk>/approve/", aigen.release_approve),
    path("ai-generator/sites/<int:site_id>/media/", aigen.site_media),
    path("ai-generator/sites/<int:site_id>/media/stock/", aigen.media_stock),
    path("ai-generator/sites/<int:site_id>/media/generate/", aigen.media_generate),
    path("ai-generator/media/<int:pk>/", aigen.media_detail),
    path("ai-generator/media/<int:pk>/file/", aigen.media_file),
    path("ai-generator/media/<int:pk>/approve/", aigen.media_review, {"decision": "approve"}),
    path("ai-generator/media/<int:pk>/reject/", aigen.media_review, {"decision": "reject"}),
    path("ai-generator/bulk/import/", aigen.bulk_import),
    path("ai-generator/bulk/start/", aigen.bulk_start),
    path("ai-generator/prompts/", aigen.prompts),
    path("ai-generator/prompts/<int:pk>/", aigen.prompt_save),
    path("", include(router.urls)),
]
