from django.contrib import admin, messages
from django.utils import timezone

from apps.core.jobs import create_job
from apps.core.tasks import enqueue_job
from apps.deploy.services import rollback
from apps.pipeline.services import launch_sites

from .models import Article, BrandProfile, ContentPlan, Site, SiteCategory, Template


class BrandInline(admin.StackedInline):
    model = BrandProfile
    extra = 0


class CategoryInline(admin.TabularInline):
    model = SiteCategory
    extra = 0


@admin.register(Site)
class SiteAdmin(admin.ModelAdmin):
    list_display = ("domain", "kind", "status", "server", "locale", "template", "current_release", "went_live_at")
    list_filter = ("status", "kind", "locale", "template", "server__provider")
    search_fields = ("domain__name",)
    readonly_fields = ("current_release", "previous_release", "remote_path", "last_health", "went_live_at")
    inlines = [BrandInline, CategoryInline]
    actions = ["launch", "redeploy", "rollback_action"]
    list_select_related = ("domain", "server", "template")
    list_per_page = 200

    @admin.action(description="Launch (purchase → DNS → server → build → deploy → health check)")
    def launch(self, request, queryset):
        jobs = launch_sites(queryset.select_related("domain"), user=request.user)
        self.message_user(request, f"Jobs created/resumed: {len(jobs)}", messages.SUCCESS)

    @admin.action(description="Rebuild and redeploy")
    def redeploy(self, request, queryset):
        for site in queryset.exclude(server=None):
            enqueue_job(create_job("redeploy_site", site, user=request.user), queue="deploy")
        self.message_user(request, "Redeploy queued", messages.SUCCESS)

    @admin.action(description="Roll back to the previous release")
    def rollback_action(self, request, queryset):
        for site in queryset.exclude(server=None):
            try:
                self.message_user(request, f"{site}: rolled back to {rollback(site)}", messages.SUCCESS)
            except Exception as exc:  # noqa: BLE001
                self.message_user(request, f"{site}: {exc}", messages.ERROR)


@admin.register(BrandProfile)
class BrandProfileAdmin(admin.ModelAdmin):
    list_display = ("brand_name", "site", "cosmetic_niche", "market", "locale", "approval_status")
    list_filter = ("cosmetic_niche", "market", "locale", "approval_status")
    search_fields = ("brand_name", "site__domain__name")
    readonly_fields = ("approved_by", "approved_at")
    actions = ["approve"]

    @admin.action(description="Approve brand profile")
    def approve(self, request, queryset):
        n = queryset.update(
            approval_status=BrandProfile.Approval.APPROVED, approved_by=request.user, approved_at=timezone.now()
        )
        self.message_user(request, f"Approved: {n}", messages.SUCCESS)


@admin.register(Article)
class ArticleAdmin(admin.ModelAdmin):
    list_display = ("title", "site", "category", "status", "published_at")
    list_filter = ("status",)
    search_fields = ("title", "site__domain__name")


admin.site.register(Template, list_display=("name", "engine", "layout", "usage_count", "is_active"))
admin.site.register(ContentPlan, list_display=("site", "approval_status", "generated_at"))
