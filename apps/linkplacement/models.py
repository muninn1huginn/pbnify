"""Acceptors, anchor plans, placements with their immutable revisions and verifications, the module's settings.

A placement moves through a workflow (`status`) about its current revision, and separately may be in the site
(`in_site`): every build of the donor applies the placement's `published_revision` while it is. Editing a
placement that is live leaves the live revision in place until the new one is approved and deployed.
"""

import hashlib
import json
from urllib.parse import urlsplit

from django.conf import settings
from django.core.exceptions import ValidationError
from django.db import models, transaction
from django.utils import timezone

from apps.core.models import TimeStamped


class Immutable(Exception):
    pass


def change_hash(change: dict) -> str:
    return hashlib.sha256(json.dumps(change, sort_keys=True, ensure_ascii=False).encode()).hexdigest()


class Acceptor(TimeStamped):
    """A target URL placements may link to. Operators pick from the active ones they are allowed to use."""

    class Status(models.TextChoices):
        ACTIVE = "active", "Active"
        INACTIVE = "inactive", "Inactive"

    name = models.CharField(max_length=120)
    target_url = models.URLField(max_length=1000, unique=True)
    domain = models.CharField(max_length=253, db_index=True, editable=False, help_text="From the target URL")
    topic = models.CharField(max_length=200, blank=True)
    description = models.TextField(blank=True, help_text="What is there: Claude writes the text from it")
    status = models.CharField(max_length=16, choices=Status.choices, default=Status.ACTIVE, db_index=True)
    allowed_users = models.ManyToManyField(
        settings.AUTH_USER_MODEL, blank=True, related_name="+", help_text="Operators who may use it; empty = all"
    )
    created_by = models.ForeignKey(settings.AUTH_USER_MODEL, null=True, blank=True, related_name="+",
                                   on_delete=models.SET_NULL)  # fmt: skip

    class Meta:
        ordering = ["name"]

    def __str__(self):
        return self.name

    def save(self, *args, **kwargs):
        self.domain = (urlsplit(self.target_url).hostname or "").lower()
        super().save(*args, **kwargs)


class AnchorPlan(TimeStamped):
    class Status(models.TextChoices):
        DRAFT = "draft", "Draft"
        RUNNING = "running", "Running"
        DONE = "done", "Done"

    name = models.CharField(max_length=160)
    notes = models.TextField(blank=True)
    status = models.CharField(max_length=16, choices=Status.choices, default=Status.DRAFT, db_index=True)
    created_by = models.ForeignKey(settings.AUTH_USER_MODEL, null=True, related_name="+", on_delete=models.SET_NULL)

    class Meta:
        ordering = ["-created_at"]

    def __str__(self):
        return self.name


