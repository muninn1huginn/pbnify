from django.contrib import admin

from .models import Acceptor, AnchorPlan, LinkPlacementSettings, Placement, PlacementRevision, PlacementVerification


@admin.register(Acceptor)
class AcceptorAdmin(admin.ModelAdmin):
    list_display = ("name", "target_url", "domain", "topic", "status", "updated_at")
    list_filter = ("status",)
    search_fields = ("name", "target_url", "topic")
    filter_horizontal = ("allowed_users",)


class PlacementInline(admin.TabularInline):
    model = Placement
    fields = ("acceptor", "donor_site", "anchor_text", "placement_type", "status", "in_site")
    readonly_fields = fields
    extra = 0
    can_delete = False


@admin.register(AnchorPlan)
class AnchorPlanAdmin(admin.ModelAdmin):
    list_display = ("name", "status", "created_by", "created_at")
    inlines = [PlacementInline]


@admin.register(Placement)
class PlacementAdmin(admin.ModelAdmin):
    """Read-mostly: the workflow (approve, deploy, rollback) runs through the console, which audits it."""

    list_display = (
        "pk",
        "donor_site",
        "acceptor",
        "anchor_text",
        "placement_type",
        "status",
        "in_site",
        "published_at",
    )
    list_filter = ("status", "placement_type", "in_site")
    search_fields = ("anchor_text", "donor_site__domain__name", "acceptor__name")
    readonly_fields = [f.name for f in Placement._meta.fields]


@admin.register(PlacementRevision)
class PlacementRevisionAdmin(admin.ModelAdmin):
    list_display = ("placement", "number", "author_kind", "model", "created_at")
    readonly_fields = [f.name for f in PlacementRevision._meta.fields]


@admin.register(PlacementVerification)
class PlacementVerificationAdmin(admin.ModelAdmin):
    list_display = ("placement", "ok", "http_status", "anchor_found", "release", "checked_at")
    readonly_fields = [f.name for f in PlacementVerification._meta.fields]


admin.site.register(LinkPlacementSettings)
