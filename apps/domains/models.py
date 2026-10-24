import re
from datetime import date
from pathlib import Path

from django.conf import settings
from django.core.exceptions import ValidationError
from django.db import models
from django.db.models.functions import Lower
from django.utils import timezone

from apps.core.crypto import EncryptedJSONField
from apps.core.models import TimeStamped

DOMAIN_RE = re.compile(r"^(?=.{4,253}$)([a-z0-9]([a-z0-9-]{0,61}[a-z0-9])?\.)+[a-z][a-z0-9-]{1,62}$")


def validate_domain_name(name: str) -> None:
    """Lower-case host name only: it becomes a directory, a remote path and a Caddy site address."""
    if not DOMAIN_RE.match(name or ""):
        raise ValidationError(f"{name!r} is not a valid domain name")


def domain_dir(root, name: str) -> Path:
    """root/<name>, refusing a name that is not a domain (so it can never step outside root)."""
    validate_domain_name(name)
    return Path(root) / name


class Registrar(TimeStamped):
    class ApiType(models.TextChoices):
        FAKE = "fake", "Fake (local development)"
        NAMECHEAP = "namecheap", "Namecheap"
        DYNADOT = "dynadot", "Dynadot"
        HOSTINGER = "hostinger", "Hostinger"

    name = models.CharField(max_length=100, unique=True)
    api_type = models.CharField(max_length=32, choices=ApiType.choices)
    credentials = EncryptedJSONField(blank=True, help_text="JSON with API keys; stored encrypted")
    balance = models.DecimalField(max_digits=12, decimal_places=2, null=True, blank=True)
    low_balance_threshold = models.DecimalField(max_digits=12, decimal_places=2, default=50)
    is_active = models.BooleanField(default=True)
    paid_operations_enabled = models.BooleanField(
        default=False, help_text="Allow real purchases (in addition to PAID_OPERATIONS_ENABLED)"
    )
    last_check = models.JSONField(default=dict, blank=True, help_text="Result of the last credential check")
    last_sync = models.JSONField(default=dict, blank=True, help_text="Result of the last domain sync (.sync)")

    def __str__(self):
        return self.name

    @property
    def is_fake(self) -> bool:
        return self.api_type == self.ApiType.FAKE

    def adapter(self):
        from .adapters import get_registrar_adapter

        return get_registrar_adapter(self)


class Tag(TimeStamped):
    """A label on domains (and so on their sites): a niche, a language, a client. One name space for everyone, but
    an operator sees only the tags on domains they may see and the ones they made (a tag may name a client)."""

    class Color(models.TextChoices):  # Mantine's palette, as the console draws them
        GRAY = "gray"
        RED = "red"
        PINK = "pink"
        GRAPE = "grape"
        VIOLET = "violet"
        INDIGO = "indigo"
        BLUE = "blue"
        CYAN = "cyan"
        TEAL = "teal"
        GREEN = "green"
        LIME = "lime"
        YELLOW = "yellow"
        ORANGE = "orange"

    NAME_MAX = 40
    name = models.CharField(max_length=NAME_MAX)
    color = models.CharField(max_length=16, choices=Color.choices, default=Color.BLUE)
    created_by = models.ForeignKey(settings.AUTH_USER_MODEL, null=True, blank=True, related_name="+",
                                   on_delete=models.SET_NULL)  # fmt: skip

    class Meta:
        ordering = ["name"]
        constraints = [models.UniqueConstraint(Lower("name"), name="tag_name_unique")]

    def __str__(self):
        return self.name

    @classmethod
    def clean_name(cls, name) -> str:
        """The one form of a name: spaces collapsed, within NAME_MAX; ValidationError when nothing is left."""
        name = " ".join(str(name or "").split())
        if not name:
            raise ValidationError("A tag needs a name")
        if len(name) > cls.NAME_MAX:
            raise ValidationError(f"A tag name is at most {cls.NAME_MAX} characters")
        return name

    @classmethod
    def named(cls, name, user=None) -> "Tag":
        """The tag of this name (any case), made if there is none."""
        name = cls.clean_name(name)
        return cls.objects.filter(name__iexact=name).first() or cls.objects.create(name=name, created_by=user)

    @classmethod
    def narrow(cls, queryset, value: str, domain: str = ""):
        """The ?tags= filter of every list: comma-separated tag ids (any of them), or "none" (untagged).
        `domain` is the path from the queryset's model to its domain ("" for domains, "domain" for sites)."""
        if value == "none":
            return queryset.filter(**{f"{domain}__tags" if domain else "tags": None})
        ids = [int(t) for t in (value or "").split(",") if t.isdigit()]
        tagged = Domain.tags.through.objects.filter(tag_id__in=ids).values("domain_id")
        return queryset.filter(**{f"{domain}__in" if domain else "pk__in": tagged}) if ids else queryset

    @classmethod
    def visible_to(cls, user):
        from apps.projects.access import domains_for, is_admin

        if is_admin(user):
            return cls.objects.all()
        mine = domains_for(user).values("pk")
        return cls.objects.filter(models.Q(domains__in=mine) | models.Q(created_by=user)).distinct()


