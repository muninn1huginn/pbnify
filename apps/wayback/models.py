from django.conf import settings
from django.db import models
from django.utils import timezone

from apps.core.models import TimeStamped


class WaybackSnapshotPlan(TimeStamped):
    """Migration plan for one site: which snapshot, what rights we hold, how good the result is."""

    class Rights(models.TextChoices):
        UNVERIFIED = "unverified", "Не перевірено"
        VERIFIED = "verified", "Підтверджено"
        REJECTED = "rejected", "Відхилено"

    class RightsBasis(models.TextChoices):
        OWN_CONTENT = "own_content", "Наш власний архівний контент"
        ACQUIRED = "acquired", "Права придбано разом із сайтом/доменом"
        LICENSE = "license", "Ліцензія/письмовий дозвіл правовласника"
        OPEN_LICENSE = "open_license", "Відкрита ліцензія (CC тощо) з атрибуцією"
        PUBLIC_DOMAIN = "public_domain", "Суспільне надбання"

    class Review(models.TextChoices):
        PENDING = "pending", "Ще не оцінено"
        PASSED = "passed", "Якість у нормі"
        NEEDS_REVIEW = "needs_review", "Потрібен ручний розгляд"
        APPROVED = "approved", "Схвалено вручну"

    site = models.OneToOneField("sites.Site", related_name="wayback_plan", on_delete=models.CASCADE)
    source_host = models.CharField(max_length=253, help_text="Хост в архіві (зазвичай = домен сайту)")
    target_timestamp = models.CharField(max_length=14, blank=True, help_text="YYYYMMDDhhmmss обраного знімка")
    cutoff_timestamp = models.CharField(
        max_length=14,
        blank=True,
        default="",
        help_text="Перший знімок після дропу/зміни тематики; файли беруться лише до нього",
    )
    timestamp_set_manually = models.BooleanField(default=False)
    selection_report = models.JSONField(default=dict, blank=True)
    cdx_stats = models.JSONField(default=dict, blank=True)
    url_count = models.PositiveIntegerField(default=0)

    rights_status = models.CharField(max_length=16, choices=Rights.choices, default=Rights.UNVERIFIED)
    rights_basis = models.CharField(max_length=16, choices=RightsBasis.choices, blank=True)
    rights_evidence = models.TextField(blank=True, help_text="Договір, лист, посилання на ліцензію тощо")
    approved_by = models.ForeignKey(
        settings.AUTH_USER_MODEL, null=True, blank=True, on_delete=models.SET_NULL, related_name="+"
    )
    approved_at = models.DateTimeField(null=True, blank=True)

    quality_report = models.JSONField(default=dict, blank=True)
    review_status = models.CharField(max_length=16, choices=Review.choices, default=Review.PENDING)
    output_dir = models.CharField(max_length=500, blank=True, help_text="Результат пост-обробки, готовий до збірки")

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
        PENDING = "pending", "Очікує"
        SAVED = "saved", "Збережено"
        MISSING = "missing", "Немає в архіві"
        FAILED = "failed", "Помилка"

    class Origin(models.TextChoices):
        CDX = "cdx", "CDX-індекс"
        REQUISITE = "requisite", "Ресурс сторінки"

    plan = models.ForeignKey(WaybackSnapshotPlan, related_name="files", on_delete=models.CASCADE)
    file_id = models.CharField(max_length=1000, help_text="Нормалізований локальний шлях")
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
