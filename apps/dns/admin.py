from django.contrib import admin

from .models import DnsProvider, DnsRecord

admin.site.register(DnsProvider, list_display=("name", "api_type", "is_active", "max_zones"))
admin.site.register(DnsRecord, list_display=("name", "record_type", "content", "domain"), search_fields=("name",))
