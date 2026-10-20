from django.contrib import admin

from .models import EditorialDestination, EditorialLink

admin.site.register(EditorialDestination, list_display=("url", "relationship", "is_active"), search_fields=("url",))
admin.site.register(EditorialLink, list_display=("article", "destination", "rel", "last_status", "last_checked_at"))
