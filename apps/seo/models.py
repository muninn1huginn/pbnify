"""SEO for AI Generator pages: the SERP of each keyword (DataForSEO), the competitors' pages and what their
texts have in common (TF-IDF). Nothing here is published; it feeds the structure, the prompt and the SEO checks."""

import hashlib

from django.conf import settings
from django.db import models
from django.utils import timezone

from apps.core.crypto import EncryptedJSONField
from apps.core.models import TimeStamped


class DataForSeoAccount(TimeStamped):
    """The platform's DataForSEO account (one, set by an admin). API login + API password, Basic auth."""

    credentials = EncryptedJSONField(blank=True, help_text='{"login": "...", "password": "..."}; never returned')
    is_active = models.BooleanField(default=True)
    last_check = models.JSONField(default=dict, blank=True)

    @classmethod
    def current(cls) -> "DataForSeoAccount":
        return cls.objects.get_or_create(pk=1)[0]

    @property
    def has_key(self) -> bool:
        c = self.credentials or {}
        return bool(c.get("login") and c.get("password"))

    def login_hint(self) -> str:
        return (self.credentials or {}).get("login", "")


class SerpResult(models.Model):
    """Google's first page for one keyword in one country and language, kept for reuse (SEO_SERP_CACHE_DAYS)."""

    keyword = models.CharField(max_length=200)
    location_code = models.PositiveIntegerField()
    language_code = models.CharField(max_length=8)
    device = models.CharField(max_length=8, default="desktop")
    se_domain = models.CharField(max_length=40, blank=True, help_text="google.com.ua…; empty = DataForSEO's default")
    depth = models.PositiveSmallIntegerField(default=10)
    organic = models.JSONField(default=list, help_text="[{position, url, domain, title, description}]")
    questions = models.JSONField(default=list, help_text="People also ask")
    related = models.JSONField(default=list, help_text="Related searches")
    cost_usd = models.DecimalField(max_digits=10, decimal_places=6, default=0)
    fetched_at = models.DateTimeField(default=timezone.now)

    class Meta:
        indexes = [models.Index(fields=["keyword", "location_code", "language_code", "-fetched_at"])]

    def __str__(self):
        return f"{self.keyword} ({self.location_code}/{self.language_code})"


class CompetitorPage(models.Model):
    """The main text of one competitor URL, kept for reuse (SEO_PAGE_CACHE_DAYS)."""

    url_hash = models.CharField(max_length=64, unique=True)
    url = models.TextField()
    status_code = models.PositiveSmallIntegerField(null=True, blank=True)
    error = models.CharField(max_length=300, blank=True)
    title = models.CharField(max_length=500, blank=True)
    h1 = models.CharField(max_length=500, blank=True)
    headings = models.JSONField(default=list, blank=True, help_text="[{level 1–4, text}] in order")
    text = models.TextField(blank=True)
    words = models.PositiveIntegerField(default=0)
    stats = models.JSONField(
        default=dict, blank=True, help_text="Counts (h2, h3, paragraphs, images, lists, tables, questions), readability"
    )
    language = models.CharField(max_length=8, blank=True, db_index=True, help_text="The SERP language it came from")
    fetched_at = models.DateTimeField(default=timezone.now)

    @staticmethod
    def hash_of(url: str) -> str:
        return hashlib.sha256(url.encode()).hexdigest()

    def __str__(self):
        return self.url


class SeoLocation(models.Model):
    """Google's locations in DataForSEO (countries, regions, cities), loaded once for the location search."""

    code = models.PositiveIntegerField(primary_key=True)
    name = models.CharField(max_length=200, db_index=True)
    kind = models.CharField(max_length=40, help_text="Country, City, Region…")
    country = models.CharField(max_length=2, blank=True)
    parent = models.PositiveIntegerField(null=True, blank=True)

    def __str__(self):
        return self.name


