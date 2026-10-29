"""Crawler access: one platform-wide registry of User-Agent rules, per-site overrides, A/B experiments.

The policy lives here, apart from the site's look (apps.builder.look): the look decides how a site's files
and headers read, this decides which automated clients a site answers and how. Both end up in the same
per-site Caddy snippet (apps.deploy.caddy). Nothing blocks by default: a rule does something only after an
admin enables it, and search engines are never answered instead of the site (see .policy).
"""

import hashlib
import secrets

from django.conf import settings
from django.db import models

from apps.core.models import TimeStamped


def new_experiment_seed() -> str:
    return secrets.token_hex(8)


class Category(models.TextChoices):
    SEARCH_ENGINES = "search_engines", "Search Engines"
    SEO_ANALYTICS = "seo_analytics", "SEO Analytics"
    MONITORING = "monitoring", "Monitoring Services"
    GENERIC = "generic", "Generic Crawlers"
    CUSTOM = "custom", "Custom User-Agents"


class Action(models.TextChoices):
    ALLOW = "allow", "Allow"
    FORBID = "forbid", "403 Forbidden"
    THROTTLE = "throttle", "429 Too Many Requests"
    LOG = "log", "Log Only"
    NOT_FOUND = "not_found", "404 Not Found"
    GONE = "gone", "410 Gone"
    ERROR = "error", "500 Internal Server Error"
    UNAVAILABLE = "unavailable", "503 Service Unavailable"


# The HTTP status each answering action responds with, in the order they take precedence (403 before 429, as
# it always was); a response template for a status is used by the action with that status.
ACTION_STATUS = {
    Action.FORBID: 403,
    Action.GONE: 410,
    Action.NOT_FOUND: 404,
    Action.UNAVAILABLE: 503,
    Action.ERROR: 500,
    Action.THROTTLE: 429,
}
BLOCKING = tuple(ACTION_STATUS)
WITH_RETRY_AFTER = (Action.THROTTLE, Action.UNAVAILABLE)
# What a network rule may do: answer every request from its addresses, or log them first. Not 429: for a
# User-Agent rule it is a rate limit (with the plugin), and an address rule answering it flat would read the same.
NETWORK_ACTIONS = (Action.ALLOW, Action.LOG, Action.FORBID, Action.NOT_FOUND, Action.GONE, Action.ERROR,
                   Action.UNAVAILABLE)  # fmt: skip


class CrawlerRule(TimeStamped):
    """One User-Agent signature and what the platform does with it by default."""

    class Match(models.TextChoices):
        CONTAINS = "contains", "Contains (case-insensitive)"
        REGEX = "regex", "Regular expression (RE2 subset, case-insensitive)"

    name = models.CharField(max_length=80, unique=True)
    category = models.CharField(max_length=32, choices=Category.choices, db_index=True)
    pattern = models.CharField(max_length=200, help_text="Matched against the User-Agent header")
    match = models.CharField(max_length=16, choices=Match.choices, default=Match.CONTAINS)
    action = models.CharField(max_length=16, choices=Action.choices, default=Action.ALLOW)
    enabled = models.BooleanField(default=False, help_text="Off: the rule applies only where a site or test sets it")
    retry_after = models.PositiveIntegerField(default=3600, help_text="429 and 503: seconds in Retry-After")
    rate_events = models.PositiveIntegerField(default=60, help_text="429 with the rate_limit plugin: requests…")
    rate_window = models.PositiveIntegerField(default=60, help_text="…per this many seconds, per client address")
    sample_user_agent = models.CharField(
        max_length=300, blank=True, help_text="A real UA string of this client: probed after an apply"
    )
    notes = models.TextField(blank=True)
    created_by = models.ForeignKey(settings.AUTH_USER_MODEL, null=True, blank=True, related_name="+",
                                   on_delete=models.SET_NULL)  # fmt: skip

    class Meta:
        ordering = ["category", "name"]

    def __str__(self):
        return self.name


class SiteCrawlerOverride(TimeStamped):
    """This site answers this client differently from the platform default (whether the rule is on or not)."""

    site = models.ForeignKey("sites.Site", related_name="crawler_overrides", on_delete=models.CASCADE)
    rule = models.ForeignKey(CrawlerRule, related_name="overrides", on_delete=models.CASCADE)
    action = models.CharField(max_length=16, choices=Action.choices)

    class Meta:
        constraints = [models.UniqueConstraint(fields=["site", "rule"], name="uniq_site_crawler_override")]

    def __str__(self):
        return f"{self.site}: {self.rule} → {self.action}"


