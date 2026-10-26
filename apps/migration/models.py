"""Website Migration (docs/MIGRATION.md): an operator's own live site brought onto the platform by its URL.

The source is read once into an immutable snapshot on disk (files by content hash, MigrationPage/Asset rows only
point at them); a build turns the snapshot into an artifact, also on disk and named by its checksum. The artifact
an admin approves is the one the preview showed and the one deployed: apps.builder.static_builder.build_migrated
refuses any other.
"""

from django.conf import settings
from django.db import models

from apps.core.models import TimeStamped

ATTESTATION_VERSION = 1
ATTESTATION_TEXT = "I confirm that I own this website or am permitted to copy, move and change its content."


class MigrationJob(TimeStamped):
    class Status(models.TextChoices):
        DRAFT = "draft", "Not started"
        ANALYZING = "analyzing", "Analyzing"
        IMPORTING = "importing", "Importing"
        BUILT = "built", "Ready for review"
        APPROVED = "approved", "Approved"
        FAILED = "failed", "Failed"

    class Mode(models.TextChoices):
        FULL = "full", "Full website"
        SELECTED = "selected", "Selected pages"

    class TranslateMode(models.TextChoices):
        REPLACE = "replace", "Replace the original"
        ADD = "add", "Add languages"

    site = models.OneToOneField("sites.Site", related_name="migration", on_delete=models.CASCADE)
    source_url = models.URLField(max_length=500)
    source_host = models.CharField(max_length=253)
    mode = models.CharField(max_length=10, choices=Mode.choices, default=Mode.FULL)
    max_pages = models.PositiveIntegerField(default=200)
    status = models.CharField(max_length=10, choices=Status.choices, default=Status.DRAFT)
    # the operator's declaration (not a technical proof of ownership): who, when, which text
    attested_by = models.ForeignKey(settings.AUTH_USER_MODEL, null=True, related_name="+", on_delete=models.SET_NULL)
    attested_at = models.DateTimeField(null=True, blank=True)
    attestation_text = models.TextField(blank=True)
    attestation_version = models.PositiveSmallIntegerField(default=0)
    analysis = models.JSONField(default=dict, blank=True, help_text="What the source is: forms, scripts, limits")
    snapshot_hash = models.CharField(max_length=64, blank=True, help_text="Of the snapshot's manifest")
    bytes_downloaded = models.BigIntegerField(default=0)
    artifact_hash = models.CharField(max_length=64, blank=True, help_text="The last build: its manifest's sha256")
    report = models.JSONField(default=dict, blank=True, help_text="The last build's report")
    approved_hash = models.CharField(max_length=64, blank=True, help_text="The artifact approved for deploy")
    approved_by = models.ForeignKey(settings.AUTH_USER_MODEL, null=True, blank=True, related_name="+",
                                    on_delete=models.SET_NULL)  # fmt: skip
    approved_at = models.DateTimeField(null=True, blank=True)
    error = models.TextField(blank=True)
    # stage 2: what the build changes (docs/MIGRATION.md, section 5)
    profile = models.ForeignKey("BrandReplacementProfile", null=True, blank=True, related_name="jobs",
                                on_delete=models.SET_NULL)  # fmt: skip
    advanced = models.BooleanField(default=False, help_text="Regular expressions allowed in the rules (admins)")
    rules_hash = models.CharField(max_length=64, blank=True, help_text="The rules the last build applied")
    # stage 3: translation (docs/MIGRATION.md, section 6)
    translate = models.BooleanField(default=False)
    source_lang = models.CharField(max_length=20, blank=True, help_text="Empty: the pages' own lang, else detected")
    target_langs = models.JSONField(default=list, blank=True, help_text="BCP 47 tags")
    translate_mode = models.CharField(max_length=8, choices=TranslateMode.choices, default=TranslateMode.REPLACE)
    translate_slugs = models.BooleanField(default=False)
    translate_metadata = models.BooleanField(default=True)
    glossary = models.JSONField(default=list, blank=True,
                                help_text='[{"term", "translation"}]; no translation: kept as it is')  # fmt: skip
    translation = models.JSONField(default=dict, blank=True, help_text="The last translation's progress and cost")
    # stage 4: pages written by JavaScript, opened by the isolated renderer (docs/MIGRATION.md, section 7)
    render_js = models.BooleanField(default=False)
    strip_scripts = models.BooleanField(
        default=False,
        help_text="Remove all JavaScript, the site's own too (scripts, event handlers, javascript: links); the site "
        "is then served with scripts forbidden",
    )

    def __str__(self):
        return f"{self.source_host} → {self.site}"


