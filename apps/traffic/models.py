"""Traffic per site and day, counted on the nodes from Caddy's access logs (docs/TRAFFIC.md)."""

from django.db import models

from apps.core.models import TimeStamped


class TrafficDay(models.Model):
    """One site's traffic on one day (the platform's time zone). Hourly collections add into it; the counters
    stay for good, the tops are cleared after TRAFFIC_TOPS_RETENTION_DAYS and the visitors' sketch a few days
    after the day ends (apps.traffic.store)."""

    site = models.ForeignKey("sites.Site", related_name="traffic_days", on_delete=models.CASCADE)
    day = models.DateField()
    requests = models.BigIntegerField(default=0)
    pageviews = models.BigIntegerField(default=0, help_text="Pages people opened (not bots, not files)")
    visitors = models.PositiveIntegerField(default=0, help_text="Distinct people that day (an estimate, ~3 %)")
    bytes = models.BigIntegerField(default=0)
    bot_requests = models.BigIntegerField(default=0)
    googlebot = models.PositiveIntegerField(default=0, help_text="Requests by Googlebot (as it says it is)")
    not_found = models.PositiveIntegerField(default=0, help_text="404 answers")
    status = models.JSONField(default=dict, blank=True, help_text="Requests by status class: 2xx, 3xx, 404, 4xx, 5xx")
    bots = models.JSONField(default=dict, blank=True, help_text="Requests by bot name")
    pages = models.JSONField(default=dict, blank=True, help_text="Top pages: path -> views")
    referrers = models.JSONField(default=dict, blank=True, help_text="Top referring hosts -> visits")
    not_found_paths = models.JSONField(default=dict, blank=True, help_text="Top 404 paths -> hits")
    visitors_hll = models.BinaryField(null=True, blank=True, help_text="HyperLogLog of the visitors, while open")
    googlebot_last = models.DateTimeField(null=True, blank=True)
    gap = models.BooleanField(default=False, help_text="Some of the day's log was lost before it was read")

    class Meta:
        constraints = [models.UniqueConstraint(fields=["site", "day"], name="uniq_traffic_site_day")]
        indexes = [models.Index(fields=["day", "site"], name="traffic_day_site")]

    def __str__(self):
        return f"{self.site_id} {self.day}: {self.pageviews} views"


class TrafficCursor(models.Model):
    """Where the next collection reads the site's log from (agent.read_site): moved in the same transaction as
    the counts it read, so a lost reply is read again and nothing twice."""

    site = models.OneToOneField("sites.Site", related_name="traffic_cursor", on_delete=models.CASCADE)
    head = models.CharField(max_length=32, blank=True)
    offset = models.BigIntegerField(default=0)
    ts = models.FloatField(null=True, blank=True, help_text="Time of the last line read (epoch seconds)")
    collected_at = models.DateTimeField(null=True, blank=True)
    error = models.TextField(blank=True, help_text="Why the last collection could not read this site's log")

    def as_agent(self) -> dict:
        return {"head": self.head, "offset": self.offset, "ts": self.ts}


class TrafficServerState(TimeStamped):
    """How the last collection on a server went: the Traffic page says which servers do not report."""

    server = models.OneToOneField("infra.Server", related_name="traffic_state", on_delete=models.CASCADE)
    collected_at = models.DateTimeField(null=True, blank=True, help_text="Last collection that answered")
    attempted_at = models.DateTimeField(null=True, blank=True)
    error = models.TextField(blank=True)
    duration_ms = models.PositiveIntegerField(null=True, blank=True)
    sites = models.PositiveIntegerField(default=0)
