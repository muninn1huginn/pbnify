from django import forms
from django.contrib import admin, messages
from django.core.exceptions import ValidationError

from apps.core.jobs import create_job
from apps.core.tasks import enqueue_job

from .models import WaybackFile, WaybackSnapshotPlan


class PlanForm(forms.ModelForm):
    class Meta:
        model = WaybackSnapshotPlan
        fields = "__all__"

    def clean(self):
        data = super().clean()
        if data.get("timestamp_set_manually") and len(data.get("target_timestamp") or "") < 8:
            raise ValidationError("Manual date: at least YYYYMMDD")
        return data


class FileInline(admin.TabularInline):
    model = WaybackFile
    extra = 0
    can_delete = False
    fields = ("file_id", "timestamp", "mimetype", "origin", "status", "attempts", "error")
    readonly_fields = fields
    show_change_link = False

    def get_queryset(self, request):
        return super().get_queryset(request).exclude(status=WaybackFile.Status.SAVED)


@admin.register(WaybackSnapshotPlan)
class PlanAdmin(admin.ModelAdmin):
    form = PlanForm
    list_display = ("site", "target_timestamp", "url_count", "review_status", "score", "progress_text")
    list_filter = ("review_status",)
    search_fields = ("site__domain__name", "source_host")
    readonly_fields = (
        "progress", "selection_report", "cdx_stats", "quality_report", "url_count",
        "output_dir",
    )  # fmt: skip
    actions = ["analyze", "restore", "approve_quality"]

    @admin.display(description="Progress")
    def progress_text(self, obj):
        p = obj.progress or {}
        if not p:
            return "—"
        text = p.get("label") or p.get("phase", "")
        if p.get("phase") == "download" and p.get("files_total"):
            text += f": {p.get('files_done', 0)}/{p['files_total']}"
            if p.get("rate_per_min"):
                text += f", {p['rate_per_min']:.0f}/min"
            if p.get("eta_min") is not None:
                text += f", ~{p['eta_min']:.0f} min left"
        elif p.get("captures"):
            text += f": {p['captures']} captures"
        return text

    @admin.display(description="Score")
    def score(self, obj):
        return (obj.quality_report.get("summary") or {}).get("score")

    @admin.action(description="Metadata analysis (CDX + snapshot choice) — no download")
    def analyze(self, request, queryset):
        for plan in queryset:
            enqueue_job(create_job("wayback_analyze", plan.site, user=request.user), queue="wayback")
        self.message_user(request, "Analysis queued", messages.SUCCESS)

    @admin.action(description="Restore (download, clean up, score)")
    def restore(self, request, queryset):
        for plan in queryset:
            enqueue_job(create_job("wayback_restore", plan.site, user=request.user), queue="wayback")
        self.message_user(request, f"Restores queued: {queryset.count()}", messages.SUCCESS)

    @admin.action(description="Approve quality manually (after reviewing the preview)")
    def approve_quality(self, request, queryset):
        n = queryset.exclude(output_dir="").update(review_status=WaybackSnapshotPlan.Review.APPROVED)
        self.message_user(request, f"Approved: {n}. Retry the quality step in the job.", messages.SUCCESS)