class Placement(TimeStamped):
    class Type(models.TextChoices):
        HOMEPAGE = "homepage", "Homepage"
        EXISTING_PAGE = "existing_page", "Existing page"
        NEW_PAGE = "new_page", "New page"

    class Status(models.TextChoices):
        DRAFT = "draft", "Draft"
        QUEUED = "queued", "Queued"
        ANALYZING = "analyzing", "Analyzing"
        GENERATING = "generating", "Generating"
        READY_FOR_REVIEW = "ready_for_review", "Ready for review"
        APPROVED = "approved", "Approved"
        DEPLOYING = "deploying", "Deploying"
        PUBLISHED = "published", "Published"
        FAILED = "failed", "Failed"
        ROLLED_BACK = "rolled_back", "Rolled back"

    class Disclosure(models.TextChoices):
        SPONSORED = "sponsored", "Sponsored"
        ADVERTISEMENT = "advertisement", "Advertisement"
        PARTNER = "partner", "Partner material"

    class LinkKind(models.TextChoices):
        SPONSORED = "sponsored", "Paid (sponsored)"
        AFFILIATE = "affiliate", "Affiliate"
        EDITORIAL = "editorial", "Independent editorial"

    PAID = (LinkKind.SPONSORED, LinkKind.AFFILIATE)  # labelled for readers, rel="sponsored"

    class Nav(models.TextChoices):
        NONE = "none", "Not in the menu"
        FOOTER = "footer", "Footer"
        HEADER = "header", "Header (agreed with the operator)"

    S = Status
    # The fields an operator sets: editable before the first run, after a failure and once out of the site.
    EDITABLE = (S.DRAFT, S.FAILED, S.ROLLED_BACK)
    WORKING = (S.QUEUED, S.ANALYZING, S.GENERATING, S.DEPLOYING)

    plan = models.ForeignKey(AnchorPlan, related_name="placements", on_delete=models.CASCADE)
    acceptor = models.ForeignKey(Acceptor, related_name="placements", on_delete=models.PROTECT)
    donor_site = models.ForeignKey("sites.Site", related_name="link_placements", on_delete=models.CASCADE)
    anchor_text = models.CharField(max_length=200)
    placement_type = models.CharField(max_length=16, choices=Type.choices)
    source_page_url = models.CharField(max_length=1000, blank=True, help_text="Existing page: its URL on the donor")
    new_page_topic = models.CharField(max_length=300, blank=True)
    nav_placement = models.CharField(max_length=8, choices=Nav.choices, default=Nav.FOOTER,
                                     help_text="New page: where the menu links to it")  # fmt: skip
    link_kind = models.CharField(
        max_length=16,
        choices=LinkKind.choices,
        default=LinkKind.EDITORIAL,
        help_text="Editorial: a plain dofollow link, no label (the default); paid ones are labelled and get the rel",
    )
    disclosure_type = models.CharField(max_length=16, choices=Disclosure.choices, default=Disclosure.SPONSORED)
    new_page_path = models.CharField(
        max_length=300, blank=True, help_text="New page: the address it was asked for (/path/); empty = from its title"
    )
    page_path = models.CharField(max_length=1000, blank=True, db_index=True,
                                 help_text="The page the link is on, from the current revision")  # fmt: skip
    duplicate_confirmed_by = models.ForeignKey(settings.AUTH_USER_MODEL, null=True, blank=True, related_name="+",
                                               on_delete=models.SET_NULL)  # fmt: skip
    duplicate_confirmed_at = models.DateTimeField(
        null=True, blank=True, help_text="The operator placed it although it looks like a duplicate"
    )
    status = models.CharField(max_length=24, choices=Status.choices, default=Status.DRAFT, db_index=True)
    error = models.TextField(blank=True)
    suggestion = models.JSONField(
        default=dict, blank=True, help_text="When the page does not fit: another page or a new page's topic"
    )
    job = models.ForeignKey("core.Job", null=True, blank=True, related_name="+", on_delete=models.SET_NULL)
    current_revision = models.ForeignKey("PlacementRevision", null=True, blank=True, related_name="+",
                                         on_delete=models.SET_NULL)  # fmt: skip
    approved_revision = models.ForeignKey("PlacementRevision", null=True, blank=True, related_name="+",
                                          on_delete=models.SET_NULL)  # fmt: skip
    published_revision = models.ForeignKey("PlacementRevision", null=True, blank=True, related_name="+",
                                           on_delete=models.SET_NULL,
                                           help_text="What every build of the donor applies while in_site")  # fmt: skip
    in_site = models.BooleanField(default=False, db_index=True, help_text="Part of the donor's builds")
    preview = models.JSONField(
        default=dict, blank=True, help_text='{"revision", "root", "base", "changed": [files], "notes": [...]}'
    )
    submitted_at = models.DateTimeField(null=True, blank=True, help_text="Sent for approval by the operator")
    approved_by = models.ForeignKey(settings.AUTH_USER_MODEL, null=True, blank=True, related_name="+",
                                    on_delete=models.SET_NULL)  # fmt: skip
    approved_at = models.DateTimeField(null=True, blank=True)
    deployed_release = models.CharField(max_length=32, blank=True)
    published_at = models.DateTimeField(null=True, blank=True)
    last_verified_at = models.DateTimeField(null=True, blank=True)
    cost_usd = models.DecimalField(max_digits=12, decimal_places=6, default=0)
    created_by = models.ForeignKey(settings.AUTH_USER_MODEL, null=True, related_name="+", on_delete=models.SET_NULL)

    class Meta:
        ordering = ["-created_at"]
        permissions = [("approve_placement", "Approve link placements")]

    def __str__(self):
        return f"{self.donor_site} → {self.acceptor} «{self.anchor_text}»"

    @property
    def target_url(self) -> str:
        return self.acceptor.target_url

    @property
    def paid(self) -> bool:
        return self.link_kind in self.PAID

    def set_status(self, status: str, *, error: str = "", **fields) -> None:
        """Write the status (and any other fields) without touching what a concurrent request changed."""
        previous = self.status
        self.status, self.error = status, error[:4000]
        for k, v in fields.items():
            setattr(self, k, v)
        self.save(update_fields=["status", "error", "updated_at", *fields])
        if status != previous and status in self.EVENTS:
            from apps.notifications.events import emit

            emit(self.EVENTS[status], obj=self, title=f"{self.donor_site} → {self.acceptor}: «{self.anchor_text}»",
                 message=self.error[:1000], dedup_key=f"{self.EVENTS[status]}:{self.pk}")  # fmt: skip

    # The states someone should hear about, as Notification Center events.
    EVENTS = {Status.READY_FOR_REVIEW: "link_placement.ready_for_review",
              Status.PUBLISHED: "link_placement.published", Status.FAILED: "link_placement.failed"}  # fmt: skip

    @classmethod
    def locked(cls, pk) -> "Placement":
        return cls.objects.select_for_update().select_related("acceptor", "donor_site__domain").get(pk=pk)


