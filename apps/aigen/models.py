"""AI Generator: a site written by Claude from an operator's spec, published only after editorial approval.

A spec (what the operator asked for) is snapshotted into a run when it starts, so a run is reproducible: the
prompt versions, model, Look seed and design tokens it used are recorded on it. Pages carry immutable revisions;
an approval names one revision, and any later revision voids it. A release is the exact set of approved
revisions (and its hash) that may be built and deployed through the platform's usual deploy.
"""

import hashlib
import json

from django.conf import settings
from django.core.exceptions import ValidationError
from django.db import models, transaction
from django.utils import timezone

from apps.core.models import TimeStamped

MIN_PAGES, MAX_PAGES = 3, 100  # 3: home, about and the privacy policy


def content_hash(data) -> str:
    return hashlib.sha256(json.dumps(data, sort_keys=True, ensure_ascii=False).encode()).hexdigest()


class Immutable(Exception):
    pass


# --- prompts ------------------------------------------------------------------------------------------


class PromptPreset(TimeStamped):
    class Purpose(models.TextChoices):
        BLUEPRINT = "blueprint", "Site blueprint"
        CONTENT = "content", "Page content"
        TRANSLATION = "translation", "Translation"
        DESIGN = "design", "Design tokens"
        STRUCTURE = "structure", "Page structure (SEO)"
        SEO_BRIEF = "seo_brief", "SEO brief"
        # Link Placement Manager (apps.linkplacement), edited here like the others
        LINK_HOMEPAGE = "link_homepage", "Link placement: home page"
        LINK_EXISTING_PAGE = "link_existing_page", "Link placement: existing page"
        LINK_NEW_PAGE = "link_new_page", "Link placement: new page"
        # Publishing (apps.publishing)
        PUBLISHING_ARTICLE = "publishing_article", "Publishing: a new article"
        PUBLISHING_IDEAS = "publishing_ideas", "Publishing: article topics"
        # Website Migration (apps.migration); its text translation also translates a designed AI page
        # (apps.aigen.services.layout)
        MIGRATION_TRANSLATE = "migration_translate", "Translation, text by text: a migrated site, a designed page"
        MIGRATION_REWRITE = "migration_rewrite", "Migration: rewrite a block"
        # AI Site Editor (apps.aieditor)
        SITE_EDIT = "site_edit", "AI Site Editor: change a page"
        # Visual Editor's assistant (apps.visualeditor.assistant)
        VISUAL_EDIT = "visual_edit", "Visual Editor: change the page's blocks and styles"
        # A restored site's own CSS (apps.cms.sitecss_ai)
        SITE_CSS_EDIT = "site_css_edit", "Content: a restored site's CSS changed"
        # An AI site's design tokens (apps.visualeditor.design_ai)
        DESIGN_EDIT = "design_edit", "Visual Editor: the design system changed"

    slug = models.SlugField(max_length=64, unique=True)
    purpose = models.CharField(max_length=32, choices=Purpose.choices, unique=True)
    description = models.TextField(blank=True)
    is_active = models.BooleanField(default=True)

    class Meta:
        ordering = ["purpose"]

    def __str__(self):
        return self.slug

    def published(self) -> "PromptVersion | None":
        return self.versions.filter(status=PromptVersion.Status.PUBLISHED).order_by("-number").first()


