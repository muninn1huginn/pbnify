"""Publishing: new articles on a live site, on a schedule, so it keeps growing after it was launched.

A plan per site says how often and how; each post is one article, written ahead of its date and published by a
redeploy of the site (apps.publishing.overlay adds the published posts to every build, like Link Placement adds
its pages). Topics come from a cheap research of Google's own suggestions (related searches, People also ask),
kept as ideas until a post takes one.
"""

from django.conf import settings
from django.db import models

from apps.core.models import TimeStamped


class PublishingPlan(TimeStamped):
    class Research(models.TextChoices):
        NONE = "none", "Claude only (no DataForSEO)"
        SERP = "serp", "Google's suggestions (≈ $0.002 a call)"
        VOLUMES = "volumes", "Suggestions and search volumes"

    class Home(models.TextChoices):
        LIST = "list", "A list of links"
        PARAGRAPHS = "paragraphs", "A paragraph for each"
        SINGLE = "single", "The newest in a paragraph"

    class Nav(models.TextChoices):
        FOOTER = "footer", "Footer"
        HEADER = "header", "Header"
        NONE = "none", "Not in a menu"

    site = models.OneToOneField("sites.Site", related_name="publishing_plan", on_delete=models.CASCADE)
    enabled = models.BooleanField(default=False)
    posts_per_month = models.PositiveSmallIntegerField(default=4, help_text="1–30; the dates vary around the mean")
    words = models.PositiveSmallIntegerField(default=900, help_text="Words an article aims at")
    review = models.BooleanField(default=False, help_text="Hold each post for an admin's approval")
    research = models.CharField(max_length=8, choices=Research.choices, default=Research.SERP)
    seeds = models.JSONField(default=list, blank=True, help_text="Topics to explore; empty: the site's topic")
    country = models.CharField(max_length=2, blank=True, help_text="ISO 3166 for Google's results; empty: the locale's")
    model = models.CharField(max_length=64, blank=True, help_text="Empty: the Claude account's model")
    monthly_budget_usd = models.DecimalField(max_digits=8, decimal_places=2, default=5)
    # How the posts are linked: their own section (hub), the newest on the home page, the hub in a menu. The
    # wording is the site's language (Claude's, on the first research); the hub's address one free of these.
    hub_path = models.CharField(max_length=60, blank=True, help_text="Empty: chosen on the first publish")
    hub_title = models.CharField(max_length=80, blank=True)
    latest_heading = models.CharField(max_length=80, blank=True)
    # How the posts are linked differs from site to site (linking.varied: chosen when the plan is made), so the
    # network leaves no common trace: a menu link or none, the home page's list, paragraphs or one paragraph.
    home_latest = models.PositiveSmallIntegerField(default=4, help_text="Newest posts on the home page; 0: none")
    home_style = models.CharField(max_length=10, choices=Home.choices, default=Home.LIST)
    home_heading = models.BooleanField(default=True, help_text="A heading over the newest posts on the home page")
    home_hub_link = models.BooleanField(default=True, help_text="A link to the articles section on the home page")
    nav = models.CharField(max_length=8, choices=Nav.choices, default=Nav.FOOTER)
    seed_cursor = models.PositiveIntegerField(default=0, help_text="The next seed a research explores")

    def __str__(self):
        return f"{self.site} ({self.posts_per_month}/month)"


class TopicIdea(models.Model):
    """A phrase people search for, from a research: what a post can be about. Used once."""

    class Source(models.TextChoices):
        RELATED = "related", "Related search"
        QUESTION = "question", "People also ask"
        CLAUDE = "claude", "Claude"

    plan = models.ForeignKey(PublishingPlan, related_name="ideas", on_delete=models.CASCADE)
    phrase = models.CharField(max_length=200)
    key = models.CharField(max_length=200, help_text="The phrase's stems: the same idea twice is one")
    source = models.CharField(max_length=8, choices=Source.choices)
    seed = models.CharField(max_length=200, blank=True, help_text="What the research looked up")
    volume = models.PositiveIntegerField(null=True, blank=True)
    questions = models.JSONField(default=list, blank=True, help_text="People also ask next to it, for the FAQ")
    rejected = models.CharField(max_length=200, blank=True, help_text="Why it will not be used")
    created_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        constraints = [models.UniqueConstraint(fields=["plan", "key"], name="uniq_publishing_idea")]
        ordering = ["created_at"]

    def __str__(self):
        return self.phrase


class Post(TimeStamped):
    class Status(models.TextChoices):
        PLANNED = "planned", "Planned"  # a date, no text yet
        WRITING = "writing", "Being written"
        REVIEW = "review", "Waiting for review"
        SCHEDULED = "scheduled", "Scheduled"  # written (and approved): goes out on its date
        PUBLISHED = "published", "Published"  # in the site's builds
        FAILED = "failed", "Failed"
        SKIPPED = "skipped", "Skipped"  # taken out by an admin (out of the site if it was in)

    plan = models.ForeignKey(PublishingPlan, related_name="posts", on_delete=models.CASCADE)
    site = models.ForeignKey("sites.Site", related_name="posts", on_delete=models.CASCADE)
    status = models.CharField(max_length=10, choices=Status.choices, default=Status.PLANNED, db_index=True)
    publish_at = models.DateTimeField(db_index=True)
    idea = models.ForeignKey(TopicIdea, null=True, blank=True, related_name="+", on_delete=models.SET_NULL)
    keyword = models.CharField(max_length=200, blank=True)
    path = models.CharField(max_length=200, blank=True, help_text="/hub/slug/")
    title = models.CharField(max_length=200, blank=True)
    meta_description = models.CharField(max_length=300, blank=True)
    summary = models.TextField(blank=True, help_text="For the hub and the home page's list")
    blocks = models.JSONField(default=list, blank=True, help_text="heading / paragraph / list, plain text")
    links = models.JSONField(default=list, blank=True, help_text='[{"anchor", "path"}]: to the site\'s own pages')
    words = models.PositiveIntegerField(default=0)
    model = models.CharField(max_length=64, blank=True)
    prompt_version = models.ForeignKey("aigen.PromptVersion", null=True, blank=True, related_name="+",
                                       on_delete=models.PROTECT)  # fmt: skip
    cost_usd = models.DecimalField(max_digits=10, decimal_places=6, default=0, help_text="Claude and DataForSEO")
    approved_by = models.ForeignKey(settings.AUTH_USER_MODEL, null=True, blank=True, related_name="+",
                                    on_delete=models.SET_NULL)  # fmt: skip
    approved_at = models.DateTimeField(null=True, blank=True)
    published_at = models.DateTimeField(null=True, blank=True, help_text="Put in the site's builds")
    live_at = models.DateTimeField(null=True, blank=True, help_text="Seen on the live site")
    error = models.TextField(blank=True)

    class Meta:
        ordering = ["publish_at", "pk"]
        indexes = [models.Index(fields=["site", "status"])]
        constraints = [
            models.UniqueConstraint(fields=["site", "path"], condition=~models.Q(path=""), name="uniq_post_path")
        ]

    def __str__(self):
        return self.title or f"post {self.publish_at:%Y-%m-%d}"

    @property
    def in_site(self) -> bool:
        return self.status == self.Status.PUBLISHED

    def url(self) -> str:
        return self.site.base_url + self.path if self.path else ""