class PlacementRevision(models.Model):
    """One immutable version of what the placement does to the site: a change spec, not files.

    change (see overlay.py): {"kind": "insert", "file", "section", "text", "anchor", "url", "rel", "label",
    "classes"} or {"kind": "new_page", "path", "title", "meta_description", "nav_label", "nav", "blocks",
    "template_file", "anchor", "url", "rel", "label"}.
    """

    class Author(models.TextChoices):
        AI = "ai", "Claude"
        OPERATOR = "operator", "Operator"

    placement = models.ForeignKey(Placement, related_name="revisions", on_delete=models.CASCADE)
    number = models.PositiveIntegerField()
    change = models.JSONField()
    content_hash = models.CharField(max_length=64, editable=False)
    author_kind = models.CharField(max_length=8, choices=Author.choices)
    author = models.ForeignKey(settings.AUTH_USER_MODEL, null=True, blank=True, related_name="+",
                               on_delete=models.SET_NULL)  # fmt: skip
    model = models.CharField(max_length=64, blank=True)
    prompt_version = models.ForeignKey("aigen.PromptVersion", null=True, blank=True, related_name="+",
                                       on_delete=models.PROTECT)  # fmt: skip
    analysis = models.JSONField(default=dict, blank=True, help_text="Claude's reasons: relevance, why this place")
    checks = models.JSONField(default=list, blank=True, help_text="[{code, ok, severity, detail}] on the preview")
    note = models.CharField(max_length=255, blank=True)
    created_at = models.DateTimeField(default=timezone.now)

    class Meta:
        ordering = ["placement", "-number"]
        constraints = [models.UniqueConstraint(fields=["placement", "number"], name="uniq_placement_revision")]

    def __str__(self):
        return f"{self.placement_id} r{self.number}"

    def save(self, *args, **kwargs):
        if self.pk:
            raise Immutable("A placement revision never changes: create a new one")
        self.content_hash = change_hash(self.change)
        super().save(*args, **kwargs)

    @property
    def page(self) -> str:
        """The path of the page the link is on."""
        if self.change["kind"] == "new_page":
            return self.change["path"]
        return "/" + self.change["file"].removesuffix("index.html")

    @property
    def blockers(self) -> list[dict]:
        return [c for c in self.checks if not c["ok"] and c.get("severity") == "blocker"]

    @classmethod
    def next_for(cls, placement: Placement, **fields) -> "PlacementRevision":
        with transaction.atomic():
            Placement.objects.select_for_update().filter(pk=placement.pk).first()
            number = (placement.revisions.aggregate(n=models.Max("number"))["n"] or 0) + 1
            return cls.objects.create(placement=placement, number=number, **fields)


class PlacementVerification(models.Model):
    """The live HTML after a deploy (and on the daily re-check): what a visitor actually gets."""

    placement = models.ForeignKey(Placement, related_name="verifications", on_delete=models.CASCADE)
    revision = models.ForeignKey(PlacementRevision, null=True, related_name="+", on_delete=models.SET_NULL)
    release = models.CharField(max_length=32, blank=True)
    url = models.CharField(max_length=1000)
    ok = models.BooleanField(default=False)
    http_status = models.PositiveSmallIntegerField(null=True, blank=True)
    anchor_found = models.BooleanField(default=False)
    url_valid = models.BooleanField(default=False)
    disclosure_valid = models.BooleanField(default=False)
    navigation_valid = models.BooleanField(null=True, help_text="None: the placement adds no menu link")
    sitemap_valid = models.BooleanField(null=True, help_text="None: not a new page")
    html_valid = models.BooleanField(default=False)
    css_valid = models.BooleanField(default=False)
    links_valid = models.BooleanField(default=False)
    others_valid = models.BooleanField(default=False, help_text="Other pages of the site still answer")
    checks = models.JSONField(default=list, blank=True, help_text="[{code, ok, detail}]")
    checked_at = models.DateTimeField(default=timezone.now, db_index=True)

    class Meta:
        ordering = ["-checked_at"]


class LinkPlacementSettings(TimeStamped):
    """The module's settings: one row, edited by admins."""

    link_rel = models.CharField(
        max_length=64,
        default="",
        blank=True,
        help_text="rel of paid links; editorial ones (the default) carry none",
    )
    disclosure_labels = models.JSONField(
        default=dict, blank=True, help_text='{"sponsored": {"uk": "Реклама"}}: overrides the built-in labels'
    )
    max_parallel = models.PositiveSmallIntegerField(default=2, help_text="Placements Claude works on at once")
    max_per_site = models.PositiveSmallIntegerField(default=1, help_text="Of them, on one site at once")
    default_nav = models.CharField(max_length=8, choices=Placement.Nav.choices, default=Placement.Nav.FOOTER)
    model = models.CharField(max_length=64, blank=True, help_text="Empty = the Claude account's model")
    new_page_words = models.PositiveSmallIntegerField(default=700)
    daily_verify = models.BooleanField(default=True, help_text="Re-check every published placement once a day")

    @classmethod
    def current(cls) -> "LinkPlacementSettings":
        return cls.objects.get_or_create(pk=1)[0]

    def clean(self):
        labels = self.disclosure_labels
        if not isinstance(labels, dict) or not all(
            k in Placement.Disclosure.values
            and isinstance(v, dict)
            and all(isinstance(t, str) and t.strip() for t in v.values())
            for k, v in labels.items()
        ):
            raise ValidationError(
                {"disclosure_labels": 'Labels by kind and language: {"advertisement": {"uk": "Реклама"}}'}
            )