class Research(TimeStamped):
    """Google's results for a set of keywords → the competitors the operator picked → their headings and texts →
    TF-IDF terms, plus People also ask. A site's research comes before generation; a page's refines it."""

    class State(models.TextChoices):
        IDLE = "idle", "Idle"
        SERP = "serp", "Collecting the SERP"
        PAGES = "pages", "Reading competitors"
        STRUCTURE = "structure", "Writing the structure"

    # the search engine: empty location = the site's first country, empty language = the page's
    location_code = models.PositiveIntegerField(null=True, blank=True)
    location_name = models.CharField(max_length=200, blank=True)
    language_code = models.CharField(max_length=8, blank=True)
    device = models.CharField(max_length=8, default="desktop", choices=[("desktop", "Desktop"), ("mobile", "Mobile")])
    se_domain = models.CharField(max_length=40, blank=True, help_text="google.com.ua…; empty = the default")
    serp = models.JSONField(
        default=list, blank=True, help_text="[{url, domain, title, description, position, keywords, manual}]"
    )
    questions = models.JSONField(default=list, blank=True, help_text="People also ask: [{question, keywords}]")
    selected_urls = models.JSONField(default=list, blank=True)
    competitors = models.JSONField(default=list, blank=True, help_text="[{url, title, h1, headings, words, error}]")
    terms = models.JSONField(default=dict, blank=True, help_text="tfidf.analyze() of the selected competitors")
    selected_questions = models.JSONField(default=list, blank=True)
    term_plan = models.JSONField(default=dict, blank=True, help_text="{term key: how many times our text uses it}")
    excluded_terms = models.JSONField(default=list, blank=True, help_text="Term keys left out of the brief")
    state = models.CharField(max_length=10, choices=State.choices, default=State.IDLE)
    job = models.ForeignKey("core.Job", null=True, blank=True, related_name="+", on_delete=models.SET_NULL)
    error = models.TextField(blank=True)
    cost_usd = models.DecimalField(max_digits=10, decimal_places=6, default=0, help_text="DataForSEO, all calls")

    class Meta:
        abstract = True

    @property
    def primary(self) -> str:
        return next((k["keyword"] for k in self.keywords if k.get("primary")), "")


class SiteResearch(Research):
    """The site's keywords researched before anything is written: the competitors and questions chosen here are
    the ones the pages are written against."""

    spec = models.OneToOneField("aigen.GenerationSpec", related_name="research", on_delete=models.CASCADE)

    def __str__(self):
        return f"SEO research of {self.spec.site}"

    @property
    def keywords(self) -> list[dict]:
        return self.spec.keywords or []

    @keywords.setter
    def keywords(self, items: list[dict]) -> None:
        self.spec.keywords = items
        self.spec.save(update_fields=["keywords", "updated_at"])

    @property
    def countries(self) -> list[str]:
        return self.spec.countries or []

    @property
    def locale(self) -> str:
        return self.spec.primary_locale

    @property
    def site(self):
        return self.spec.site

    @property
    def domain(self) -> str:
        return self.spec.site.domain.name


class PageSeo(Research):
    """The SEO work on one generated page: its keywords, its competitors (from the site's research or picked
    again here), their TF-IDF terms, a heading structure (Claude, then the operator) and the FAQ questions.
    Generating the text reads the approved parts of it; the QA checks the text against it."""

    page = models.OneToOneField("aigen.GeneratedPage", related_name="seo", on_delete=models.CASCADE)
    keywords = models.JSONField(default=list, blank=True, help_text="[{keyword, volume, primary}]")
    structure = models.JSONField(default=list, blank=True, help_text="[{level 1–4, text}]")
    structure_approved_at = models.DateTimeField(null=True, blank=True)
    structure_approved_by = models.ForeignKey(
        settings.AUTH_USER_MODEL, null=True, blank=True, related_name="+", on_delete=models.SET_NULL
    )
    target_words = models.PositiveIntegerField(default=0, help_text="0 = the competitors' median")

    def __str__(self):
        return f"SEO of {self.page}"

    @property
    def countries(self) -> list[str]:
        return self.page.run.snapshot["spec"].get("countries") or []

    @property
    def locale(self) -> str:
        return self.page.locale

    @property
    def site(self):
        return self.page.site

    @property
    def domain(self) -> str:
        return self.page.site.domain.name

    @property
    def structure_approved(self) -> bool:
        return bool(self.structure and self.structure_approved_at)

    def words_target(self, fallback: int = 0) -> int:
        return self.target_words or (self.terms or {}).get("median_words") or fallback
