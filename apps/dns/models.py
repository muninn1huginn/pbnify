from django.db import models

from apps.core.crypto import EncryptedJSONField
from apps.core.models import TimeStamped


class DnsProvider(TimeStamped):
    class ApiType(models.TextChoices):
        FAKE = "fake", "Fake (local development)"
        CLOUDFLARE = "cloudflare", "Cloudflare"
        REGISTRAR = "registrar", "Registrar DNS"

    name = models.CharField(max_length=100, unique=True)
    api_type = models.CharField(max_length=32, choices=ApiType.choices)
    credentials = EncryptedJSONField(blank=True)
    is_active = models.BooleanField(default=True)
    last_check = models.JSONField(default=dict, blank=True, help_text="Result of the last credential check")
    max_zones = models.PositiveIntegerField(null=True, blank=True, help_text="Zone quota (empty = unlimited)")

    def __str__(self):
        return self.name

    @property
    def is_fake(self):
        return self.api_type == self.ApiType.FAKE

    def adapter(self):
        from .adapters import get_dns_adapter

        return get_dns_adapter(self)


class DnsRecord(TimeStamped):
    domain = models.ForeignKey("domains.Domain", related_name="dns_records", on_delete=models.CASCADE)
    record_type = models.CharField(max_length=8)
    name = models.CharField(max_length=253)
    content = models.CharField(max_length=512)
    ttl = models.PositiveIntegerField(default=300)
    provider_record_id = models.CharField(max_length=128, blank=True)

    class Meta:
        constraints = [models.UniqueConstraint(fields=["domain", "record_type", "name"], name="uniq_dns_record")]

    def __str__(self):
        return f"{self.name} {self.record_type} {self.content}"
