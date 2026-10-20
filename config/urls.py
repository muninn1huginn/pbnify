from django.conf import settings
from django.contrib import admin
from django.http import FileResponse, HttpResponseNotFound
from django.urls import include, path, re_path
from django.views.decorators.csrf import ensure_csrf_cookie

from apps.api import preview

admin.site.site_header = "Pbonica — beauty network"
admin.site.site_title = "Pbonica"


@ensure_csrf_cookie
def spa(request, *args, **kwargs):
    """Serve the built React app; client-side routing handles the path."""
    index = settings.FRONTEND_DIST / "index.html"
    if not index.exists():
        return HttpResponseNotFound(
            "Frontend is not built: run `npm run build` in frontend/ (or use the Vite dev server)"
        )
    return FileResponse(index.open("rb"), content_type="text/html")


urlpatterns = [
    path("admin/", admin.site.urls),
    path("api/", include("apps.api.urls")),
    path("preview/sites/<int:site_id>/wayback/", preview.wayback_preview),
    path("preview/sites/<int:site_id>/wayback/<path:path>", preview.wayback_preview),
    path("preview/sites/<int:site_id>/build/", preview.build_preview),
    path("preview/sites/<int:site_id>/build/<path:path>", preview.build_preview),
    re_path(r"^(?!api/|admin/|preview/|static/).*$", spa),
]
