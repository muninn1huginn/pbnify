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
        if data.get("rights_status") == WaybackSnapshotPlan.Rights.VERIFIED:
            if not data.get("rights_basis") or not (data.get("rights_evidence") or "").strip():
                raise ValidationError("Для підтвердження прав вкажіть підставу і докази (договір, лист, ліцензію).")
        if data.get("timestamp_set_manually") and len(data.get("target_timestamp") or "") < 8:
            raise ValidationError("Ручна дата: щонайменше YYYYMMDD")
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
    list_display = ("site", "target_timestamp", "url_count", "rights_status", "review_status", "score")
    list_filter = ("rights_status", "review_status")
    search_fields = ("site__domain__name", "source_host")
    readonly_fields = ("approved_by", "approved_at", "selection_report", "cdx_stats", "quality_report", "url_count",
                       "output_dir")  # fmt: skip
    actions = ["analyze", "restore", "approve_quality"]

    @admin.display(description="Скор")
    def score(self, obj):
        return (obj.quality_report.get("summary") or {}).get("score")

    def save_model(self, request, obj, form, change):
        verified = obj.rights_status == WaybackSnapshotPlan.Rights.VERIFIED
        if verified and ("rights_status" in form.changed_data or "rights_basis" in form.changed_data):
            super().save_model(request, obj, form, change)
            obj.verify_rights(request.user, obj.rights_basis, obj.rights_evidence)  # records who/when + audit
            return
        if not verified:
            obj.approved_by, obj.approved_at = None, None
        super().save_model(request, obj, form, change)

    @admin.action(description="Аналіз метаданих (CDX + вибір знімка) — без викачки")
    def analyze(self, request, queryset):
        for plan in queryset:
            enqueue_job(create_job("wayback_analyze", plan.site, user=request.user), queue="wayback")
        self.message_user(request, "Аналіз поставлено в чергу", messages.SUCCESS)

    @admin.action(description="Відновити (потрібні підтверджені права)")
    def restore(self, request, queryset):
        n = 0
        for plan in queryset:
            if not plan.rights_ok:
                self.message_user(request, f"{plan.site}: права не підтверджено", messages.ERROR)
                continue
            enqueue_job(create_job("wayback_restore", plan.site, user=request.user), queue="wayback")
            n += 1
        self.message_user(request, f"Відновлення поставлено в чергу: {n}", messages.SUCCESS)

    @admin.action(description="Схвалити якість вручну (після перегляду прев'ю)")
    def approve_quality(self, request, queryset):
        n = queryset.exclude(output_dir="").update(review_status=WaybackSnapshotPlan.Review.APPROVED)
        self.message_user(request, f"Схвалено: {n}. Повторіть крок quality у задачі.", messages.SUCCESS)
