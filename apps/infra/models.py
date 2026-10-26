import hashlib
import ipaddress
import re

from django.conf import settings
from django.core.exceptions import ValidationError
from django.core.validators import RegexValidator
from django.db import models
from django.db.models import Count, F, Q

from apps.core.crypto import EncryptedJSONField
from apps.core.models import TimeStamped

# These end up as ssh/rsync arguments and in Ansible's inventory (where "{{ }}" would be templated): plain
# names only, never starting with "-".
SSH_USER_RE = r"^[a-z_][a-z0-9_.-]{0,31}$"
SERVER_NAME_RE = r"^[A-Za-z0-9][A-Za-z0-9._-]{0,99}$"
HOSTNAME_RE = re.compile(
    r"^(?=.{1,253}$)[A-Za-z0-9]([A-Za-z0-9-]*[A-Za-z0-9])?(\.[A-Za-z0-9]([A-Za-z0-9-]*[A-Za-z0-9])?)*$"
)


def validate_ssh_host(value: str) -> None:
    try:
        ipaddress.ip_address(value)
        return
    except ValueError:
        pass
    if not HOSTNAME_RE.match(value or ""):
        raise ValidationError(f"{value!r} is not a host name or IP address")


class HostingProvider(TimeStamped):
    class ApiType(models.TextChoices):
        FAKE = "fake", "Fake (local development)"
        VULTR = "vultr", "Vultr"
        DIGITALOCEAN = "digitalocean", "DigitalOcean"
        MANUAL = "manual", "Own server (no API)"

    name = models.CharField(max_length=100, unique=True)
    api_type = models.CharField(max_length=32, choices=ApiType.choices)
    credentials = EncryptedJSONField(blank=True)
    regions = models.JSONField(default=list, blank=True, help_text='E.g. ["fsn1", "nbg1"]')
    default_plan = models.CharField(max_length=64, blank=True, help_text="VPS type/plan, e.g. cx22")
    default_image = models.CharField(max_length=64, default="debian-12")
    default_capacity = models.PositiveSmallIntegerField(
        default=25, help_text="Max sites per server (static sites: a 1 vCPU / 1 GB VPS serves 20–30 easily)"
    )
    monthly_cost = models.DecimalField(max_digits=8, decimal_places=2, default=0)
    is_active = models.BooleanField(default=True)
    last_check = models.JSONField(default=dict, blank=True, help_text="Result of the last credential check")
    billing = models.JSONField(default=dict, blank=True, help_text="Last read of the account's charges (.billing)")
    auto_provision = models.BooleanField(default=False, help_text="Allow automatic server creation during placement")
    paid_operations_enabled = models.BooleanField(default=False)

    def __str__(self):
        return self.name

    @property
    def is_fake(self):
        return self.api_type == self.ApiType.FAKE

    @property
    def has_api(self) -> bool:
        """False for fake and hand-added servers: nothing to order, poll or delete at a provider."""
        return self.api_type not in (self.ApiType.FAKE, self.ApiType.MANUAL)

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
        CREATING = "creating", "Creating"
        PROVISIONING = "provisioning", "Provisioning"
        ACTIVE = "active", "Active"
        DRAINING = "draining", "Draining"
        DELETED = "deleted", "Deleted"
        ERROR = "error", "Error"

    class Ingress(models.TextChoices):
        DIRECT = "direct", "Public IP"
        TUNNEL = "cloudflare_tunnel", "Cloudflare Tunnel"

    provider = models.ForeignKey(HostingProvider, related_name="servers", on_delete=models.PROTECT)
    name = models.CharField(max_length=100, unique=True, validators=[
        RegexValidator(SERVER_NAME_RE, "Letters, digits, dots, dashes and underscores")])  # fmt: skip
    ingress = models.CharField(
        max_length=20, choices=Ingress.choices, default=Ingress.DIRECT,
        help_text="How visitors reach it: its public IP, or a Cloudflare Tunnel (no inbound ports, works behind NAT)",
    )  # fmt: skip
    tunnel_provider = models.ForeignKey(
        "dns.DnsProvider", null=True, blank=True, on_delete=models.PROTECT, related_name="+",
        help_text="Cloudflare account that owns the tunnel (sites' DNS must be on it too)",
    )  # fmt: skip
    tunnel_id = models.CharField(max_length=64, blank=True)
    provider_server_id = models.CharField(max_length=64, blank=True)
    ipv4 = models.GenericIPAddressField(protocol="IPv4", null=True, blank=True)
    ipv6 = models.GenericIPAddressField(protocol="IPv6", null=True, blank=True)
    ssh_host = models.CharField(
        max_length=253,
        blank=True,
        validators=[validate_ssh_host],
        help_text="Address for SSH if it differs from the public IPv4 (e.g. a LAN IP)",
    )
    ssh_user = models.CharField(
        max_length=32,
        validators=[RegexValidator(SSH_USER_RE, "A Unix user name")],
        default="root",
        help_text="Admin login for setup and audits: root, or a user with passwordless sudo",
    )
    ssh_port = models.PositiveIntegerField(default=22)
    asn = models.CharField(max_length=16, blank=True, db_index=True)
    subnet24 = models.CharField(max_length=18, blank=True, db_index=True)
    region = models.CharField(max_length=32, blank=True)
    os = models.CharField(max_length=32, blank=True)
    capacity = models.PositiveSmallIntegerField(default=25)
    status = models.CharField(max_length=16, choices=Status.choices, default=Status.CREATING, db_index=True)
    provisioned_at = models.DateTimeField(null=True, blank=True, help_text="When the Ansible role was applied")
    security = models.JSONField(default=dict, blank=True, help_text="Last security audit (apps.infra.security)")
    resources = models.JSONField(default=dict, blank=True, help_text="Last resource snapshot (apps.infra.resources)")
    pending_removals = models.JSONField(
        default=list, blank=True,
        help_text="Sites moved off this server while it was down, removed once it answers (apps.infra.failover)",
    )  # fmt: skip
    file_roots = models.JSONField(
        default=list, blank=True, help_text="Directories the file manager may open; empty: the sites root"
    )
    monthly_cost = models.DecimalField(max_digits=8, decimal_places=2, default=0)
    paid_until = models.DateField(null=True, blank=True)

    objects = ServerQuerySet.as_manager()

    def __str__(self):
        return f"{self.name} ({self.ipv4 or self.ssh_host or '—'})"

    @property
    def uses_tunnel(self) -> bool:
        return self.ingress == self.Ingress.TUNNEL

    @property
    def ssh_address(self) -> str | None:
        return self.ssh_host or self.ipv4

    def save(self, *args, **kwargs):
        if self.ipv4 and not self.subnet24:
            self.subnet24 = ".".join(self.ipv4.split(".")[:3]) + ".0/24"
        super().save(*args, **kwargs)


