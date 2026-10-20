from django.contrib import admin

from .models import Alert, SiteCheck

admin.site.register(
    Alert, list_display=("key", "severity", "opened_at", "resolved_at", "notified"), list_filter=("severity",)
)
admin.site.register(
    SiteCheck, list_display=("site", "checked_at", "ok", "status_code", "response_ms"), list_filter=("ok",)
)