class NetworkRule(TimeStamped):
    """What the platform does with every request from a group of Network Sources, whatever its User-Agent.

    The group is read when a config is generated: its enabled sources' networks at that moment, so adding an
    address to the group makes the sites pending like any other change. Search engines' User-Agents are exempt,
    as everywhere (see apps.crawlers.policy)."""

    name = models.CharField(max_length=80, unique=True)
    group = models.CharField(max_length=80, db_index=True, help_text="A Network Sources group: its enabled networks")
    action = models.CharField(max_length=16, choices=Action.choices, default=Action.FORBID)
    enabled = models.BooleanField(default=False, help_text="Off: the rule applies only where a site sets it")
    retry_after = models.PositiveIntegerField(default=3600, help_text="503: seconds in Retry-After")
    notes = models.TextField(blank=True)
    created_by = models.ForeignKey(settings.AUTH_USER_MODEL, null=True, blank=True, related_name="+",
                                   on_delete=models.SET_NULL)  # fmt: skip

    class Meta:
        ordering = ["name"]

    def __str__(self):
        return self.name


class SiteNetworkOverride(TimeStamped):
    """This site answers this network rule's addresses differently from the platform default."""

    site = models.ForeignKey("sites.Site", related_name="network_overrides", on_delete=models.CASCADE)
    rule = models.ForeignKey(NetworkRule, related_name="overrides", on_delete=models.CASCADE)
    action = models.CharField(max_length=16, choices=Action.choices)

    class Meta:
        constraints = [models.UniqueConstraint(fields=["site", "rule"], name="uniq_site_network_override")]

    def __str__(self):
        return f"{self.site}: {self.rule} → {self.action}"


class AccessGate(TimeStamped):
    """Its sites are open only to the clients chosen here: bots by User-Agent (registry rules, any category, search
    engines too), published IP lists (apps.traffic BotRanges: Google's groups, Bing, OpenAI, any list by URL) and
    Network Sources groups (one's own addresses). Everyone else, people included, gets the template's answer; the
    platform's own address and the node itself always get through (health checks, verification, monitoring).

    It comes before every other rule of the site: who it lets in then meets the site's ordinary policy."""

    name = models.CharField(max_length=80, unique=True)
    enabled = models.BooleanField(default=True)
    rules = models.ManyToManyField(CrawlerRule, related_name="gates", blank=True,
                                   help_text="Let in by User-Agent")  # fmt: skip
    lists = models.ManyToManyField("traffic.BotRanges", related_name="gates", blank=True,
                                   help_text="Let in by address: published IP lists")  # fmt: skip
    groups = models.JSONField(default=list, blank=True, help_text="Let in by address: Network Sources groups")
    template = models.ForeignKey("ResponseTemplate", related_name="gates", on_delete=models.PROTECT,
                                 help_text="What everyone else gets (its status and page)")  # fmt: skip
    retry_after = models.PositiveIntegerField(default=3600, help_text="503: seconds in Retry-After")
    notes = models.TextField(blank=True)
    created_by = models.ForeignKey(settings.AUTH_USER_MODEL, null=True, blank=True, related_name="+",
                                   on_delete=models.SET_NULL)  # fmt: skip

    class Meta:
        ordering = ["name"]

    def __str__(self):
        return self.name


class GateSite(models.Model):
    """A site behind a gate: one gate a site at most."""

    gate = models.ForeignKey(AccessGate, related_name="site_links", on_delete=models.CASCADE)
    site = models.OneToOneField("sites.Site", related_name="access_gate", on_delete=models.CASCADE)

    def __str__(self):
        return f"{self.site} behind {self.gate}"


class SiteAccessState(TimeStamped):
    """What is on the site's server now, and the last working config before it (for a rollback)."""

    site = models.OneToOneField("sites.Site", related_name="access_state", on_delete=models.CASCADE)
    applied_hash = models.CharField(max_length=64, blank=True, help_text="Hash of the access part now applied")
    applied_config = models.TextField(blank=True)
    previous_config = models.TextField(blank=True, help_text="Last config that passed its health check before")
    applied_at = models.DateTimeField(null=True, blank=True)
    last_result = models.JSONField(default=dict, blank=True)
    log_offset = models.BigIntegerField(default=0, help_text="Bytes of the access log already read for metrics")

    def __str__(self):
        return f"Access state {self.site}"


