from pathlib import Path

from django.conf import settings
from django.db import models
from django.utils import timezone

from apps.core.models import TimeStamped


class WaybackSnapshotPlan(TimeStamped):
    """Migration plan for one site: which snapshot and how good the result is."""

    class Review(models.TextChoices):
        PENDING = "pending", "Not assessed yet"
        PASSED = "passed", "Quality OK"
        NEEDS_REVIEW = "needs_review", "Manual review required"
        APPROVED = "approved", "Approved manually"

    site = models.OneToOneField("sites.Site", related_name="wayback_plan", on_delete=models.CASCADE)
    source_host = models.CharField(max_length=253, help_text="Host in the archive (usually = site domain)")
    target_timestamp = models.CharField(max_length=14, blank=True, help_text="YYYYMMDDhhmmss of the chosen snapshot")
    cutoff_timestamp = models.CharField(
        max_length=14,
        blank=True,
        default="",
        help_text="First capture after the drop/topic change; files are taken only from before it",
    )
    timestamp_set_manually = models.BooleanField(default=False)
    from_timestamp = models.CharField(
        max_length=14, blank=True, default="", help_text="Ignore captures older than this (YYYYMMDD[hhmmss])"
    )
    include_patterns = models.TextField(
        blank=True, default="", help_text="Only URLs matching one of these (substring or /regex/i), one per line"
    )
    exclude_patterns = models.TextField(
        blank=True, default="", help_text="Skip URLs matching any of these (substring or /regex/i), one per line"
    )
    subdomains = models.JSONField(default=list, blank=True, help_text="Subdomains to restore with the main host")

    class Outbound(models.TextChoices):
        REMOVE = "remove", "Remove links (keep the text)"
        NOFOLLOW = "nofollow", "Keep with rel=nofollow"
        KEEP = "keep", "Keep as they were"

    outbound_links = models.CharField(
        max_length=10, choices=Outbound.choices, default=Outbound.REMOVE,
        help_text="What to do with hyperlinks to other sites inherited from the archive",
    )  # fmt: skip
    include_documents = models.BooleanField(
        default=False, help_text="Also download PDF/office documents linked from pages (media and archives never)"
    )
    strip_scripts = models.BooleanField(
        default=False,
        help_text="Remove all JavaScript (scripts, event handlers, javascript: links); the site is then served "
        "with scripts forbidden. Old sites rarely need it beyond image rollovers.",
    )
    subdomain_prefixes = models.JSONField(default=dict, blank=True, help_text="Computed: subdomain -> path prefix")
    discovered_subdomains = models.JSONField(
        default=dict, blank=True, help_text="Subdomains linked from restored pages: host -> references"
    )
    selection_report = models.JSONField(default=dict, blank=True)
    cdx_stats = models.JSONField(default=dict, blank=True)
    url_count = models.PositiveIntegerField(default=0)

    quality_report = models.JSONField(default=dict, blank=True)
    progress = models.JSONField(
        default=dict, blank=True, help_text="Live progress of the running restore: phase, counts, rate, ETA"
    )
    review_status = models.CharField(max_length=16, choices=Review.choices, default=Review.PENDING)
    output_dir = models.CharField(max_length=500, blank=True, help_text="Post-processing output, ready to build")

    def __str__(self):
        return f"Wayback {self.source_host} @ {self.target_timestamp or '—'}"

    @property
    def quality_ok(self) -> bool:
        return self.review_status in (self.Review.PASSED, self.Review.APPROVED)

    @property
    def output_path(self) -> Path | None:
        """The processed site under the current data dir: output_dir keeps the absolute path it was written at,
        which no longer exists once the data dir moves (a host checkout → /data in the containers)."""
        return settings.WAYBACK_ROOT / str(self.pk) / "site" if self.output_dir else None

    def set_progress(self, **fields) -> None:
        """Record live progress for the UI (single writer: the job thread)."""
        self.progress = {**(self.progress or {}), **fields, "updated_at": timezone.now().isoformat()}
        WaybackSnapshotPlan.objects.filter(pk=self.pk).update(progress=self.progress)


class WaybackFile(models.Model):
    """One archived URL to restore. Row-level status makes downloads resumable."""

    class Status(models.TextChoices):
        PENDING = "pending", "Pending"
        SAVED = "saved", "Saved"
        MISSING = "missing", "Not in archive"
        SKIPPED = "skipped", "Skipped (type/size)"
        FAILED = "failed", "Failed"

    class Origin(models.TextChoices):
        CDX = "cdx", "CDX index"
        REQUISITE = "requisite", "Page requisite"

    plan = models.ForeignKey(WaybackSnapshotPlan, related_name="files", on_delete=models.CASCADE)
    file_id = models.CharField(max_length=1000, help_text="Normalised local path")
    original_url = models.TextField()
    timestamp = models.CharField(max_length=14)
    mimetype = models.CharField(max_length=128, blank=True)
    origin = models.CharField(max_length=16, choices=Origin.choices, default=Origin.CDX)
    status = models.CharField(max_length=16, choices=Status.choices, default=Status.PENDING, db_index=True)
    attempts = models.PositiveSmallIntegerField(default=0)
    size = models.PositiveIntegerField(null=True, blank=True)
    error = models.CharField(max_length=500, blank=True)

    class Meta:
        constraints = [models.UniqueConstraint(fields=["plan", "file_id"], name="uniq_wayback_file")]
        indexes = [models.Index(fields=["plan", "status"])]

    def __str__(self):
        return self.file_id or "/"