class PromptVersion(models.Model):
    """One immutable version of a prompt. Only its status moves (draft → published → retired)."""

    class Status(models.TextChoices):
        DRAFT = "draft", "Draft"
        PUBLISHED = "published", "Published"
        RETIRED = "retired", "Retired"

    preset = models.ForeignKey(PromptPreset, related_name="versions", on_delete=models.CASCADE)
    number = models.PositiveIntegerField()
    system = models.TextField(help_text="System prompt: stable, cached")
    template = models.TextField(help_text="User message; {placeholders} are filled from the run")
    checksum = models.CharField(max_length=64, editable=False)
    changelog = models.TextField(blank=True)
    fixture = models.JSONField(default=dict, blank=True, help_text="Sample input for the Test button")
    status = models.CharField(max_length=16, choices=Status.choices, default=Status.DRAFT)
    created_by = models.ForeignKey(
        settings.AUTH_USER_MODEL, null=True, blank=True, related_name="+", on_delete=models.SET_NULL
    )
    created_at = models.DateTimeField(default=timezone.now)
    published_by = models.ForeignKey(
        settings.AUTH_USER_MODEL, null=True, blank=True, related_name="+", on_delete=models.SET_NULL
    )
    published_at = models.DateTimeField(null=True, blank=True)

    IMMUTABLE = ("preset_id", "number", "system", "template", "checksum", "fixture")

    class Meta:
        ordering = ["preset", "-number"]
        constraints = [models.UniqueConstraint(fields=["preset", "number"], name="uniq_prompt_version")]

    def __str__(self):
        return f"{self.preset.slug} v{self.number}"

    def save(self, *args, **kwargs):
        self.checksum = hashlib.sha256(f"{self.system}\x00{self.template}".encode()).hexdigest()
        if self.pk:
            old = PromptVersion.objects.get(pk=self.pk)
            if any(getattr(old, f) != getattr(self, f) for f in self.IMMUTABLE):
                raise Immutable("A prompt version never changes: create a new version")
        super().save(*args, **kwargs)


# --- spec and run ---------------------------------------------------------------------------------------


class GenerationSpec(TimeStamped):
    """What the operator asked for. Editable between runs; every run keeps its own snapshot."""

    class Builder(models.TextChoices):
        JINJA = "jinja", "Built-in (Jinja)"
        ASTRO = "astro", "Astro"
        HUGO = "hugo", "Hugo"

    class Length(models.TextChoices):
        SHORT = "short", "Short (~400 words)"
        MEDIUM = "medium", "Medium (~800 words)"
        LONG = "long", "Long (~1500 words)"

    site = models.OneToOneField("sites.Site", related_name="ai_spec", on_delete=models.CASCADE)
    owner = models.ForeignKey(settings.AUTH_USER_MODEL, null=True, related_name="+", on_delete=models.SET_NULL)
    brand_name = models.CharField(max_length=120)
    topic = models.CharField(max_length=200, help_text="Entered by the operator; never derived from the domain")
    subtopics = models.JSONField(default=list, blank=True)
    keywords = models.JSONField(
        default=list, blank=True, help_text="[{keyword, volume}]: the plan gives each page its own, one primary"
    )
    audience = models.TextField(blank=True)
    countries = models.JSONField(default=list, blank=True, help_text="ISO 3166 codes")
    content_policy = models.TextField(blank=True, help_text="House rules for the texts")
    facts = models.JSONField(default=dict, blank=True, help_text="Verified facts only: {fact: source}")
    contacts = models.JSONField(default=dict, blank=True, help_text="Real contacts only; empty = no contact page")
    legal_disclosures = models.TextField(blank=True, help_text="Shown in the footer of every page")
    primary_locale = models.CharField(max_length=35, default="uk-UA", help_text="BCP 47")
    extra_locales = models.JSONField(default=list, blank=True)
    x_default = models.BooleanField(default=True, help_text="x-default hreflang points at the primary locale")
    page_target = models.PositiveSmallIntegerField(default=10, help_text=f"Logical pages, {MIN_PAGES}–{MAX_PAGES}")
    page_mix = models.JSONField(default=dict, blank=True, help_text='{"article": 6, "category": 2, ...}; empty = auto')
    builder = models.CharField(max_length=8, choices=Builder.choices, default=Builder.JINJA)
    design_brief = models.TextField(
        blank=True, help_text="How the site should look; Claude designs it from this. Empty = the Look as it is"
    )
    header_buttons = models.JSONField(
        default=list, blank=True, help_text="[{label, href}]: the operator's header buttons; Claude only styles them"
    )
    model = models.CharField(max_length=64, blank=True, help_text="Empty = the account's default model")
    tone = models.CharField(max_length=200, blank=True)
    length = models.CharField(max_length=8, choices=Length.choices, default=Length.MEDIUM)
    forbidden_claims = models.TextField(blank=True, help_text="One per line: never state these")
    quality_threshold = models.PositiveSmallIntegerField(default=70, help_text="Minimum QA score, 0–100")
    budget_cap_usd = models.DecimalField(max_digits=10, decimal_places=2, default=20)
    review_blueprint = models.BooleanField(default=False, help_text="Stop after the plan for the operator to edit it")

    def __str__(self):
        return f"AI spec {self.site}"

    @property
    def locales(self) -> list[str]:
        return [self.primary_locale, *[loc for loc in self.extra_locales if loc != self.primary_locale]]

    def clean(self):
        from .validation import validate_spec

        errors = validate_spec(self)
        if errors:
            raise ValidationError(errors)


