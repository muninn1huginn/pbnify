from django.conf import settings
from django.db import models
from django.utils import timezone

from apps.core.models import TimeStamped


class WaybackSnapshotPlan(TimeStamped):
    """Migration plan for one site: which snapshot, what rights we hold, how good the result is."""

    class Rights(models.TextChoices):
        UNVERIFIED = "unverified", "Unverified"
        VERIFIED = "verified", "Verified"
        REJECTED = "rejected", "Rejected"

    class RightsBasis(models.TextChoices):
        OWN_CONTENT = "own_content", "Our own archived content"
        ACQUIRED = "acquired", "Rights acquired with the site/domain"
        LICENSE = "license", "Licence/written permission from the rights holder"
        OPEN_LICENSE = "open_license", "Open licence (CC etc.) with attribution"
        PUBLIC_DOMAIN = "public_domain", "Public domain"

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
    subdomain_prefixes = models.JSONField(default=dict, blank=True, help_text="Computed: subdomain -> path prefix")
    discovered_subdomains = models.JSONField(
        default=dict, blank=True, help_text="Subdomains linked from restored pages: host -> references"
    )
    selection_report = models.JSONField(default=dict, blank=True)
    cdx_stats = models.JSONField(default=dict, blank=True)
    url_count = models.PositiveIntegerField(default=0)

    rights_status = models.CharField(max_length=16, choices=Rights.choices, default=Rights.UNVERIFIED)
    rights_basis = models.CharField(max_length=16, choices=RightsBasis.choices, blank=True)
    rights_evidence = models.TextField(blank=True, help_text="Contract, letter, licence link, etc.")
    approved_by = models.ForeignKey(
        settings.AUTH_USER_MODEL, null=True, blank=True, on_delete=models.SET_NULL, related_name="+"
    )
    approved_at = models.DateTimeField(null=True, blank=True)

    quality_report = models.JSONField(default=dict, blank=True)
    progress = models.JSONField(
        default=dict, blank=True, help_text="Live progress of the running restore: phase, counts, rate, ETA"
    )
    review_status = models.CharField(max_length=16, choices=Review.choices, default=Review.PENDING)
    output_dir = models.CharField(max_length=500, blank=True, help_text="Post-processing output, ready to build")

    def __str__(self):
        return f"Wayback {self.source_host} @ {self.target_timestamp or '—'}"

    @property
    def rights_ok(self) -> bool:
        return (
            self.rights_status == self.Rights.VERIFIED
            and bool(self.rights_basis)
            and self.approved_by_id is not None
            and self.approved_at is not None
        )

    @property
    def quality_ok(self) -> bool:
        return self.review_status in (self.Review.PASSED, self.Review.APPROVED)

    def set_progress(self, **fields) -> None:
        """Record live progress for the UI (single writer: the job thread)."""
        self.progress = {**(self.progress or {}), **fields, "updated_at": timezone.now().isoformat()}
        WaybackSnapshotPlan.objects.filter(pk=self.pk).update(progress=self.progress)

    def verify_rights(self, user, basis: str, evidence: str) -> None:
        from apps.core.models import AuditLog

        self.rights_status = self.Rights.VERIFIED
        self.rights_basis = basis
        self.rights_evidence = evidence
        self.approved_by = user
        self.approved_at = timezone.now()
        self.save()
        AuditLog.record(AuditLog.Kind.APPROVAL, self, actor=user, action="wayback_rights", basis=basis)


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
