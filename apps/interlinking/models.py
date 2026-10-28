"""Internal Linking Engine: links between the pages of one site, found, proposed and put into the pages' text.

What is read is the site's live release on disk (apps.interlinking.crawl): exactly what its node serves. What is
changed is a page's text through its content source (apps.cms.sources), as the Content editor changes it: a new
revision, published by the same publish (and so the same release or redeploy) as any other edit. Nothing here
calls a language model: the AI settings are the switches of an optional fallback that is off and not built yet.
"""

from decimal import Decimal

from django.conf import settings
from django.db import models
from django.db.models import Q

from apps.core.models import TimeStamped

DEFAULT_WEIGHTS = {"title": 0.25, "headings": 0.25, "content": 0.2, "keywords": 0.2, "slug": 0.1}
ANCHOR_TYPES = ("exact", "partial", "branded", "natural", "custom")
DEFAULT_STRIP_QUERY = ["utm_", "gclid", "fbclid", "yclid", "mc_cid", "mc_eid", "_ga"]


def _weights():
    return dict(DEFAULT_WEIGHTS)


def _anchor_types():
    return ["exact", "partial", "natural", "branded"]


def _strip_query():
    return list(DEFAULT_STRIP_QUERY)


class InterlinkSettings(TimeStamped):
    """A site's rules for its internal links. Conservative by default: a few links a run, a page's text never
    crowded, drafts only (the operator publishes)."""

    class Mode(models.TextChoices):
        ANALYZE = "analyze", "Analyze: report only"
        SUGGEST = "suggest", "Suggest: proposals wait for approval"
        AUTO = "auto", "Auto: safe proposals applied"

    class Publish(models.TextChoices):
        DRAFT = "draft", "Leave the edits as drafts (published from Content)"
        PUBLISH = "publish", "Publish them (only someone with the publish right)"

    site = models.OneToOneField("sites.Site", related_name="interlink_settings", on_delete=models.CASCADE)
    enabled = models.BooleanField(default=True)
    mode = models.CharField(max_length=8, choices=Mode.choices, default=Mode.SUGGEST)
    max_links_per_run = models.PositiveSmallIntegerField(default=10)
    max_links_per_source = models.PositiveSmallIntegerField(default=2, help_text="New links one page gets a run")
    max_links_per_target = models.PositiveSmallIntegerField(default=3, help_text="New links to one page a run")
    max_content_links = models.PositiveSmallIntegerField(
        default=20, help_text="A page whose text links this many times already gets no more"
    )
    min_score = models.FloatField(default=0.2, help_text="0–1: a target scoring less is not proposed")
    auto_min_score = models.FloatField(default=0.35, help_text="Auto applies only proposals scoring this or more")
    weights = models.JSONField(default=_weights, help_text="Signal → weight (normalised to 1)")
    anchor_types = models.JSONField(default=_anchor_types, help_text="Allowed anchor types, in order of preference")
    anchor_repeat_share = models.FloatField(
        default=0.5, help_text="Warn when one anchor is more than this share of a page's inbound links"
    )
    include_paths = models.JSONField(default=list, blank=True, help_text="Path prefixes; empty = the whole site")
    exclude_paths = models.JSONField(default=list, blank=True, help_text="Path prefixes never linked from or to")
    page_types = models.JSONField(default=list, blank=True, help_text="Page types linked; empty = all")
    strip_query = models.JSONField(
        default=_strip_query, blank=True, help_text="Query parameters (or prefixes) that do not make another page"
    )
    min_inbound = models.PositiveSmallIntegerField(default=2, help_text="Fewer inbound links: reported")
    max_outbound = models.PositiveSmallIntegerField(default=120, help_text="More outbound links: reported")
    max_depth = models.PositiveSmallIntegerField(default=4, help_text="Clicks from the home page: deeper is reported")
    link_noindex = models.BooleanField(default=False, help_text="Propose links to noindex pages")
    rescan_hours = models.PositiveIntegerField(default=24, help_text="An unchanged page is parsed again after this")
    schedule_hours = models.PositiveIntegerField(
        default=0, help_text="A run in the site's mode every this many hours (0: only when asked)"
    )
    publish = models.CharField(max_length=8, choices=Publish.choices, default=Publish.DRAFT)
    # the optional AI fallback (not built: Phase 5). Off; a run's budget is zero calls.
    ai_enabled = models.BooleanField(default=False)
    ai_max_calls_per_run = models.PositiveSmallIntegerField(default=0)
    ai_max_cost_per_run = models.DecimalField(max_digits=8, decimal_places=4, default=Decimal("0"))
    ai_max_tokens_per_call = models.PositiveIntegerField(default=800)
    ai_batch_size = models.PositiveSmallIntegerField(default=5)
    ai_cache_enabled = models.BooleanField(default=True)
    ai_fallback_only = models.BooleanField(default=True)

    def __str__(self):
        return f"Internal linking of {self.site}"

    @classmethod
    def of(cls, site) -> "InterlinkSettings":
        return cls.objects.get_or_create(site=site)[0]

    def normalized_weights(self) -> dict[str, float]:
        raw = {k: max(0.0, float((self.weights or {}).get(k, 0) or 0)) for k in DEFAULT_WEIGHTS}
        total = sum(raw.values()) or 1.0
        return {k: v / total for k, v in raw.items()}


