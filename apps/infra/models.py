from django.db import models
from django.db.models import Count, F, Q

from apps.core.crypto import EncryptedJSONField
from apps.core.models import TimeStamped


class HostingProvider(TimeStamped):
    class ApiType(models.TextChoices):
        FAKE = "fake", "Fake (локальна розробка)"
        HETZNER = "hetzner", "Hetzner Cloud"
        VULTR = "vultr", "Vultr"
        DIGITALOCEAN = "digitalocean", "DigitalOcean"

    name = models.CharField(max_length=100, unique=True)
    api_type = models.CharField(max_length=32, choices=ApiType.choices)
    credentials = EncryptedJSONField(blank=True)
    regions = models.JSONField(default=list, blank=True, help_text='Напр. ["fsn1", "nbg1"]')
    default_plan = models.CharField(max_length=64, blank=True, help_text="Тип/план VPS, напр. cx22")
    default_image = models.CharField(max_length=64, default="debian-12")
    default_capacity = models.PositiveSmallIntegerField(default=6, help_text="Макс. сайтів на сервер")
    monthly_cost = models.DecimalField(max_digits=8, decimal_places=2, default=0)
    is_active = models.BooleanField(default=True)
    auto_provision = models.BooleanField(default=False, help_text="Дозволити автостворення серверів при розміщенні")
    paid_operations_enabled = models.BooleanField(default=False)

    def __str__(self):
        return self.name

    @property
    def is_fake(self):
        return self.api_type == self.ApiType.FAKE

    def adapter(self):
        from .adapters import get_hosting_adapter

        return get_hosting_adapter(self)


class ServerQuerySet(models.QuerySet):
    def with_load(self):
        return self.annotate(site_count=Count("sites", filter=~Q(sites__status="archived")))

    def with_free_capacity(self):
        return self.with_load().filter(status=Server.Status.ACTIVE, site_count__lt=F("capacity"))


class Server(TimeStamped):
    class Status(models.TextChoices):
        CREATING = "creating", "Створюється"
        PROVISIONING = "provisioning", "Налаштовується"
        ACTIVE = "active", "Активний"
        DRAINING = "draining", "Виводиться"
        DELETED = "deleted", "Видалено"
        ERROR = "error", "Помилка"

    provider = models.ForeignKey(HostingProvider, related_name="servers", on_delete=models.PROTECT)
    name = models.CharField(max_length=100, unique=True)
    provider_server_id = models.CharField(max_length=64, blank=True)
    ipv4 = models.GenericIPAddressField(protocol="IPv4", null=True, blank=True)
    ipv6 = models.GenericIPAddressField(protocol="IPv6", null=True, blank=True)
    asn = models.CharField(max_length=16, blank=True, db_index=True)
    subnet24 = models.CharField(max_length=18, blank=True, db_index=True)
    region = models.CharField(max_length=32, blank=True)
    os = models.CharField(max_length=32, blank=True)
    capacity = models.PositiveSmallIntegerField(default=6)
    status = models.CharField(max_length=16, choices=Status.choices, default=Status.CREATING, db_index=True)
    provisioned_at = models.DateTimeField(null=True, blank=True, help_text="Коли застосовано Ansible-роль")
    monthly_cost = models.DecimalField(max_digits=8, decimal_places=2, default=0)
    paid_until = models.DateField(null=True, blank=True)

    objects = ServerQuerySet.as_manager()

    def __str__(self):
        return f"{self.name} ({self.ipv4 or '—'})"

    def save(self, *args, **kwargs):
        if self.ipv4 and not self.subnet24:
            self.subnet24 = ".".join(self.ipv4.split(".")[:3]) + ".0/24"
        super().save(*args, **kwargs)
