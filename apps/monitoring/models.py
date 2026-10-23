from django.db import IntegrityError, models, transaction
from django.db.models import F
from django.utils import timezone


class SiteCheck(models.Model):
    """One uptime/SSL probe. Raw rows are kept 90 days; each is also counted into DailySiteStat as it is written."""

    site = models.ForeignKey("sites.Site", related_name="checks", on_delete=models.CASCADE)
    checked_at = models.DateTimeField(default=timezone.now, db_index=True)
    location = models.CharField(max_length=32, default="platform")
    ok = models.BooleanField()
    status_code = models.PositiveSmallIntegerField(null=True, blank=True)
    response_ms = models.PositiveIntegerField(null=True, blank=True)
    ssl_days_left = models.IntegerField(null=True, blank=True)
    error = models.CharField(max_length=500, blank=True)

    class Meta:
        indexes = [models.Index(fields=["site", "-checked_at"])]

    def save(self, *args, **kwargs):
        """A new check is counted into its day here, whoever writes it (bulk_create bypasses this: don't)."""
        new = self._state.adding
        super().save(*args, **kwargs)
        if new:
            DailySiteStat.add(self)


class DailySiteStat(models.Model):
    """One site's uptime checks summed per day (the day in TIME_ZONE): what Dashboard and Monitoring read, so a
    page costs a few hundred rows per site-year instead of a scan of every raw check."""

    site = models.ForeignKey("sites.Site", related_name="daily_stats", on_delete=models.CASCADE)
    day = models.DateField(db_index=True)
    checks = models.PositiveIntegerField(default=0)
    ok = models.PositiveIntegerField(default=0)
    response_ms_sum = models.BigIntegerField(default=0)
    response_ms_count = models.PositiveIntegerField(default=0, help_text="Checks that measured a response time")

    class Meta:
        constraints = [models.UniqueConstraint(fields=["site", "day"], name="uniq_site_day")]

    def __str__(self):
        return f"{self.site_id} {self.day}: {self.ok}/{self.checks}"

    @classmethod
    def add(cls, check: "SiteCheck") -> None:
        """Count one check into its day, in the database (F expressions): concurrent workers cannot lose one."""
        day = timezone.localdate(check.checked_at)
        ms = check.response_ms
        delta = {"checks": F("checks") + 1, "ok": F("ok") + int(check.ok),
                 "response_ms_sum": F("response_ms_sum") + (ms or 0),
                 "response_ms_count": F("response_ms_count") + int(ms is not None)}  # fmt: skip
        row = cls.objects.filter(site_id=check.site_id, day=day)
        if row.update(**delta):
            return
        try:
            with transaction.atomic():
                cls.objects.create(site_id=check.site_id, day=day, checks=1, ok=int(check.ok),
                                   response_ms_sum=ms or 0, response_ms_count=int(ms is not None))  # fmt: skip
        except IntegrityError:  # another worker created the day first
            row.update(**delta)


class Alert(models.Model):
    """Grouped alert: one row per incident key (e.g. 'server:12:down'), not per site."""

    key = models.CharField(max_length=128, db_index=True)
    event_type = models.CharField(max_length=64, blank=True, help_text="Its notification event (incident) type")
    severity = models.CharField(max_length=16, default="warning")
    message = models.TextField()
    affected = models.JSONField(default=list)
    opened_at = models.DateTimeField(auto_now_add=True)
    resolved_at = models.DateTimeField(null=True, blank=True)
    notified = models.BooleanField(default=False)

    class Meta:
        ordering = ["-opened_at"]

    def __str__(self):
        return f"[{self.severity}] {self.key}"
