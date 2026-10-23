"""Is each live site in Google's index: the pages Google returns for site:<domain> against the pages the site has.

A check is one row (kept as history); each page path of the site keeps when Google was first and last seen to have
it. Paths Google has that the site does not are kept on the check: on a restored site they are the old owner's
pages, which answer 404 now.
"""

from django.db import models

from apps.core.models import TimeStamped

WEEKDAYS = ["mon", "tue", "wed", "thu", "fri", "sat", "sun"]


def every_day() -> list[int]:
    return list(range(7))


class IndexingSettings(TimeStamped):
    """When index checks run: one row, edited by admins on the Indexing page. A run starts at `hour` (the
    platform's time zone) on each of `weekdays` and checks the live sites not checked for `interval_days`."""

    enabled = models.BooleanField(default=True)
    weekdays = models.JSONField(default=every_day, help_text="0 = Monday … 6 = Sunday")
    hour = models.PositiveSmallIntegerField(default=3, help_text="Local hour a run starts, 0–23")
    interval_days = models.PositiveSmallIntegerField(
        default=7, help_text="A site is checked again after this many days"
    )
    max_per_run = models.PositiveIntegerField(
        default=0, help_text="Sites a run checks at most; 0 = every live site once an interval, a backlog twice as fast"
    )
    last_run_at = models.DateTimeField(null=True, blank=True)
    last_run = models.JSONField(default=dict, blank=True, help_text="What the last run queued")

    @classmethod
    def current(cls) -> "IndexingSettings":
        return cls.objects.get_or_create(pk=1)[0]

    def clean(self):
        from django.core.exceptions import ValidationError

        errors = {}
        if not isinstance(self.weekdays, list) or not all(isinstance(d, int) and 0 <= d <= 6 for d in self.weekdays):
            errors["weekdays"] = "Days 0 (Monday) to 6 (Sunday)"
        if not 0 <= self.hour <= 23:
            errors["hour"] = "An hour from 0 to 23"
        if not 1 <= self.interval_days <= 365:
            errors["interval_days"] = "From 1 to 365 days"
        if errors:
            raise ValidationError(errors)


class IndexCheck(models.Model):
    class State(models.TextChoices):
        INDEXED = "indexed", "Indexed"
        PARTIAL = "partial", "Partly indexed"
        NOT_INDEXED = "not_indexed", "Not indexed"
        FAILED = "failed", "Check failed"

    site = models.ForeignKey("sites.Site", related_name="index_checks", on_delete=models.CASCADE)
    checked_at = models.DateTimeField(auto_now_add=True, db_index=True)
    state = models.CharField(max_length=16, choices=State.choices)
    google_estimate = models.PositiveIntegerField(null=True, blank=True, help_text="Google's own count for site:")
    pages_total = models.PositiveIntegerField(
        null=True, blank=True, help_text="Pages of the live release; empty: unknown"
    )
    pages_indexed = models.PositiveIntegerField(default=0, help_text="Of those, the ones Google returned")
    found = models.PositiveIntegerField(default=0, help_text="Pages of the site Google returned")
    depth = models.PositiveSmallIntegerField(default=100, help_text="Results asked for")
    truncated = models.BooleanField(default=False, help_text="Google had more than the depth read")
    not_on_site = models.JSONField(default=list, blank=True, help_text="Paths Google has that the site has not")
    cost_usd = models.DecimalField(max_digits=10, decimal_places=6, default=0)
    error = models.TextField(blank=True)

    class Meta:
        ordering = ["-checked_at"]
        indexes = [models.Index(fields=["site", "-checked_at"])]

    def __str__(self):
        return f"{self.site} {self.state} {self.checked_at:%Y-%m-%d}"


class IndexedPage(models.Model):
    """One page path of a site and Google's view of it across checks."""

    site = models.ForeignKey("sites.Site", related_name="indexed_pages", on_delete=models.CASCADE)
    path = models.CharField(max_length=1000)
    on_site = models.BooleanField(default=True, help_text="In the live release at the last check")
    indexed = models.BooleanField(default=False, help_text="Returned by Google at the last check")
    first_indexed_at = models.DateTimeField(null=True, blank=True)
    last_indexed_at = models.DateTimeField(null=True, blank=True)

    class Meta:
        ordering = ["site", "path"]
        constraints = [models.UniqueConstraint(fields=["site", "path"], name="uniq_indexed_page")]

    def __str__(self):
        return f"{self.site}{self.path}"
