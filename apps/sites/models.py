import secrets

from django.conf import settings
from django.core.exceptions import ValidationError
from django.db import models
from django.utils.text import slugify

from apps.core.models import TimeStamped


def new_seed() -> str:
    return secrets.token_hex(8)


class CosmeticNiche(models.TextChoices):
    SKINCARE = "skincare", "Skincare"
    HAIRCARE = "haircare", "Haircare"
    MAKEUP = "makeup", "Makeup"
    FRAGRANCE = "fragrance", "Fragrance"
    BODYCARE = "bodycare", "Body care"
    NAILCARE = "nailcare", "Nail care"
    EDITORIAL = "beauty_editorial", "Beauty editorial"
    MIXED = "mixed", "Mixed"


class Template(TimeStamped):
    class Engine(models.TextChoices):
        JINJA = "jinja", "Built-in (Jinja, starter static)"
        ASTRO = "astro", "Astro"
        HUGO = "hugo", "Hugo"

    name = models.CharField(max_length=100, unique=True)
    engine = models.CharField(max_length=16, choices=Engine.choices, default=Engine.JINJA)
    path = models.CharField(max_length=255, help_text="Directory in site_templates/ or repository URL")
    layout = models.CharField(max_length=32, default="magazine", help_text="Layout type")
    is_active = models.BooleanField(default=True)
    usage_count = models.PositiveIntegerField(default=0)

    def __str__(self):
        return self.name


class Site(TimeStamped):
    class Kind(models.TextChoices):
        GENERATED = "generated", "AI generated"
        WAYBACK = "wayback", "Web Archive"
        MIGRATED = "migrated", "Migrated website"
        HREFLANG = "hreflang", "Hreflang copy"

    class Status(models.TextChoices):
        DRAFT = "draft", "Draft"
        CONTENT_READY = "content_ready", "Content ready"
        DEPLOYED = "deployed", "Deployed"
        LIVE = "live", "Live"
        ERROR = "error", "Error"
        ARCHIVED = "archived", "Archived"

    domain = models.OneToOneField("domains.Domain", related_name="site", on_delete=models.PROTECT)
    server = models.ForeignKey("infra.Server", null=True, blank=True, related_name="sites", on_delete=models.PROTECT)
    kind = models.CharField(max_length=16, choices=Kind.choices, default=Kind.GENERATED)
    template = models.ForeignKey(Template, null=True, blank=True, on_delete=models.PROTECT)
    locale = models.CharField(max_length=10, default="uk", help_text="Site language, e.g. uk, en, pl")
    status = models.CharField(max_length=16, choices=Status.choices, default=Status.DRAFT, db_index=True)
    remote_path = models.CharField(max_length=255, blank=True)
    current_release = models.CharField(max_length=32, blank=True)
    previous_release = models.CharField(max_length=32, blank=True)
    last_health = models.JSONField(default=dict, blank=True)
    went_live_at = models.DateTimeField(null=True, blank=True)
    look_seed = models.CharField(
        max_length=32, default=new_seed, blank=True, help_text="Drives this site's look; a new seed gives a new look"
    )
    # Hreflang (apps.sites.hreflang): a copy of another site for another country in the same language, tied to it
    # by an HTTP Link header on both. The copy points at its main site; a main site has at most one copy.
    hreflang_of = models.OneToOneField(
        "self", null=True, blank=True, related_name="hreflang_copy", on_delete=models.PROTECT,
        help_text="The main site this hreflang copy repeats",
    )  # fmt: skip
    hreflang_code = models.CharField(max_length=35, blank=True, help_text="BCP 47 language-COUNTRY, e.g. en-CA")
    hreflang_x_default = models.BooleanField(
        default=True, help_text="On a main site: x-default in the Link header points at it"
    )

    class Meta:
        ordering = ["domain__name"]

    def __str__(self):
        return self.domain.name

    @property
    def base_url(self) -> str:
        return f"https://{self.domain.name}"