class MigrationPage(models.Model):
    class Status(models.TextChoices):
        FOUND = "found", "Found"
        SAVED = "saved", "Saved"
        FAILED = "failed", "Failed"

    job = models.ForeignKey(MigrationJob, related_name="pages", on_delete=models.CASCADE)
    url = models.URLField(max_length=1000)
    path = models.CharField(max_length=500, blank=True, help_text="Where it lies in the snapshot")
    selected = models.BooleanField(default=True)
    status = models.CharField(max_length=8, choices=Status.choices, default=Status.FOUND)
    http_status = models.PositiveSmallIntegerField(null=True, blank=True)
    sha256 = models.CharField(max_length=64, blank=True)
    size = models.PositiveIntegerField(default=0)
    error = models.CharField(max_length=500, blank=True)

    class Meta:
        constraints = [models.UniqueConstraint(fields=["job", "url"], name="uniq_migration_page")]
        ordering = ["url"]


class MigrationAsset(models.Model):
    job = models.ForeignKey(MigrationJob, related_name="assets", on_delete=models.CASCADE)
    url = models.URLField(max_length=1000)
    path = models.CharField(max_length=500, blank=True)
    sha256 = models.CharField(max_length=64, blank=True)
    size = models.PositiveIntegerField(default=0)
    content_type = models.CharField(max_length=100, blank=True)
    ok = models.BooleanField(default=False)
    error = models.CharField(max_length=500, blank=True)

    class Meta:
        constraints = [models.UniqueConstraint(fields=["job", "url"], name="uniq_migration_asset")]


class BrandReplacementProfile(TimeStamped):
    """A rebranding to reuse across migrations: the old brand's names and contacts and the new ones. Applied as
    rules before the job's own (apps.migration.rules.profile_specs). Only what is written here goes into a site:
    no legal details, contacts, reviews or certifications are made up."""

    name = models.CharField(max_length=120)
    project = models.ForeignKey("projects.Project", null=True, blank=True, related_name="brand_profiles",
                                on_delete=models.CASCADE, help_text="Who may use it; empty: admins only")  # fmt: skip
    created_by = models.ForeignKey(settings.AUTH_USER_MODEL, null=True, related_name="+", on_delete=models.SET_NULL)
    old_brand = models.CharField(max_length=200, blank=True)
    new_brand = models.CharField(max_length=200, blank=True)
    old_domain = models.CharField(max_length=253, blank=True)
    new_domain = models.CharField(max_length=253, blank=True)
    old_company = models.CharField(max_length=200, blank=True)
    new_company = models.CharField(max_length=200, blank=True)
    old_email = models.CharField(max_length=254, blank=True)
    new_email = models.CharField(max_length=254, blank=True)
    old_phone = models.CharField(max_length=40, blank=True)
    new_phone = models.CharField(max_length=40, blank=True)
    dictionary = models.JSONField(default=list, blank=True, help_text='[{"find": …, "replace": …}]')

    class Meta:
        ordering = ["name"]

    def __str__(self):
        return self.name

    def old_values(self) -> list[str]:
        """What must not be left on the site (the report's leftovers)."""
        return [v for v in (self.old_brand, self.old_company, self.old_domain, self.old_email, self.old_phone) if v]