class PlacementPolicy(models.Model):
    """Limits that keep the network's footprint spread out. Empty = no limit. One row (pk=1)."""

    max_sites_per_subnet24 = models.PositiveSmallIntegerField(
        null=True, blank=True, help_text="Most network sites on servers in one /24"
    )
    max_sites_per_asn = models.PositiveSmallIntegerField(null=True, blank=True, help_text="Most sites in one ASN")
    max_sites_per_provider = models.PositiveSmallIntegerField(
        null=True, blank=True, help_text="Most sites at one hosting provider"
    )
    max_sites_per_dns_account = models.PositiveSmallIntegerField(
        null=True, blank=True,
        help_text="Most network sites on one DNS account: Cloudflare gives an account one NS pair for all its zones",
    )  # fmt: skip
    failover_after_hours = models.PositiveSmallIntegerField(
        null=True, blank=True,
        help_text="Move a server's sites to other servers once all of them have been down this long (empty: never)",
    )  # fmt: skip
    updated_at = models.DateTimeField(auto_now=True)

    @classmethod
    def current(cls) -> "PlacementPolicy":
        return cls.objects.get_or_create(pk=1)[0]

    def __str__(self):
        limits = (self.max_sites_per_subnet24, self.max_sites_per_asn, self.max_sites_per_provider,
                  self.max_sites_per_dns_account)  # fmt: skip
        return "/24 ≤ {} · ASN ≤ {} · provider ≤ {} · DNS account ≤ {}".format(*limits)