class GenerationRun(TimeStamped):
    class Status(models.TextChoices):
        QUEUED = "queued", "Queued"
        PLANNING = "planning", "Planning"
        AWAITING_BLUEPRINT = "awaiting_blueprint_review", "Blueprint review"
        AWAITING_STRUCTURE = "awaiting_structure_review", "Structure review"
        GENERATING = "generating", "Generating"
        DRAFT_READY = "draft_ready", "Draft ready"
        AWAITING_APPROVAL = "awaiting_approval", "Awaiting approval"
        READY_TO_DEPLOY = "ready_to_deploy", "Ready to deploy"
        DEPLOYED = "deployed", "Deployed"
        PAUSED = "paused", "Paused"
        PAUSED_BUDGET = "paused_budget", "Paused: budget"
        FAILED = "failed", "Failed"
        CANCELLED = "cancelled", "Cancelled"

    S = Status
    ACTIVE = (S.QUEUED, S.PLANNING, S.GENERATING)
    FINAL = (S.DEPLOYED, S.FAILED, S.CANCELLED)
    # plan → (blueprint review) → SEO → (structure review) → pages → draft → preview approval → ready → deployed
    TRANSITIONS = {
        S.QUEUED: {S.PLANNING, S.GENERATING, S.PAUSED, S.PAUSED_BUDGET, S.CANCELLED, S.FAILED},
        S.PLANNING: {S.AWAITING_BLUEPRINT, S.GENERATING, S.PAUSED, S.PAUSED_BUDGET, S.CANCELLED, S.FAILED},
        S.AWAITING_BLUEPRINT: {S.GENERATING, S.PLANNING, S.CANCELLED},
        S.GENERATING: {S.AWAITING_STRUCTURE, S.DRAFT_READY, S.PAUSED, S.PAUSED_BUDGET, S.CANCELLED, S.FAILED},
        S.AWAITING_STRUCTURE: {S.GENERATING, S.CANCELLED},
        S.DRAFT_READY: {S.AWAITING_APPROVAL, S.GENERATING, S.CANCELLED},
        S.AWAITING_APPROVAL: {S.READY_TO_DEPLOY, S.DRAFT_READY, S.GENERATING, S.CANCELLED},
        S.READY_TO_DEPLOY: {S.DEPLOYED, S.DRAFT_READY, S.GENERATING, S.CANCELLED},
        S.DEPLOYED: {S.DRAFT_READY, S.GENERATING},  # edits after publishing: new revisions
        S.PAUSED: {S.QUEUED, S.CANCELLED},
        S.PAUSED_BUDGET: {S.QUEUED, S.CANCELLED},
        S.FAILED: {S.QUEUED, S.CANCELLED},
        S.CANCELLED: set(),
    }

    site = models.ForeignKey("sites.Site", related_name="ai_runs", on_delete=models.CASCADE)
    spec = models.ForeignKey(GenerationSpec, related_name="runs", on_delete=models.CASCADE)
    snapshot = models.JSONField(help_text="The spec, prompt versions, model and Look seed this run used")
    status = models.CharField(max_length=32, choices=Status.choices, default=Status.QUEUED, db_index=True)
    idempotency_key = models.CharField(max_length=80, unique=True)
    started_by = models.ForeignKey(settings.AUTH_USER_MODEL, null=True, related_name="+", on_delete=models.SET_NULL)
    job = models.ForeignKey("core.Job", null=True, blank=True, related_name="+", on_delete=models.SET_NULL)
    error = models.TextField(blank=True)
    retry_count = models.PositiveSmallIntegerField(default=0, help_text="Transient failures in a row")
    pause_requested = models.BooleanField(default=False)
    cancel_requested = models.BooleanField(default=False)
    estimate = models.JSONField(default=dict, blank=True)
    cost_usd = models.DecimalField(max_digits=12, decimal_places=6, default=0)
    input_tokens = models.PositiveBigIntegerField(default=0)
    output_tokens = models.PositiveBigIntegerField(default=0)
    cache_read_tokens = models.PositiveBigIntegerField(default=0)
    cache_write_tokens = models.PositiveBigIntegerField(default=0)
    batch_id = models.CharField(max_length=100, blank=True, help_text="Message Batch in flight")
    batch_submitted_at = models.DateTimeField(null=True, blank=True)
    finished_at = models.DateTimeField(null=True, blank=True)

    class Meta:
        ordering = ["-created_at"]

    def __str__(self):
        return f"AI run #{self.pk} {self.site}"

    def transition(self, to: str, *, error: str = "") -> None:
        """Move to `to` if the state machine allows it (row-locked); raise otherwise."""
        with transaction.atomic():
            row = GenerationRun.objects.select_for_update().get(pk=self.pk)
            previous = row.status
            if to != row.status and to not in self.TRANSITIONS[row.status]:
                raise ValidationError(f"A run cannot go from {row.status} to {to}")
            row.status = to
            row.error = error
            if to in self.FINAL or to == self.S.DRAFT_READY:
                row.finished_at = timezone.now()
            row.save(update_fields=["status", "error", "finished_at", "updated_at"])
            if to != previous:
                row._notify(to)
        self.status, self.error, self.finished_at = row.status, row.error, row.finished_at

    # The states someone should hear about, as Notification Center events.
    EVENTS = {S.AWAITING_BLUEPRINT: "ai_generator.review_needed", S.AWAITING_STRUCTURE: "ai_generator.review_needed",
              S.AWAITING_APPROVAL: "ai_generator.review_needed", S.DRAFT_READY: "ai_generator.draft_ready",
              S.DEPLOYED: "ai_generator.deployed", S.PAUSED_BUDGET: "ai_generator.budget_paused",
              S.FAILED: "ai_generator.failed"}  # fmt: skip

    def _notify(self, to: str) -> None:
        from apps.notifications.events import emit

        event_type = self.EVENTS.get(to)
        if event_type:
            emit(event_type, obj=self, title=f"{self.site}: {self.Status(to).label}", message=self.error[:1000]
                 if to == self.S.FAILED else "", dedup_key=f"{event_type}:{self.pk}:{to}",
                 metadata={"run": self.pk, "status": to})  # fmt: skip

    @property
    def locales(self) -> list[str]:
        spec = self.snapshot["spec"]
        return [spec["primary_locale"], *[x for x in spec["extra_locales"] if x != spec["primary_locale"]]]

    def blueprint(self) -> "SiteBlueprint | None":
        return self.blueprints.order_by("-version").first()


