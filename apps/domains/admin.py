from decimal import Decimal

from django.contrib import admin, messages

from apps.pipeline.launch import approve_purchase

from .models import Domain, DomainCheck, Registrar


@admin.register(Registrar)
class RegistrarAdmin(admin.ModelAdmin):
    list_display = ("name", "api_type", "balance", "is_active", "paid_operations_enabled")


class DomainCheckInline(admin.TabularInline):
    model = DomainCheck
    extra = 0
    readonly_fields = ("check_type", "result", "created_at")


@admin.register(Domain)
class DomainAdmin(admin.ModelAdmin):
    list_display = ("name", "status", "source", "registrar", "expires_at", "auto_renew", "score", "dns_provider")
    list_filter = ("status", "source", "registrar", "dns_provider", "auto_renew")
    search_fields = ("name",)
    readonly_fields = ("purchase_approved_by", "purchase_approved_at", "dns_zone_id", "nameservers")
    inlines = [DomainCheckInline]
    actions = ["approve_purchase_action"]
    list_per_page = 200

    @admin.action(description="Підтвердити купівлю (максимальна ціна = ціна з поля або 15 USD)")
    def approve_purchase_action(self, request, queryset):
        n = 0
        for domain in queryset.filter(status__in=[Domain.Status.CANDIDATE, Domain.Status.CHECKED]):
            approve_purchase(domain, request.user, domain.purchase_price or Decimal("15"))
            n += 1
        self.message_user(request, f"Підтверджено до купівлі: {n}", messages.SUCCESS)
