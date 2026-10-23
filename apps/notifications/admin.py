from django.contrib import admin

from .models import (
    Notification,
    NotificationChannelConfig,
    NotificationDelivery,
    NotificationEvent,
    NotificationPreference,
    NotificationSettings,
)


@admin.register(NotificationEvent)
class NotificationEventAdmin(admin.ModelAdmin):
    list_display = ("created_at", "severity", "event_type", "title", "occurrences", "resolved_at", "dispatched_at")
    list_filter = ("severity", "source_module", "is_incident")
    search_fields = ("title", "deduplication_key", "object_repr")
    readonly_fields = [f.name for f in NotificationEvent._meta.fields]


@admin.register(Notification)
class NotificationAdmin(admin.ModelAdmin):
    list_display = ("bumped_at", "recipient", "event", "in_app", "read_at", "acknowledged_at")
    list_filter = ("in_app",)
    raw_id_fields = ("event", "recipient")


@admin.register(NotificationDelivery)
class NotificationDeliveryAdmin(admin.ModelAdmin):
    list_display = ("created_at", "notification", "channel", "purpose", "status", "attempts", "delivered_at")
    list_filter = ("channel", "status", "purpose")
    raw_id_fields = ("notification",)


@admin.register(NotificationPreference)
class NotificationPreferenceAdmin(admin.ModelAdmin):
    list_display = ("user", "event_type", "channel", "enabled", "minimum_severity", "mode")
    list_filter = ("channel", "enabled")


@admin.register(NotificationChannelConfig)
class NotificationChannelConfigAdmin(admin.ModelAdmin):
    list_display = ("channel_type", "enabled", "updated_at")
    exclude = ("encrypted_credentials",)  # secrets are set in the console, write-only


admin.site.register(NotificationSettings)