class Experiment(TimeStamped):
    """Variants of how a fixed set of test clients is answered, each on its own group of sites.

    Every variant controls the same rules on sites picked the same way and is measured by the same code over
    the same time windows, so the groups differ only by the policy.
    """

    class Status(models.TextChoices):
        DRAFT = "draft", "Draft"
        RUNNING = "running", "Running"
        STOPPED = "stopped", "Stopped"

    class Environment(models.TextChoices):
        CONTROLLED = "controlled", "Controlled: test sources only"
        SANDBOX = "sandbox", "Sandbox: test servers only"
        ALL_TRAFFIC = "all_traffic", "All traffic (every client)"

    name = models.CharField(max_length=120, unique=True)
    hypothesis = models.TextField(blank=True)
    status = models.CharField(max_length=16, choices=Status.choices, default=Status.DRAFT, db_index=True)
    rules = models.ManyToManyField(CrawlerRule, related_name="experiments",
                                   help_text="The test clients: the only rules the variants change")  # fmt: skip
    sites = models.ManyToManyField("sites.Site", related_name="crawler_experiments", blank=True,
                                   help_text="The controlled group of sites split between the variants")  # fmt: skip
    # The default keeps what experiments always did; the UI proposes Controlled for new ones.
    environment = models.CharField(max_length=16, choices=Environment.choices, default=Environment.ALL_TRAFFIC)
    sources = models.ManyToManyField("NetworkSource", related_name="experiments", blank=True,
                                     help_text="Controlled: the variants answer only requests from these")  # fmt: skip
    seed = models.CharField(max_length=32, default=new_experiment_seed, help_text="Drives the split; kept for audit")
    started_at = models.DateTimeField(null=True, blank=True)
    stopped_at = models.DateTimeField(null=True, blank=True)
    created_by = models.ForeignKey(settings.AUTH_USER_MODEL, null=True, blank=True, related_name="+",
                                   on_delete=models.SET_NULL)  # fmt: skip

    class Meta:
        ordering = ["-created_at"]

    def __str__(self):
        return self.name

    def bucket(self, site_id: int) -> int:
        """0..9999, the same for the same seed and site: anyone can recompute where a site went and why."""
        return int(hashlib.sha256(f"{self.seed}:{site_id}".encode()).hexdigest()[:8], 16) % 10000


class ExperimentVariant(models.Model):
    experiment = models.ForeignKey(Experiment, related_name="variants", on_delete=models.CASCADE)
    key = models.CharField(max_length=8, help_text="A, B, C…")
    name = models.CharField(max_length=80, blank=True)
    action = models.CharField(max_length=16, choices=Action.choices, help_text="For every rule of the experiment")
    weight = models.PositiveSmallIntegerField(default=1)
    template = models.ForeignKey("ResponseTemplate", null=True, blank=True, related_name="variants",
                                 on_delete=models.PROTECT,
                                 help_text="Its answers' page; empty = the status's default")  # fmt: skip

    class Meta:
        ordering = ["experiment", "key"]
        constraints = [models.UniqueConstraint(fields=["experiment", "key"], name="uniq_experiment_variant")]

    def __str__(self):
        return f"{self.experiment} {self.key}"


class ExperimentAssignment(models.Model):
    """Which variant a site got, recorded once when the experiment starts."""

    experiment = models.ForeignKey(Experiment, related_name="assignments", on_delete=models.CASCADE)
    site = models.ForeignKey("sites.Site", related_name="crawler_assignments", on_delete=models.CASCADE)
    variant = models.ForeignKey(ExperimentVariant, related_name="assignments", on_delete=models.CASCADE)
    bucket = models.PositiveIntegerField()
    assigned_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        constraints = [models.UniqueConstraint(fields=["experiment", "site"], name="uniq_experiment_site")]

    def __str__(self):
        return f"{self.experiment}: {self.site} → {self.variant.key}"


class ExperimentSample(models.Model):
    """One collection over one site's new access-log lines, plus its server's load at that moment."""

    experiment = models.ForeignKey(Experiment, related_name="samples", on_delete=models.CASCADE)
    variant = models.ForeignKey(ExperimentVariant, related_name="samples", on_delete=models.CASCADE)
    site = models.ForeignKey("sites.Site", related_name="+", on_delete=models.CASCADE)
    collected_at = models.DateTimeField(auto_now_add=True, db_index=True)
    stats = models.JSONField(default=dict, help_text="see apps.crawlers.metrics.summarize")
    server_load = models.JSONField(default=dict, blank=True)

    class Meta:
        ordering = ["-collected_at"]