class BrandProfile(TimeStamped):
    """Source of truth for generation. Facts here are published only if verified."""

    class Approval(models.TextChoices):
        PROPOSED = "proposed", "Proposed"
        APPROVED = "approved", "Approved"

    site = models.OneToOneField(Site, related_name="brand", on_delete=models.CASCADE)
    brand_name = models.CharField(max_length=120)
    slug = models.SlugField(max_length=120, unique=True)
    tagline = models.CharField(max_length=200, blank=True)
    # Starter pages only (their categories and about text); AI Generator sites have a topic instead.
    cosmetic_niche = models.CharField(max_length=32, choices=CosmeticNiche.choices, blank=True)
    market = models.CharField(max_length=8, help_text="Country/market, ISO code (UA, PL, DE...)")
    locale = models.CharField(max_length=10, default="uk")
    target_audience = models.TextField(blank=True)
    positioning = models.TextField(blank=True)
    tone_of_voice = models.CharField(max_length=200, blank=True)
    primary_color = models.CharField(max_length=7, default="#7a4b5c")
    secondary_color = models.CharField(max_length=7, default="#f6efe9")
    accent_color = models.CharField(max_length=7, default="#c58b6b")
    font_heading = models.CharField(max_length=80, default="Playfair Display")
    font_body = models.CharField(max_length=80, default="Inter")
    logo_asset = models.FileField(upload_to="logos/", blank=True)
    logo_license = models.CharField(max_length=255, blank=True, help_text="Logo origin/licence")
    navigation = models.JSONField(default=list, blank=True)
    content_constraints = models.TextField(blank=True, help_text="Extra content rules/prohibitions for this brand")
    verified_business_facts = models.JSONField(
        default=dict, blank=True, help_text="Verified facts only: {fact: source}"
    )
    contacts = models.JSONField(default=dict, blank=True, help_text="Real contacts only; empty = do not publish")
    legal_disclosures = models.TextField(blank=True)
    approval_status = models.CharField(max_length=16, choices=Approval.choices, default=Approval.PROPOSED)
    approved_by = models.ForeignKey(
        settings.AUTH_USER_MODEL, null=True, blank=True, on_delete=models.SET_NULL, related_name="+"
    )
    approved_at = models.DateTimeField(null=True, blank=True)

    def __str__(self):
        return self.brand_name

    def clean(self):
        for field in ("primary_color", "secondary_color", "accent_color"):
            value = getattr(self, field)
            if len(value) != 7 or not value.startswith("#"):
                raise ValidationError({field: "Colour must be #rrggbb"})

    def save(self, *args, **kwargs):
        if not self.slug:
            self.slug = self._free_slug(slugify(self.brand_name) or slugify(self.site.domain.name.replace(".", "-")))
        super().save(*args, **kwargs)

    def _free_slug(self, base: str) -> str:
        """The slug is unique: a second site of the same brand name gets base-2, base-3…"""
        base = base[:110]
        others = BrandProfile.objects.filter(slug__startswith=base).exclude(pk=self.pk)
        taken = set(others.values_list("slug", flat=True))
        return next(s for s in (base, *(f"{base}-{i}" for i in range(2, len(taken) + 3))) if s not in taken)


class SiteCategory(models.Model):
    site = models.ForeignKey(Site, related_name="categories", on_delete=models.CASCADE)
    name = models.CharField(max_length=120)
    slug = models.SlugField(max_length=120)
    parent = models.ForeignKey("self", null=True, blank=True, on_delete=models.CASCADE)
    description = models.TextField(blank=True)
    order = models.PositiveSmallIntegerField(default=0)

    class Meta:
        ordering = ["site", "order"]
        constraints = [models.UniqueConstraint(fields=["site", "slug"], name="uniq_site_category")]
        verbose_name_plural = "site categories"

    def __str__(self):
        return self.name


class ContentPlan(TimeStamped):
    class Approval(models.TextChoices):
        DRAFT = "draft", "Draft"
        APPROVED = "approved", "Approved"
        REJECTED = "rejected", "Rejected"

    site = models.OneToOneField(Site, related_name="content_plan", on_delete=models.CASCADE)
    planned_categories = models.JSONField(default=list)
    planned_articles = models.JSONField(default=list, help_text='[{"title", "category", "slug", "brief"}]')
    generated_at = models.DateTimeField(null=True, blank=True)
    approval_status = models.CharField(max_length=16, choices=Approval.choices, default=Approval.DRAFT)

    def __str__(self):
        return f"Plan {self.site}"


class Article(TimeStamped):
    class Status(models.TextChoices):
        PLANNED = "planned", "Planned"
        GENERATED = "generated", "Generated"
        NEEDS_REVIEW = "needs_review", "Needs review"
        APPROVED = "approved", "Approved"
        PUBLISHED = "published", "Published"

    site = models.ForeignKey(Site, related_name="articles", on_delete=models.CASCADE)
    category = models.ForeignKey(SiteCategory, null=True, blank=True, on_delete=models.SET_NULL)
    title = models.CharField(max_length=255)
    slug = models.SlugField(max_length=200)
    summary = models.TextField(blank=True)
    body_html = models.TextField(blank=True)
    author_name = models.CharField(max_length=120, blank=True, help_text="Verified author only")
    status = models.CharField(max_length=16, choices=Status.choices, default=Status.PLANNED, db_index=True)
    review_notes = models.TextField(blank=True)
    simhash = models.CharField(max_length=16, blank=True, db_index=True)
    published_at = models.DateTimeField(null=True, blank=True)

    class Meta:
        ordering = ["site", "-published_at", "title"]
        constraints = [models.UniqueConstraint(fields=["site", "slug"], name="uniq_site_article")]

    def __str__(self):
        return self.title
