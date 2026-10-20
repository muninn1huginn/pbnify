from django.contrib import admin, messages

from .jobs import reset_step
from .models import ApiQuota, AuditLog, Job, JobStep
from .tasks import enqueue_job


@admin.register(AuditLog)
class AuditLogAdmin(admin.ModelAdmin):
    list_display = ("created_at", "kind", "object_repr", "amount", "currency", "actor_label")
    list_filter = ("kind", "currency")
    search_fields = ("object_repr", "reason")
    date_hierarchy = "created_at"

    def has_change_permission(self, request, obj=None):
        return False

    def has_delete_permission(self, request, obj=None):
        return False

    def has_add_permission(self, request):
        return False


class JobStepInline(admin.TabularInline):
    model = JobStep
    extra = 0
    can_delete = False
    fields = ("order", "name", "status", "attempts", "started_at", "finished_at", "output", "error")
    readonly_fields = fields


@admin.register(Job)
class JobAdmin(admin.ModelAdmin):
    list_display = ("id", "job_type", "object_repr", "status", "created_at", "finished_at", "short_error")
    list_filter = ("status", "job_type")
    search_fields = ("object_repr",)
    readonly_fields = (
        "job_type",
        "content_type",
        "object_id",
        "object_repr",
        "status",
        "params",
        "error",
        "log",
        "started_by",
        "finished_at",
    )
    inlines = [JobStepInline]
    actions = ["retry_failed_step"]
    list_per_page = 100

    @admin.display(description="Помилка")
    def short_error(self, obj):
        return obj.error[:120]

    @admin.action(description="Повторити крок, що впав, і продовжити")
    def retry_failed_step(self, request, queryset):
        n = 0
        for job in queryset.filter(status__in=[Job.Status.FAILED, Job.Status.WAITING]):
            reset_step(job)
            enqueue_job(job)
            n += 1
        self.message_user(request, f"Перезапущено задач: {n}", messages.SUCCESS)


admin.site.register(ApiQuota)