class Domain(TimeStamped):
    class Status(models.TextChoices):
        CANDIDATE = "candidate", "Candidate"
        CHECKED = "checked", "Checked"
        APPROVED = "approved", "Approved"
        PURCHASED = "purchased", "Purchased"
        CONFIGURED = "configured", "Configured"
        LIVE = "live", "Live"
        SUSPENDED = "suspended", "Suspended"
        EXPIRED = "expired", "Expired"

    # Owned by us at a registrar: what costs money, expires and can be lost.
    REGISTERED = (Status.PURCHASED, Status.CONFIGURED, Status.LIVE)
    LAPSE_WINDOW = 90  # days: an expiry this close with auto-renew off is a domain about to be lost

    class Source(models.TextChoices):
        MANUAL = "manual", "Manual"
        CSV = "csv", "CSV import"
        OWNED = "owned", "Already owned"

    name = models.CharField(max_length=253, unique=True, validators=[validate_domain_name])
    source = models.CharField(max_length=16, choices=Source.choices, default=Source.MANUAL)
    registrar = models.ForeignKey(Registrar, null=True, blank=True, on_delete=models.PROTECT)
    status = models.CharField(max_length=16, choices=Status.choices, default=Status.CANDIDATE, db_index=True)
    purchased_at = models.DateField(null=True, blank=True)
    expires_at = models.DateField(null=True, blank=True, db_index=True)
    auto_renew = models.BooleanField(default=True)
    whois_privacy = models.BooleanField(default=True)
    nameservers = models.JSONField(default=list, blank=True)
    original_nameservers = models.JSONField(
        default=list, blank=True, help_text="Name servers before the platform pointed the domain at its DNS zone"
    )
    dns_provider = models.ForeignKey("dns.DnsProvider", null=True, blank=True, on_delete=models.PROTECT)
    dns_zone_id = models.CharField(max_length=128, blank=True)
    project = models.ForeignKey(
        "projects.Project",
        null=True,
        blank=True,
        related_name="domains",
        on_delete=models.PROTECT,
        help_text="Who sees the domain and its site: the project's owner and members (admins see all)",
    )
    created_by = models.ForeignKey(settings.AUTH_USER_MODEL, null=True, blank=True, related_name="+",
                                   on_delete=models.SET_NULL)  # fmt: skip
    # Candidate metrics (stage 4); kept as plain fields for filtering in the admin.
    metric_dr = models.FloatField(null=True, blank=True, verbose_name="DR")
    metric_rd = models.IntegerField(null=True, blank=True, verbose_name="RD")
    metric_trust = models.FloatField(null=True, blank=True)
    spam_score = models.FloatField(null=True, blank=True)
    score = models.PositiveSmallIntegerField(null=True, blank=True, help_text="Overall score 0–100")
    purchase_price = models.DecimalField(max_digits=10, decimal_places=2, null=True, blank=True)
    renewal_price = models.DecimalField(
        max_digits=10,
        decimal_places=2,
        null=True,
        blank=True,
        help_text="One renewal at the registrar (for renewal_years), from its API",
    )
    renewal_years = models.PositiveSmallIntegerField(null=True, blank=True)
    renewal_currency = models.CharField(max_length=3, default="USD")
    registrar_synced_at = models.DateTimeField(
        null=True, blank=True, help_text="Expiry, auto-renew and price last read from the registrar"
    )
    purchase_approved_by = models.ForeignKey(
        settings.AUTH_USER_MODEL, null=True, blank=True, on_delete=models.SET_NULL, related_name="+"
    )
    purchase_approved_at = models.DateTimeField(null=True, blank=True)
    notes = models.TextField(blank=True)
    tags = models.ManyToManyField(Tag, blank=True, related_name="domains")
    health = models.JSONField(
        default=dict, blank=True, help_text="Last registry check (apps.domains.health): state, problems, RDAP data"
    )

    class Meta:
        ordering = ["name"]

    def __str__(self):
        return self.name

    def save(self, *args, **kwargs):
        self.name = self.name.strip().lower().rstrip(".")
        super().save(*args, **kwargs)

    # --- lifecycle: the one definition Costs, Monitoring and the health check share -------------------------
    @property
    def registered(self) -> bool:
        return self.status in self.REGISTERED

    def days_left(self, today: date | None = None) -> int | None:
        return (self.expires_at - (today or timezone.localdate())).days if self.expires_at else None

    def lapsing(self, today: date | None = None) -> bool:
        """Registered, auto-renew off and expiring within LAPSE_WINDOW: lost unless someone renews it."""
        left = self.days_left(today)
        return self.registered and not self.auto_renew and left is not None and 0 <= left <= self.LAPSE_WINDOW

    def expired(self, today: date | None = None) -> bool:
        """Registered and past its expiry (auto-renew included: then the renewal did not happen)."""
        left = self.days_left(today)
        return self.registered and left is not None and left < 0


class DomainCheck(models.Model):
    domain = models.ForeignKey(Domain, related_name="checks", on_delete=models.CASCADE)
    check_type = models.CharField(max_length=32)
    result = models.JSONField(default=dict)
    created_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        ordering = ["-created_at"]
        indexes = [models.Index(fields=["domain", "check_type"])]

    def __str__(self):
        return f"{self.domain} {self.check_type}"