class Rollout(TimeStamped):
    """Applying the access policy to a set of sites: one canary server first, then waves of servers; the first
    failure halts it."""

    class Status(models.TextChoices):
        PENDING = "pending", "Pending"
        RUNNING = "running", "Running"
        SUCCEEDED = "succeeded", "Succeeded"
        HALTED = "halted", "Halted on a failure"

    reason = models.CharField(max_length=200)
    status = models.CharField(max_length=16, choices=Status.choices, default=Status.PENDING, db_index=True)
    site_ids = models.JSONField(default=list)
    batch_size = models.PositiveSmallIntegerField(default=10, help_text="Servers per wave after the canary")
    results = models.JSONField(default=dict, blank=True, help_text="{site_id: {...}}")
    created_by = models.ForeignKey(settings.AUTH_USER_MODEL, null=True, blank=True, related_name="+",
                                   on_delete=models.SET_NULL)  # fmt: skip
    finished_at = models.DateTimeField(null=True, blank=True)

    class Meta:
        ordering = ["-created_at"]

    def __str__(self):
        return f"Rollout #{self.pk} {self.reason}"


class NetworkSource(TimeStamped):
    """An address or network, in a named group: the operators' own (test clients, office, monitoring, lab) or
    someone else's (a crawler's published addresses).

    A source does nothing by itself: a controlled experiment answers its variants only to requests from its
    sources, a network rule answers every request from its group, and the simulator uses them to show what a
    client there would get."""

    class Purpose(models.TextChoices):
        TEST_CLIENT = "test_client", "Test client"
        MONITORING = "monitoring", "Own monitoring"
        OFFICE = "office", "Office / team"
        LAB = "lab", "Lab / staging"

    name = models.CharField(max_length=80)
    group = models.CharField(max_length=80, blank=True, db_index=True)
    purpose = models.CharField(max_length=16, choices=Purpose.choices, default=Purpose.TEST_CLIENT)
    cidr = models.CharField(max_length=64, unique=True, help_text="IPv4, IPv6 or a network in CIDR form, normalized")
    enabled = models.BooleanField(default=True)
    notes = models.TextField(blank=True)
    created_by = models.ForeignKey(settings.AUTH_USER_MODEL, null=True, blank=True, related_name="+",
                                   on_delete=models.SET_NULL)  # fmt: skip

    class Meta:
        ordering = ["group", "name", "cidr"]

    def __str__(self):
        return f"{self.name} ({self.cidr})"


class ResponseTemplate(TimeStamped):
    """The page an answering action responds with, for one HTTP status. Its content lives in versions; the
    current one is what configs are generated from. One template per status may be that status's default."""

    class Status(models.IntegerChoices):
        FORBIDDEN = 403, "403 Forbidden"
        NOT_FOUND = 404, "404 Not Found"
        GONE = 410, "410 Gone"
        TOO_MANY = 429, "429 Too Many Requests"
        ERROR = 500, "500 Internal Server Error"
        UNAVAILABLE = 503, "503 Service Unavailable"

    name = models.CharField(max_length=80, unique=True)
    status = models.PositiveSmallIntegerField(choices=Status.choices)
    description = models.CharField(max_length=300, blank=True)
    is_default = models.BooleanField(default=False, help_text="Used for every answer with this status")
    builtin = models.BooleanField(default=False, help_text="Shipped with the platform")
    current = models.ForeignKey("ResponseTemplateVersion", null=True, blank=True, related_name="+",
                                on_delete=models.SET_NULL)  # fmt: skip
    created_by = models.ForeignKey(settings.AUTH_USER_MODEL, null=True, blank=True, related_name="+",
                                   on_delete=models.SET_NULL)  # fmt: skip

    class Meta:
        ordering = ["status", "name"]
        constraints = [models.UniqueConstraint(fields=["status"], condition=models.Q(is_default=True),
                                               name="one_default_template_per_status")]  # fmt: skip

    def __str__(self):
        return f"{self.name} ({self.status})"


class ResponseTemplateVersion(models.Model):
    """One saved state of a template; never changed afterwards, so any of them can be made current again."""

    template = models.ForeignKey(ResponseTemplate, related_name="versions", on_delete=models.CASCADE)
    number = models.PositiveIntegerField()
    html = models.TextField()
    css = models.TextField(blank=True)
    headers = models.JSONField(default=dict, blank=True, help_text="{name: value}, added to the response")
    note = models.CharField(max_length=200, blank=True)
    created_by = models.ForeignKey(settings.AUTH_USER_MODEL, null=True, blank=True, related_name="+",
                                   on_delete=models.SET_NULL)  # fmt: skip
    created_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        ordering = ["template", "-number"]
        constraints = [models.UniqueConstraint(fields=["template", "number"], name="uniq_template_version")]

    def __str__(self):
        return f"{self.template.name} v{self.number}"
