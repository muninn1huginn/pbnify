from django.db import models


class SiteCheck(models.Model):
    """One uptime/SSL probe. Raw rows kept 90 days, then rolled into DailySiteStat."""

    site = models.ForeignKey("sites.Site", related_name="checks", on_delete=models.CASCADE)
    checked_at = models.DateTimeField(auto_now_add=True, db_index=True)
    location = models.CharField(max_length=32, default="platform")
    ok = models.BooleanField()
    status_code = models.PositiveSmallIntegerField(null=True, blank=True)
    response_ms = models.PositiveIntegerField(null=True, blank=True)
    ssl_days_left = models.IntegerField(null=True, blank=True)
    error = models.CharField(max_length=500, blank=True)

    class Meta:
        indexes = [models.Index(fields=["site", "-checked_at"])]


class Alert(models.Model):
    """Grouped alert: one row per incident key (e.g. 'server:12:down'), not per site."""

    key = models.CharField(max_length=128, db_index=True)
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
