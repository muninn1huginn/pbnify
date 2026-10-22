from django.contrib import admin

from .models import (
    CrawlerRule,
    Experiment,
    ExperimentAssignment,
    ExperimentVariant,
    NetworkRule,
    Rollout,
    SiteAccessState,
    SiteCrawlerOverride,
    SiteNetworkOverride,
)


@admin.register(CrawlerRule)
class CrawlerRuleAdmin(admin.ModelAdmin):
    list_display = ("name", "category", "pattern", "match", "action", "enabled")
    list_filter = ("category", "action", "enabled")
    search_fields = ("name", "pattern")


@admin.register(SiteCrawlerOverride)
class SiteCrawlerOverrideAdmin(admin.ModelAdmin):
    list_display = ("site", "rule", "action")
    list_filter = ("action",)


@admin.register(NetworkRule)
class NetworkRuleAdmin(admin.ModelAdmin):
    list_display = ("name", "group", "action", "enabled")
    list_filter = ("action", "enabled")
    search_fields = ("name", "group")


@admin.register(SiteNetworkOverride)
class SiteNetworkOverrideAdmin(admin.ModelAdmin):
    list_display = ("site", "rule", "action")
    list_filter = ("action",)


class VariantInline(admin.TabularInline):
    model = ExperimentVariant
    extra = 0


@admin.register(Experiment)
class ExperimentAdmin(admin.ModelAdmin):
    list_display = ("name", "status", "started_at", "stopped_at")
    list_filter = ("status",)
    inlines = [VariantInline]
    filter_horizontal = ("rules", "sites")


@admin.register(ExperimentAssignment)
class ExperimentAssignmentAdmin(admin.ModelAdmin):
    list_display = ("experiment", "site", "variant", "bucket", "assigned_at")
    list_filter = ("experiment",)
    readonly_fields = ("experiment", "site", "variant", "bucket", "assigned_at")


@admin.register(Rollout)
class RolloutAdmin(admin.ModelAdmin):
    list_display = ("pk", "reason", "status", "created_at", "finished_at")
    list_filter = ("status",)
    readonly_fields = ("results",)


@admin.register(SiteAccessState)
class SiteAccessStateAdmin(admin.ModelAdmin):
    list_display = ("site", "applied_at", "applied_hash")
    readonly_fields = ("applied_config", "previous_config", "last_result")