class LinkRun(TimeStamped):
    """One run of the engine on a site: a scan and its report, proposals made, links applied, or a rollback."""

    class Kind(models.TextChoices):
        ANALYZE = "analyze", "Analyze"
        SUGGEST = "suggest", "Suggest"
        AUTO = "auto", "Auto"
        APPLY = "apply", "Apply approved"
        ROLLBACK = "rollback", "Rollback"

    class Status(models.TextChoices):
        RUNNING = "running", "Running"
        DONE = "done", "Done"
        FAILED = "failed", "Failed"
        CANCELLED = "cancelled", "Cancelled"

    site = models.ForeignKey("sites.Site", related_name="link_runs", on_delete=models.CASCADE)
    kind = models.CharField(max_length=10, choices=Kind.choices)
    dry_run = models.BooleanField(default=False)
    status = models.CharField(max_length=12, choices=Status.choices, default=Status.RUNNING)
    job = models.ForeignKey("core.Job", null=True, blank=True, related_name="+", on_delete=models.SET_NULL)
    started_by = models.ForeignKey(settings.AUTH_USER_MODEL, null=True, blank=True, related_name="+",
                                   on_delete=models.SET_NULL)  # fmt: skip
    release = models.CharField(max_length=32, blank=True, help_text="The release that was read")
    stats = models.JSONField(default=dict, blank=True)
    issues = models.JSONField(default=list, blank=True, help_text="The graph's problems: [{code, severity, …}]")
    result = models.JSONField(default=dict, blank=True, help_text="What an apply or a rollback did, page by page")
    error = models.TextField(blank=True)
    rolled_back = models.ForeignKey("self", null=True, blank=True, related_name="+", on_delete=models.SET_NULL,
                                    help_text="A rollback run: the run it undid")  # fmt: skip
    ai_calls = models.PositiveIntegerField(default=0)
    ai_cost_usd = models.DecimalField(max_digits=10, decimal_places=6, default=Decimal("0"))
    finished_at = models.DateTimeField(null=True, blank=True)

    class Meta:
        ordering = ["-created_at", "-pk"]

    def __str__(self):
        return f"{self.site} {self.kind} #{self.pk}"


class LinkPage(models.Model):
    """A page of the site's live release as the last scan read it."""

    site = models.ForeignKey("sites.Site", related_name="link_pages", on_delete=models.CASCADE)
    path = models.CharField(max_length=1000, help_text='Normalised URL path: "/", "/about/", "/page.html"')
    file = models.CharField(max_length=1000)
    canonical = models.CharField(max_length=1000, blank=True, help_text="Its canonical path, when another page")
    noindex = models.BooleanField(default=False)
    title = models.CharField(max_length=500, blank=True)
    description = models.TextField(blank=True)
    h1 = models.CharField(max_length=500, blank=True)
    headings = models.JSONField(default=list, blank=True, help_text="[[level, text]] of H1–H4")
    terms = models.JSONField(default=dict, blank=True, help_text="Stem → count of the main text (the commonest)")
    keywords = models.JSONField(default=list, blank=True, help_text="The page's SEO keywords, when it has any")
    words = models.PositiveIntegerField(default=0)
    lang = models.CharField(max_length=10, blank=True)
    page_type = models.CharField(max_length=20, blank=True)
    in_sitemap = models.BooleanField(default=False)
    editable = models.BooleanField(default=False, help_text="Its text can be changed through its content source")
    content_hash = models.CharField(max_length=64)
    inbound = models.PositiveIntegerField(default=0)
    content_inbound = models.PositiveIntegerField(default=0, help_text="Inbound links from other pages' text")
    outbound = models.PositiveIntegerField(default=0)
    content_outbound = models.PositiveIntegerField(default=0)
    external_links = models.PositiveIntegerField(default=0)
    depth = models.PositiveSmallIntegerField(null=True, blank=True, help_text="Clicks from the home page")
    scanned_at = models.DateTimeField()

    class Meta:
        ordering = ["site", "path"]
        constraints = [models.UniqueConstraint(fields=["site", "path"], name="uniq_link_page")]

    def __str__(self):
        return f"{self.site} {self.path}"


