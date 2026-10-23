from django.db import models
from django.utils import timezone


class Charge(models.Model):
    """One sum the platform spent: a domain bought, a server ordered, one Claude call, one DataForSEO call.

    The single record of money out. Budgets, the Costs page and the Dashboard read it; nothing else is summed.
    Recurring bills (a server's month, a domain's year) are commitments, not charges: apps.costs.ledger."""

    class Bucket(models.TextChoices):  # the budget the sum counts against
        DOMAINS = "domains", "Domains"
        SERVERS = "servers", "Servers"
        CLAUDE = "claude", "Claude (generation)"
        DATAFORSEO = "dataforseo", "DataForSEO (SEO research)"

    bucket = models.CharField(max_length=32, choices=Bucket.choices)
    kind = models.CharField(max_length=40, help_text="What was paid for: purchase, server, blueprint, page, serp…")
    amount = models.DecimalField(max_digits=12, decimal_places=6)
    currency = models.CharField(max_length=3, default="USD")
    estimate = models.BooleanField(default=False, help_text="Computed from a price table, not billed by the provider")
    at = models.DateTimeField(default=timezone.now)
    site = models.ForeignKey("sites.Site", null=True, blank=True, related_name="+", on_delete=models.SET_NULL)
    project = models.ForeignKey("projects.Project", null=True, blank=True, related_name="+", on_delete=models.SET_NULL)
    label = models.CharField(max_length=255, blank=True, help_text="The domain, server or page it was for")
    ref = models.CharField(max_length=200, unique=True, help_text="Idempotency: a retried step never pays twice")
    details = models.JSONField(default=dict, blank=True)

    class Meta:
        ordering = ["-at"]
        indexes = [
            models.Index(fields=["bucket", "at"], name="charge_bucket_at"),  # budgets: this month per bucket
            models.Index(fields=["at"], name="charge_at"),  # history by month
            models.Index(fields=["site", "at"], name="charge_site_at"),  # the Usage tab: per site per month
        ]

    def __str__(self):
        return f"{self.at:%Y-%m-%d} {self.bucket}/{self.kind} {self.amount} {self.label}"
