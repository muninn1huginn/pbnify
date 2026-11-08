from django.conf import settings
from django.contrib import admin
from django.http import FileResponse, HttpResponseNotFound
from django.urls import include, path, re_path
from django.views.decorators.csrf import ensure_csrf_cookie
from django.views.generic import RedirectView

from apps.api import preview

admin.site.site_header = "PBNify"
# Operators are staff (that is what lets them sign in to the app); the Django admin is for admins only.
admin.site.has_permission = lambda request: request.user.is_active and request.user.is_superuser
admin.site.site_title = "PBNify"


@ensure_csrf_cookie
def spa(request, *args, **kwargs):
    """Serve the built React app; client-side routing handles the path."""
    index = settings.FRONTEND_DIST / "index.html"
    if not index.exists():
        return HttpResponseNotFound(
            "Frontend is not built: run `npm run build` in frontend/ (or use the Vite dev server)"
        )
    response = FileResponse(index.open("rb"), content_type="text/html")
    # Asked again every time: a kept index.html names bundles a later deploy no longer has.
    response.headers["Cache-Control"] = "no-cache"
    return response


urlpatterns = [
    # One sign-in for everything: the app's, with the second factor and the lockout; admin has no own form.
    path("admin/login/", RedirectView.as_view(url="/login?next=/admin/", query_string=False)),
    path("admin/", admin.site.urls),
    path("api/", include("apps.api.urls")),
    path("preview/<str:token>/", preview.preview),
    path("preview/<str:token>/<path:path>", preview.preview),
    re_path(r"^(?!api/|admin/|preview/|static/).*$", spa),
]