class SiteBlueprint(models.Model):
    run = models.ForeignKey(GenerationRun, related_name="blueprints", on_delete=models.CASCADE)
    version = models.PositiveSmallIntegerField()
    schema_version = models.PositiveSmallIntegerField(default=1)
    data = models.JSONField()
    author_kind = models.CharField(max_length=8, default="ai")
    author = models.ForeignKey(
        settings.AUTH_USER_MODEL, null=True, blank=True, related_name="+", on_delete=models.SET_NULL
    )
    created_at = models.DateTimeField(default=timezone.now)

    class Meta:
        ordering = ["run", "-version"]
        constraints = [models.UniqueConstraint(fields=["run", "version"], name="uniq_blueprint_version")]


# --- pages ---------------------------------------------------------------------------------------------


class GeneratedPage(TimeStamped):
    class PageType(models.TextChoices):
        HOME = "home", "Home"
        CATEGORY = "category", "Category"
        ARTICLE = "article", "Article"
        ABOUT = "about", "About"
        CONTACT = "contact", "Contact"
        LEGAL = "legal", "Legal"
        CUSTOM = "custom", "Custom"

    class Status(models.TextChoices):
        PLANNED = "planned", "Planned"
        GENERATING = "generating", "Generating"
        DRAFT = "draft", "Draft"
        QA_FAILED = "qa_failed", "QA failed"
        NEEDS_REVIEW = "needs_review", "Needs review"
        APPROVED = "approved", "Approved"
        PUBLISHED = "published", "Published"

    run = models.ForeignKey(GenerationRun, related_name="pages", on_delete=models.CASCADE)
    site = models.ForeignKey("sites.Site", related_name="ai_pages", on_delete=models.CASCADE)
    logical_id = models.SlugField(max_length=100, help_text="Shared by every locale of the same page")
    locale = models.CharField(max_length=35)
    page_type = models.CharField(max_length=16, choices=PageType.choices)
    category_id = models.SlugField(max_length=100, blank=True)
    slug = models.CharField(max_length=200, blank=True, help_text="Empty for the home page")
    title = models.CharField(max_length=300)
    brief = models.TextField(blank=True, help_text="From the blueprint: what the page is for")
    position = models.PositiveSmallIntegerField(default=0)
    status = models.CharField(max_length=16, choices=Status.choices, default=Status.PLANNED, db_index=True)
    attempts = models.PositiveSmallIntegerField(default=0, help_text="Generation attempts that failed or are in flight")
    error = models.TextField(blank=True)
    current_revision = models.ForeignKey(
        "PageRevision", null=True, blank=True, related_name="+", on_delete=models.SET_NULL
    )
    approved_revision = models.ForeignKey(
        "PageRevision", null=True, blank=True, related_name="+", on_delete=models.SET_NULL
    )
    qa = models.JSONField(
        default=dict, blank=True, help_text='{"score": n, "issues": [{"severity", "code", "message"}]}'
    )
    archived_at = models.DateTimeField(
        null=True, blank=True, help_text="Archived (Page Manager): out of every release until restored"
    )

    class Meta:
        ordering = ["run", "position", "locale"]
        permissions = [("approve_content", "Approve AI-generated pages and releases")]
        constraints = [
            models.UniqueConstraint(fields=["run", "logical_id", "locale"], name="uniq_page_locale"),
            models.UniqueConstraint(fields=["run", "locale", "slug"], name="uniq_page_slug"),
        ]

    def __str__(self):
        return f"{self.logical_id} [{self.locale}]"

    @property
    def path(self) -> str:
        """URL path inside the site: secondary locales live under /<lang>/."""
        primary = self.run.snapshot["spec"]["primary_locale"]
        prefix = "" if self.locale == primary else f"/{self.locale.lower()}"
        return f"{prefix}/" if self.page_type == self.PageType.HOME else f"{prefix}/{self.slug}/"

    @property
    def is_approved(self) -> bool:
        return bool(self.approved_revision_id) and self.approved_revision_id == self.current_revision_id


