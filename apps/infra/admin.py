from django.contrib import admin

from .models import HostingProvider, Server


@admin.register(HostingProvider)
class HostingProviderAdmin(admin.ModelAdmin):
    list_display = (
        "name",
        "api_type",
        "default_capacity",
        "monthly_cost",
        "auto_provision",
        "paid_operations_enabled",
        "is_active",
    )


@admin.register(Server)
class ServerAdmin(admin.ModelAdmin):
    list_display = ("name", "provider", "ipv4", "region", "asn", "status", "site_count", "capacity", "monthly_cost")
    list_filter = ("status", "provider", "region", "asn")
    search_fields = ("name", "ipv4")
    list_per_page = 200

    def get_queryset(self, request):
        return super().get_queryset(request).with_load()

    @admin.display(description="Сайтів", ordering="site_count")
    def site_count(self, obj):
        return obj.site_count
