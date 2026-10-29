"""Traffic per site and day, counted on the nodes from Caddy's access logs (docs/TRAFFIC.md)."""

from django.db import models

from apps.core.models import TimeStamped


class TrafficDay(models.Model):
    """One site's traffic on one day (the platform's time zone). Hourly collections add into it; the counters
    stay for good, the tops and bot detail are cleared after their retention and the visitors' sketch a few days
    after the day ends (apps.traffic.store.tidy).

    Clients fall in three groups (agent.Classifier): known bots, estimated people (a browser's User-Agent) and
    unknown. A bot is "verified" when its address is in the ranges the bot's owner publishes (BotRanges)."""

    site = models.ForeignKey("sites.Site", related_name="traffic_days", on_delete=models.CASCADE)
    day = models.DateField()
    requests = models.BigIntegerField(default=0)
    pageviews = models.BigIntegerField(default=0, help_text="Pages estimated people opened (not bots, not files)")
    human_requests = models.BigIntegerField(default=0, help_text="Every request of estimated people")
    unknown_requests = models.BigIntegerField(default=0, help_text="Neither a known bot nor a browser")
    own_requests = models.BigIntegerField(default=0, help_text="The platform's own checks: in no other count")
    visitors = models.PositiveIntegerField(default=0, help_text="Distinct estimated people that day (~3 %)")
    bytes = models.BigIntegerField(default=0)
    bot_requests = models.BigIntegerField(default=0, help_text="Requests of known bots, verified or not")
    googlebot = models.PositiveIntegerField(default=0, help_text="Requests of verified Googlebot")
    googlebot_claimed = models.PositiveIntegerField(default=0, help_text="Requests that said they were Googlebot")
    not_found = models.PositiveIntegerField(default=0, help_text="404 answers")
    status = models.JSONField(default=dict, blank=True, help_text="Requests by status class: 2xx, 3xx, 404, 4xx, 5xx")
    refused = models.JSONField(
        default=dict, blank=True, help_text="Turned away (403/410/429/503, a policy's answers) by human/bot/unknown"
    )
    verified_refused = models.JSONField(
        default=dict, blank=True, help_text="Verified bots turned away, by name: a search engine here hurts"
    )
    bots = models.JSONField(default=dict, blank=True, help_text="Requests by known bot name (as they say)")
    verified = models.JSONField(default=dict, blank=True, help_text="Requests by bot name, address verified")
    pages = models.JSONField(default=dict, blank=True, help_text="Top pages: path -> views")
    referrers = models.JSONField(default=dict, blank=True, help_text="Top referring hosts -> visits")
    not_found_paths = models.JSONField(default=dict, blank=True, help_text="Top 404 paths -> hits")
    visitors_hll = models.BinaryField(null=True, blank=True, help_text="HyperLogLog of the visitors, while open")
    googlebot_last = models.DateTimeField(null=True, blank=True, help_text="Last verified Googlebot request")
    gap = models.BooleanField(default=False, help_text="Some of the day's log was lost before it was read")

    class Meta:
        constraints = [models.UniqueConstraint(fields=["site", "day"], name="uniq_traffic_site_day")]
        indexes = [models.Index(fields=["day", "site"], name="traffic_day_site")]

    def __str__(self):
        return f"{self.site_id} {self.day}: {self.pageviews} views"


class TrafficSite(models.Model):
    """A site's collection state: where the next collection reads its log from (agent.SiteLog), moved in the same
    transaction as the counts it read, with the batch it last stored (a repeat of it is refused); what the data
    is worth (Data Quality) and the bots' timeline."""

    site = models.OneToOneField("sites.Site", related_name="traffic", on_delete=models.CASCADE)
    head = models.CharField(max_length=32, blank=True)
    offset = models.BigIntegerField(default=0)
    ts = models.FloatField(null=True, blank=True, help_text="Time of the last line read (epoch seconds)")
    last_batch = models.CharField(max_length=64, blank=True, help_text="The read span last stored (store.batch_id)")
    collected_at = models.DateTimeField(null=True, blank=True)
    complete = models.BooleanField(default=False, help_text="The last collection read everything there was")
    error = models.TextField(blank=True, help_text="Why the last collection could not read this site's log")
    truncated_at = models.DateTimeField(null=True, blank=True, help_text="The log last shrank under the cursor")
    first_googlebot_at = models.DateTimeField(null=True, blank=True, help_text="First verified Googlebot request")
    bot_last = models.JSONField(default=dict, blank=True, help_text="Bot name -> last request (as it said)")
    verified_last = models.JSONField(default=dict, blank=True, help_text="Bot name -> last verified request")

    def as_agent(self) -> dict:
        return {"head": self.head, "offset": self.offset, "ts": self.ts}


class TrafficPage(models.Model):
    """A page verified Googlebot fetched (New Page Discovery): when it first and last did. At most
    TRAFFIC_PAGES_PER_SITE a site: a scanner's made-up URLs answered 2xx cannot fill the table."""

    site = models.ForeignKey("sites.Site", related_name="traffic_pages", on_delete=models.CASCADE)
    path = models.CharField(max_length=200)
    first_googlebot_at = models.DateTimeField()
    last_googlebot_at = models.DateTimeField()
    googlebot_hits = models.PositiveIntegerField(default=0)

    class Meta:
        constraints = [models.UniqueConstraint(fields=["site", "path"], name="uniq_traffic_page")]
        indexes = [models.Index(fields=["site", "-first_googlebot_at"], name="traffic_page_new")]


class BotRanges(TimeStamped):
    """A published IP list: the addresses a bot's owner publishes (Google's groups, Bing, OpenAI…) or any other
    list in that form, from its URL. A request from a bot's own list is "verified" (by the list's name, the bot's);
    Crawler Access can open a site to the lists alone (apps.crawlers AccessGate). Refreshed daily
    (apps.traffic.ranges); the last good list stays when a refresh fails."""

    name = models.CharField(max_length=40, unique=True)
    label = models.CharField(max_length=120, blank=True)
    url = models.URLField(max_length=300, blank=True, help_text='JSON {"prefixes": [{"ipv4Prefix"|"ipv6Prefix"}]}')
    builtin = models.BooleanField(default=False, help_text="Shipped with the platform")
    cidrs = models.JSONField(default=list, blank=True)
    fetched_at = models.DateTimeField(null=True, blank=True)
    error = models.TextField(blank=True)


class TrafficServerState(TimeStamped):
    """How the last collection on a server went: the Traffic page says which servers do not report."""

    class Status(models.TextChoices):
        OK = "ok", "Every site read"
        PARTIAL = "partial", "Some sites not read"
        FAILED = "failed", "Not reached"

    server = models.OneToOneField("infra.Server", related_name="traffic_state", on_delete=models.CASCADE)
    status = models.CharField(max_length=10, choices=Status.choices, blank=True)
    collected_at = models.DateTimeField(null=True, blank=True, help_text="Last collection that read every site")
    attempted_at = models.DateTimeField(null=True, blank=True)
    error = models.TextField(blank=True)
    duration_ms = models.PositiveIntegerField(null=True, blank=True)
    sites = models.PositiveIntegerField(default=0)
    failed_sites = models.PositiveIntegerField(default=0)
    logs_bytes = models.BigIntegerField(null=True, blank=True, help_text="The sites' access logs on the server")
    backlog = models.PositiveIntegerField(default=0, help_text="Sites with more log than one collection reads")