class PageRevision(models.Model):
    """Immutable snapshot of a page's content. Editing or regenerating creates the next one."""

    class Author(models.TextChoices):
        AI = "ai", "Claude"
        OPERATOR = "operator", "Operator"

    page = models.ForeignKey(GeneratedPage, related_name="revisions", on_delete=models.CASCADE)
    number = models.PositiveIntegerField()
    content = models.JSONField(help_text='{"title", "summary", "meta_description", "blocks": [...]}')
    content_hash = models.CharField(max_length=64, editable=False)
    author_kind = models.CharField(max_length=8, choices=Author.choices)
    author = models.ForeignKey(
        settings.AUTH_USER_MODEL, null=True, blank=True, related_name="+", on_delete=models.SET_NULL
    )
    model = models.CharField(max_length=64, blank=True)
    prompt_version = models.ForeignKey(PromptVersion, null=True, blank=True, related_name="+", on_delete=models.PROTECT)
    base = models.ForeignKey("self", null=True, blank=True, related_name="+", on_delete=models.SET_NULL)
    note = models.CharField(max_length=255, blank=True)
    created_at = models.DateTimeField(default=timezone.now)

    class Meta:
        ordering = ["page", "-number"]
        constraints = [models.UniqueConstraint(fields=["page", "number"], name="uniq_page_revision")]

    def save(self, *args, **kwargs):
        if self.pk:
            raise Immutable("A page revision never changes: create a new one")
        self.content_hash = content_hash(self.content)
        super().save(*args, **kwargs)