class FileVersion(models.Model):
    """What a file held before the file manager replaced it (apps.infra.files), to compare and restore."""

    class Reason(models.TextChoices):
        SAVE = "save", "Saved in the editor"
        RESTORE = "restore", "Restored an older version"
        UPLOAD = "upload", "Uploaded over it"

    server = models.ForeignKey(Server, related_name="file_versions", on_delete=models.CASCADE)
    path = models.CharField(max_length=1024)
    content = models.BinaryField()
    sha256 = models.CharField(max_length=64)
    size = models.PositiveIntegerField()
    reason = models.CharField(max_length=16, choices=Reason.choices, help_text="What replaced this content")
    saved_by = models.ForeignKey(settings.AUTH_USER_MODEL, null=True, blank=True, related_name="+",
                                 on_delete=models.SET_NULL)  # fmt: skip
    created_at = models.DateTimeField(auto_now_add=True, db_index=True)

    class Meta:
        ordering = ["-created_at", "-pk"]
        indexes = [models.Index(fields=["server", "path"])]

    def __str__(self):
        return f"{self.server} {self.path} @ {self.created_at:%Y-%m-%d %H:%M}"

    @classmethod
    def keep(cls, server, path: str, data: bytes, user, reason: str) -> None:
        """Store the content unless the newest version already is it; FILE_MANAGER_VERSIONS are kept per file."""
        digest = hashlib.sha256(data).hexdigest()
        mine = cls.objects.filter(server=server, path=path)
        if mine.values_list("sha256", flat=True).first() == digest:
            return
        cls.objects.create(server=server, path=path, content=data, sha256=digest, size=len(data), reason=reason,
                           saved_by=user if getattr(user, "pk", None) else None)  # fmt: skip
        stale = list(mine.values_list("pk", flat=True)[settings.FILE_MANAGER_VERSIONS :])
        cls.objects.filter(pk__in=stale).delete()


class FileLock(models.Model):
    """A file being written by the file manager right now: one writer per file across all workers."""

    server = models.ForeignKey(Server, related_name="+", on_delete=models.CASCADE)
    path = models.CharField(max_length=1024)
    acquired_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        constraints = [models.UniqueConstraint(fields=["server", "path"], name="uniq_file_lock")]


class EgressProxy(TimeStamped):
    """An outbound proxy: another address for the platform's own requests to third parties (Web Archive
    downloads first), so their per-address limits apply to each proxy instead of to the platform once. Credentials
    {host, port, username, password} are encrypted; the pool that uses them is apps.infra.egress."""

    class ApiType(models.TextChoices):  # the protocol (named like the providers' type: one settings page)
        HTTP = "http", "HTTP proxy"
        HTTPS = "https", "HTTPS proxy (TLS to the proxy)"
        SOCKS5 = "socks5", "SOCKS5 proxy"

    name = models.CharField(max_length=100, unique=True)
    api_type = models.CharField(max_length=16, choices=ApiType.choices, default=ApiType.HTTP)
    credentials = EncryptedJSONField(blank=True)
    is_active = models.BooleanField(default=True)
    purposes = models.JSONField(default=list, blank=True, help_text='What it carries, e.g. ["archive_org"]')
    requests_per_minute = models.PositiveSmallIntegerField(
        default=60, help_text="Its own budget per purpose: the third party sees each proxy as one client"
    )
    last_check = models.JSONField(default=dict, blank=True, help_text="Result of the last check (exit address)")
    monthly_cost = models.DecimalField(max_digits=10, decimal_places=2, default=0, help_text="USD a month (Costs)")

    class Meta:
        ordering = ["name"]

    def __str__(self):
        return self.name

    def clean(self):
        from .egress import PURPOSES

        creds = self.credentials or {}
        if creds.get("host"):
            validate_ssh_host(str(creds["host"]))
        port = str(creds.get("port") or "")
        if port and not (port.isdigit() and 0 < int(port) < 65536):
            raise ValidationError({"credentials": "The port is a number from 1 to 65535"})
        unknown = set(self.purposes or []) - set(PURPOSES)
        if unknown or not isinstance(self.purposes, list):
            raise ValidationError({"purposes": f"Known purposes: {', '.join(PURPOSES)}"})
        if not 1 <= self.requests_per_minute <= 600:
            raise ValidationError({"requests_per_minute": "From 1 to 600"})

    def adapter(self):
        from .egress import ProxyAdapter

        return ProxyAdapter(self)