class LinkEdge(models.Model):
    """Internal links of a page, one row per (target, anchor, place): `count` times on the page."""

    site = models.ForeignKey("sites.Site", related_name="link_edges", on_delete=models.CASCADE)
    source = models.ForeignKey(LinkPage, related_name="out_edges", on_delete=models.CASCADE)
    target_path = models.CharField(max_length=1000, help_text="As linked, normalised")
    target = models.ForeignKey(LinkPage, null=True, blank=True, related_name="in_edges", on_delete=models.SET_NULL,
                               help_text="The page it ends on (after redirects), if the site has it")  # fmt: skip
    anchor = models.CharField(max_length=300, blank=True)
    in_main = models.BooleanField(default=True, help_text="In the page's main region by its markup")
    in_content = models.BooleanField(
        default=True, help_text="In the page's text: in the main region and not the site's template (on most pages)"
    )
    rel = models.CharField(max_length=100, blank=True)
    status = models.PositiveSmallIntegerField(null=True, blank=True, help_text="200, 301…, 404 as the release serves")
    hops = models.PositiveSmallIntegerField(default=0)
    final_path = models.CharField(max_length=1000, blank=True)
    count = models.PositiveSmallIntegerField(default=1)

    class Meta:
        indexes = [models.Index(fields=["site", "target_path"])]

    def __str__(self):
        return f"{self.source.path} → {self.target_path}"


ACTIVE = ("proposed", "approved", "applied")


class LinkSuggestion(TimeStamped):
    class Status(models.TextChoices):
        PROPOSED = "proposed", "Proposed"
        APPROVED = "approved", "Approved"
        REJECTED = "rejected", "Rejected"
        APPLIED = "applied", "Applied"
        FAILED = "failed", "Failed"
        ROLLED_BACK = "rolled_back", "Rolled back"

    site = models.ForeignKey("sites.Site", related_name="link_suggestions", on_delete=models.CASCADE)
    run = models.ForeignKey(LinkRun, related_name="suggestions", on_delete=models.CASCADE)
    source_path = models.CharField(max_length=1000)
    target_path = models.CharField(max_length=1000)
    anchor = models.CharField(max_length=300)
    anchor_type = models.CharField(max_length=10)
    context = models.TextField(blank=True, help_text="The sentence the anchor is in")
    score = models.FloatField()
    signals = models.JSONField(default=dict, help_text="Signal → its share of the score")
    reasons = models.JSONField(default=list, help_text="Why, in words")
    warnings = models.JSONField(default=list, blank=True)
    status = models.CharField(max_length=12, choices=Status.choices, default=Status.PROPOSED, db_index=True)
    error = models.TextField(blank=True)
    decided_by = models.ForeignKey(settings.AUTH_USER_MODEL, null=True, blank=True, related_name="+",
                                   on_delete=models.SET_NULL)  # fmt: skip
    decided_at = models.DateTimeField(null=True, blank=True)
    applied_run = models.ForeignKey(LinkRun, null=True, blank=True, related_name="applied",
                                    on_delete=models.SET_NULL)  # fmt: skip
    applied_at = models.DateTimeField(null=True, blank=True)
    change = models.JSONField(default=dict, blank=True, help_text="{kind, before, after, href}: the revisions")

    class Meta:
        ordering = ["-score", "pk"]
        constraints = [
            models.UniqueConstraint(fields=["site", "source_path", "target_path"], condition=Q(status__in=ACTIVE),
                                    name="uniq_active_link_suggestion"),
        ]  # fmt: skip

    def __str__(self):
        return f"{self.source_path} → {self.target_path} ({self.anchor})"