class EditorialApproval(models.Model):
    class Decision(models.TextChoices):
        APPROVE = "approve", "Approve"
        REJECT = "reject", "Reject"

    page = models.ForeignKey(GeneratedPage, null=True, blank=True, related_name="approvals", on_delete=models.CASCADE)
    revision = models.ForeignKey(
        PageRevision, null=True, blank=True, related_name="approvals", on_delete=models.CASCADE
    )
    release = models.ForeignKey(
        "SiteRelease", null=True, blank=True, related_name="approvals", on_delete=models.CASCADE
    )
    decision = models.CharField(max_length=8, choices=Decision.choices)
    approver = models.ForeignKey(settings.AUTH_USER_MODEL, null=True, related_name="+", on_delete=models.SET_NULL)
    notes = models.TextField(blank=True)
    content_hash = models.CharField(max_length=64, help_text="What exactly was approved")
    created_at = models.DateTimeField(default=timezone.now)

    class Meta:
        ordering = ["-created_at"]


class LookAdaptation(models.Model):
    """Claude's design of the site: allowlisted tokens, its own CSS and header buttons on top of the Look. The
    base Look and the theme are never changed."""

    run = models.ForeignKey(GenerationRun, related_name="look_adaptations", on_delete=models.CASCADE)
    revision = models.PositiveSmallIntegerField()
    tokens = models.JSONField(help_text="Tokens + custom_css + header_buttons, as the builder takes them")
    problems = models.JSONField(default=list, blank=True, help_text="Parts of Claude's answer that were refused")
    not_done = models.JSONField(default=list, blank=True, help_text="What Claude says it could not do")
    author_kind = models.CharField(max_length=8, default="ai")
    created_at = models.DateTimeField(default=timezone.now)

    class Meta:
        ordering = ["run", "-revision"]
        constraints = [models.UniqueConstraint(fields=["run", "revision"], name="uniq_look_adaptation")]


class SiteRelease(TimeStamped):
    """The exact set of page revisions (+ design tokens) built for preview, approved, then deployed."""

    class Status(models.TextChoices):
        BUILT = "built", "Built (preview)"
        APPROVED = "approved", "Approved"
        DEPLOYED = "deployed", "Deployed"
        SUPERSEDED = "superseded", "Superseded"

    run = models.ForeignKey(GenerationRun, related_name="releases", on_delete=models.CASCADE)
    number = models.PositiveIntegerField()
    manifest = models.JSONField(help_text="Pages with revision ids and hashes, tokens, Look seed, builder")
    content_hash = models.CharField(max_length=64)
    build_path = models.CharField(max_length=500, blank=True, help_text="Preview build directory")
    build_files = models.JSONField(default=dict, blank=True, help_text="Built file → sha256")
    problems = models.JSONField(default=list, blank=True)
    seo_audit = models.JSONField(
        default=dict, blank=True, help_text="Technical SEO of the build: {pages, errors, warnings}"
    )
    status = models.CharField(max_length=16, choices=Status.choices, default=Status.BUILT, db_index=True)
    approved_by = models.ForeignKey(
        settings.AUTH_USER_MODEL, null=True, blank=True, related_name="+", on_delete=models.SET_NULL
    )
    approved_at = models.DateTimeField(null=True, blank=True)
    deployed_release = models.CharField(max_length=32, blank=True)

    class Meta:
        ordering = ["run", "-number"]
        constraints = [models.UniqueConstraint(fields=["run", "number"], name="uniq_aigen_release")]


class UsageRecord(models.Model):
    """Budget ledger: one row per external call, keyed so a retried step never counts a call twice."""

    run = models.ForeignKey(GenerationRun, null=True, blank=True, related_name="usage", on_delete=models.CASCADE)
    page = models.ForeignKey(GeneratedPage, null=True, blank=True, related_name="usage", on_delete=models.SET_NULL)
    step = models.CharField(max_length=32)
    idempotency_key = models.CharField(max_length=160, unique=True)
    model = models.CharField(max_length=64)
    request_id = models.CharField(max_length=100, blank=True)
    batch_id = models.CharField(max_length=100, blank=True)
    input_tokens = models.PositiveIntegerField(default=0)
    output_tokens = models.PositiveIntegerField(default=0)
    cache_read_tokens = models.PositiveIntegerField(default=0)
    cache_write_tokens = models.PositiveIntegerField(default=0)
    cost_usd = models.DecimalField(max_digits=12, decimal_places=6, default=0)
    cost_is_estimate = models.BooleanField(default=True, help_text="Computed from the price table, not an invoice")
    result = models.JSONField(
        null=True, blank=True, help_text="The validated answer, so a crash after the call never pays for it twice"
    )
    created_at = models.DateTimeField(default=timezone.now, db_index=True)

    class Meta:
        ordering = ["-created_at"]


