from django.urls import include, path
from rest_framework.routers import DefaultRouter

from . import providers, views

router = DefaultRouter(trailing_slash=True)
router.register("domains", views.DomainViewSet, basename="domain")
router.register("sites", views.SiteViewSet, basename="site")
router.register("jobs", views.JobViewSet, basename="job")
router.register("servers", views.ServerViewSet, basename="server")

urlpatterns = [
    path("auth/me/", views.me),
    path("auth/login/", views.login_view),
    path("auth/logout/", views.logout_view),
    path("auth/2fa/setup/", views.twofactor_setup),
    path("auth/2fa/confirm/", views.twofactor_confirm),
    path("auth/2fa/disable/", views.twofactor_disable),
    path("meta/", views.meta),
    path("dashboard/", views.dashboard),
    path("providers/", providers.providers),
    path("providers/<str:kind>/<int:pk>/", providers.provider_detail),
    path("providers/<str:kind>/<int:pk>/check/", providers.provider_check),
    path("", include(router.urls)),
]
