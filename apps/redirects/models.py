"""Redirect Manager: HTTP redirects of the sites, kept here and served by each site's own Caddy snippet.

A rule is data until it is deployed. What the site serves is each rule's `live` copy (the rule as its last
deploy put it there): the snippet (apps.deploy.caddy.caddy_site_config) is rendered from those, so a release
deploy or a Crawler Access apply writes exactly what is live, and an edit, a disable or a delete changes the site
only when it is deployed. A deploy writes the site's snippet again through the deployer (kept, validated,
reloaded; put back on a refusal), then asks every rule on the live site.
"""

from django.conf import settings
from django.db import models

from apps.core.models import TimeStamped


class RedirectSettings(TimeStamped):
    """One row, edited by admins on the Redirects page."""

    allow_external = models.BooleanField(default=True, help_text="A destination may be another site (http/https)")
    test_external = models.BooleanField(
        default=False, help_text="The tester follows a redirect to another site (its address checked first)"
    )
    max_hops = models.PositiveSmallIntegerField(default=5, help_text="Redirects the tester follows at most")
    verify_after_deploy = models.BooleanField(default=True, help_text="Ask every rule on the live site after a deploy")

    @classmethod
    def current(cls) -> "RedirectSettings":
        return cls.objects.get_or_create(pk=1)[0]


class RedirectRule(TimeStamped):
    class Status(models.IntegerChoices):
        MOVED_PERMANENTLY = 301, "301 Moved Permanently"
        FOUND = 302, "302 Found"
        TEMPORARY = 307, "307 Temporary Redirect"
        PERMANENT = 308, "308 Permanent Redirect"

    class Match(models.TextChoices):
        EXACT = "exact", "Exact"
        PREFIX = "prefix", "Prefix (the rest of the path is kept)"

    class Query(models.TextChoices):
        PRESERVE = "preserve", "Preserve the request's query"
        DROP = "drop", "Drop it"
        EXPLICIT = "explicit", "The destination's own query"

    class State(models.TextChoices):
        DRAFT = "draft", "Draft"
        VALIDATED = "validated", "Validated"
        PENDING = "pending", "Pending deploy"
        DEPLOYING = "deploying", "Deploying"
        ACTIVE = "active", "Active"
        FAILED = "failed", "Failed"
        DISABLED = "disabled", "Disabled"

    site = models.ForeignKey("sites.Site", related_name="redirects", on_delete=models.CASCADE)
    source_host = models.CharField(max_length=253, blank=True, help_text="Empty: the site's own host")
    source_path = models.CharField(max_length=1000, help_text="Decoded path, e.g. /old page/ (not %20)")
    source_query = models.CharField(
        max_length=1000, blank=True, help_text="Exact rules: the query the request must carry (any order)"
    )
    destination_url = models.CharField(max_length=2000, help_text="A path on the site or an http(s) URL")
    status_code = models.PositiveSmallIntegerField(choices=Status.choices, default=Status.MOVED_PERMANENTLY)
    match_type = models.CharField(max_length=6, choices=Match.choices, default=Match.EXACT)
    query_policy = models.CharField(max_length=8, choices=Query.choices, default=Query.PRESERVE)
    enabled = models.BooleanField(default=True)
    state = models.CharField(max_length=10, choices=State.choices, default=State.DRAFT, db_index=True)
    description = models.CharField(max_length=500, blank=True)
    origin = models.CharField(max_length=40, blank=True, help_text="manual, csv, ai_rename, wayback, publishing…")
    created_by = models.ForeignKey(settings.AUTH_USER_MODEL, null=True, blank=True, related_name="+",
                                   on_delete=models.SET_NULL)  # fmt: skip
    issues = models.JSONField(default=list, blank=True, help_text="The last validation's findings")
    error = models.TextField(blank=True)
    live = models.JSONField(null=True, blank=True, help_text="The rule as its last deploy put it on the site")
    remove_on_deploy = models.BooleanField(default=False, help_text="Deleted: gone from the site at the next deploy")
    deployed_at = models.DateTimeField(null=True, blank=True)

    class Meta:
        ordering = ["site", "source_path", "source_query"]
        indexes = [models.Index(fields=["site", "state"])]
        constraints = [
            models.UniqueConstraint(
                fields=["site", "source_host", "source_path", "source_query", "match_type"], name="uniq_redirect_source"
            ),  # fmt: skip
        ]

    def __str__(self):
        return f"{self.source} → {self.destination_url}"

    @property
    def source(self) -> str:
        return self.source_path + (f"?{self.source_query}" if self.source_query else "")


class RedirectImportBatch(TimeStamped):
    class Mode(models.TextChoices):
        SKIP = "skip", "Skip existing"
        UPDATE = "update", "Update existing"

    class Status(models.TextChoices):
        PREVIEWED = "previewed", "Previewed"
        APPLIED = "applied", "Applied"
        DISCARDED = "discarded", "Discarded"

    site = models.ForeignKey("sites.Site", related_name="redirect_imports", on_delete=models.CASCADE)
    filename = models.CharField(max_length=255, blank=True)
    mode = models.CharField(max_length=6, choices=Mode.choices, default=Mode.SKIP)
    rows = models.JSONField(default=list, help_text="Every row as read and checked: what the preview shows")
    total_rows = models.PositiveIntegerField(default=0)
    valid_rows = models.PositiveIntegerField(default=0)
    invalid_rows = models.PositiveIntegerField(default=0)
    applied_rows = models.PositiveIntegerField(default=0)
    status = models.CharField(max_length=10, choices=Status.choices, default=Status.PREVIEWED)
    created_by = models.ForeignKey(settings.AUTH_USER_MODEL, null=True, blank=True, related_name="+",
                                   on_delete=models.SET_NULL)  # fmt: skip


class RedirectRevision(models.Model):
    """What a site's redirects were after a deploy that went live: the rules and the snippet. A rollback deploys
    an earlier one's rules again."""

    site = models.ForeignKey("sites.Site", related_name="redirect_revisions", on_delete=models.CASCADE)
    snapshot = models.JSONField(help_text="The live rules: [{source, destination, status, match, query}]")
    config = models.TextField(blank=True, help_text="The site's Caddy snippet as written")
    created_by = models.ForeignKey(settings.AUTH_USER_MODEL, null=True, blank=True, related_name="+",
                                   on_delete=models.SET_NULL)  # fmt: skip
    created_at = models.DateTimeField(auto_now_add=True)
    deployment = models.ForeignKey("core.Job", null=True, blank=True, related_name="+", on_delete=models.SET_NULL)
    note = models.CharField(max_length=200, blank=True)

    class Meta:
        ordering = ["-created_at", "-pk"]


class RedirectCheck(models.Model):
    """One rule asked on the live site (after a deploy, or by the Test button)."""

    rule = models.ForeignKey(RedirectRule, related_name="checks", on_delete=models.CASCADE)
    url = models.CharField(max_length=2100)
    observed_status = models.PositiveSmallIntegerField(null=True, blank=True)
    observed_location = models.CharField(max_length=2100, blank=True)
    final_url = models.CharField(max_length=2100, blank=True)
    final_status = models.PositiveSmallIntegerField(null=True, blank=True)
    chain = models.JSONField(default=list, blank=True, help_text="[{url, status, location}] hop by hop")
    hops = models.PositiveSmallIntegerField(default=0)
    ok = models.BooleanField(default=False)
    result = models.CharField(max_length=500, blank=True)
    checked_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        ordering = ["-checked_at", "-pk"]