class ReplacementRule(models.Model):
    """One of a migration's own rules (apps.migration.rules.Spec): applied in priority order, after the profile."""

    MAX_PER_JOB = 2000

    class Kind(models.TextChoices):
        TEXT = "text", "Text"
        DOMAIN = "domain", "Domain"
        EMAIL = "email", "Email"
        PHONE = "phone", "Phone"

    class Match(models.TextChoices):
        EXACT = "exact", "Exact"
        CI = "ci", "Case-insensitive"
        WORD = "word", "Whole word"
        PHRASE = "phrase", "Phrase"
        REGEX = "regex", "Regex (Advanced)"

    class Scope(models.TextChoices):
        EVERYWHERE = "everywhere", "Everywhere"
        MAIN = "main", "Main content"
        HEADINGS = "headings", "Headings"
        NAVIGATION = "navigation", "Navigation"
        METADATA = "metadata", "Metadata"
        CONTACT = "contact", "Contact information"

    job = models.ForeignKey(MigrationJob, related_name="rules", on_delete=models.CASCADE)
    find = models.CharField(max_length=500)
    replace = models.CharField(max_length=500, blank=True)
    kind = models.CharField(max_length=8, choices=Kind.choices, default=Kind.TEXT)
    match = models.CharField(max_length=8, choices=Match.choices, default=Match.PHRASE)
    scope = models.CharField(max_length=12, choices=Scope.choices, default=Scope.EVERYWHERE)
    pages = models.JSONField(default=list, blank=True, help_text="Page ids; empty: every page")
    priority = models.IntegerField(default=100, help_text="Lower first")
    enabled = models.BooleanField(default=True)

    class Meta:
        ordering = ["priority", "id"]


class TranslationMemory(models.Model):
    """A segment translated once (docs/MIGRATION.md, section 6): reused by every page, build and migration that
    has the same text, languages and glossary, so nothing is paid for twice. Keyed by the source text's hash."""

    class Kind(models.TextChoices):
        TEXT = "text", "Text"
        SLUG = "slug", "URL slug"

    source_hash = models.CharField(max_length=64)
    source_lang = models.CharField(max_length=20)
    target_lang = models.CharField(max_length=20)
    glossary_hash = models.CharField(max_length=64, blank=True, help_text="Of the glossary it was translated with")
    kind = models.CharField(max_length=4, choices=Kind.choices, default=Kind.TEXT)
    source = models.TextField()
    target = models.TextField()
    prompt_version = models.ForeignKey("aigen.PromptVersion", null=True, blank=True, related_name="+",
                                       on_delete=models.SET_NULL)  # fmt: skip
    model = models.CharField(max_length=80, blank=True)
    edited_by = models.ForeignKey(settings.AUTH_USER_MODEL, null=True, blank=True, related_name="+",
                                  on_delete=models.SET_NULL, help_text="Set when a person corrected it")  # fmt: skip
    created_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        constraints = [models.UniqueConstraint(fields=["source_hash", "source_lang", "target_lang", "glossary_hash",
                                                       "kind"], name="uniq_translation_memory")]  # fmt: skip


class BlockRewrite(models.Model):
    """An AI rewrite of one block of one page, proposed with its diff and applied only once accepted. Keyed by
    the block's text as the build has it (after the translation), so a rewrite of a block that changed since is
    no longer applied and shows as stale."""

    class Status(models.TextChoices):
        WRITING = "writing", "Writing"
        PROPOSED = "proposed", "Proposed"
        ACCEPTED = "accepted", "Accepted"
        REJECTED = "rejected", "Rejected"
        FAILED = "failed", "Failed"

    job = models.ForeignKey(MigrationJob, related_name="rewrites", on_delete=models.CASCADE)
    page = models.ForeignKey(MigrationPage, related_name="rewrites", on_delete=models.CASCADE)
    lang = models.CharField(max_length=20, blank=True, help_text="The version it is for; empty: the original")
    source_hash = models.CharField(max_length=64)
    source = models.TextField()
    target = models.TextField(blank=True)
    instruction = models.CharField(max_length=500, blank=True)
    status = models.CharField(max_length=8, choices=Status.choices, default=Status.WRITING)
    error = models.CharField(max_length=500, blank=True)
    created_by = models.ForeignKey(settings.AUTH_USER_MODEL, null=True, related_name="+", on_delete=models.SET_NULL)
    created_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        ordering = ["-created_at"]