class MediaAsset(TimeStamped):
    """An image a site may use, with where it came from and the right to use it.

    Nothing reaches a release unless an approver confirmed the rights, the licence carries what it needs
    (attribution, proof) and has not expired, and the site's domain is allowed.
    """

    class Source(models.TextChoices):
        UPLOAD = "upload", "Upload"
        STOCK = "stock", "Licensed stock"
        GENERATED = "generated", "Generated image"

    class License(models.TextChoices):
        OWN = "own", "Our own work"
        CC0 = "cc0", "CC0 / public domain"
        CC_BY = "cc_by", "CC BY (attribution)"
        STOCK = "stock", "Stock licence"
        GENERATED = "generated", "Generated (rights confirmed)"
        OTHER = "other", "Other (proof required)"

    class Status(models.TextChoices):
        PENDING = "pending", "Pending rights review"
        APPROVED = "approved", "Approved"
        REJECTED = "rejected", "Rejected"

    NEEDS_ATTRIBUTION = (License.CC_BY,)
    NEEDS_PROOF = (License.STOCK, License.OTHER)

    site = models.ForeignKey("sites.Site", related_name="ai_media", on_delete=models.CASCADE)
    source_kind = models.CharField(max_length=16, choices=Source.choices)
    provider = models.CharField(max_length=64, blank=True)
    original_url = models.URLField(max_length=1000, blank=True)
    filename = models.CharField(max_length=200)
    path = models.CharField(max_length=500, help_text="Stored file, metadata stripped")
    sha256 = models.CharField(max_length=64, db_index=True)
    mime = models.CharField(max_length=32)
    width = models.PositiveIntegerField(default=0)
    height = models.PositiveIntegerField(default=0)
    size = models.PositiveIntegerField(default=0)
    license = models.CharField(max_length=16, choices=License.choices)
    license_proof_url = models.URLField(max_length=1000, blank=True)
    attribution = models.CharField(max_length=300, blank=True)
    expires_at = models.DateField(null=True, blank=True)
    allowed_domains = models.JSONField(default=list, blank=True, help_text="Empty = any site of ours")
    depicts_real_people = models.BooleanField(default=False)
    shows_third_party_brands = models.BooleanField(default=False)
    alt = models.JSONField(default=dict, blank=True, help_text="Default alt text per locale")
    status = models.CharField(max_length=16, choices=Status.choices, default=Status.PENDING, db_index=True)
    rights_confirmed_by = models.ForeignKey(
        settings.AUTH_USER_MODEL, null=True, blank=True, related_name="+", on_delete=models.SET_NULL
    )
    rights_confirmed_at = models.DateTimeField(null=True, blank=True)
    notes = models.TextField(blank=True)
    created_by = models.ForeignKey(
        settings.AUTH_USER_MODEL, null=True, blank=True, related_name="+", on_delete=models.SET_NULL
    )

    class Meta:
        ordering = ["-created_at"]

    def __str__(self):
        return f"{self.filename} ({self.get_license_display()})"

    def rights_problems(self, domain: str, today=None) -> list[str]:
        """Why this asset cannot be published on `domain` now (empty = it can)."""
        today = today or timezone.localdate()
        out = []
        if self.status != self.Status.APPROVED or not self.rights_confirmed_at:
            out.append("rights not confirmed by an approver")
        if self.license in self.NEEDS_ATTRIBUTION and not self.attribution.strip():
            out.append("the licence requires attribution")
        if self.license in self.NEEDS_PROOF and not self.license_proof_url:
            out.append("the licence needs a proof (URL)")
        if self.expires_at and self.expires_at < today:
            out.append(f"the licence expired on {self.expires_at}")
        if self.allowed_domains and domain not in self.allowed_domains:
            out.append(f"not licensed for {domain}")
        if self.source_kind == self.Source.GENERATED and (self.depicts_real_people or self.shows_third_party_brands):
            out.append("a generated image may not show real people or other brands' products")
        return out
