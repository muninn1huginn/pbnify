"""Edits of restored (Wayback) pages. AI pages keep theirs as page revisions (apps.aigen.PageRevision).

The restored archive on disk is never changed: an edit is a revision here, and the published one is applied to
every build of the site (apps.cms.overlay), so a new restore or a redeploy keeps it.
"""

import hashlib
import json

from django.conf import settings
from django.db import models
from django.utils import timezone

from apps.core.models import TimeStamped


class Immutable(Exception):
    pass


def document_hash(document: dict) -> str:
    return hashlib.sha256(json.dumps(document, sort_keys=True, ensure_ascii=False).encode()).hexdigest()


class ContentPage(TimeStamped):
    """A page of a restored site that someone edited. current: the draft (or the published one when there is
    no draft); published: what the site carries. Neither: the page as restored."""

    site = models.ForeignKey("sites.Site", related_name="content_pages", on_delete=models.CASCADE)
    path = models.CharField(max_length=500, help_text='The URL path in the site: "/", "/about/", "/page.html"')
    current_revision = models.ForeignKey(
        "ContentRevision", null=True, blank=True, related_name="+", on_delete=models.SET_NULL
    )
    published_revision = models.ForeignKey(
        "ContentRevision", null=True, blank=True, related_name="+", on_delete=models.SET_NULL
    )
    published_at = models.DateTimeField(null=True, blank=True)

    class Meta:
        ordering = ["site", "path"]
        constraints = [models.UniqueConstraint(fields=["site", "path"], name="uniq_content_page")]

    def __str__(self):
        return f"{self.site} {self.path}"

    @property
    def has_draft(self) -> bool:
        return self.current_revision_id != self.published_revision_id


class ContentRevision(models.Model):
    """One saved state of a page: {title, description, body}. Immutable; restoring an old one makes a new one."""

    page = models.ForeignKey(ContentPage, related_name="revisions", on_delete=models.CASCADE)
    number = models.PositiveIntegerField()
    document = models.JSONField(help_text='{"title", "description", "body"}: body is the text region\'s inner HTML')
    content_hash = models.CharField(max_length=64, editable=False)
    region = models.JSONField(
        default=dict, help_text='The restored page it was made on: {"tag", "id", "class", "hash"} of the text region'
    )
    author = models.ForeignKey(settings.AUTH_USER_MODEL, null=True, blank=True, related_name="+",
                               on_delete=models.SET_NULL)  # fmt: skip
    note = models.CharField(max_length=255, blank=True)
    created_at = models.DateTimeField(default=timezone.now)

    class Meta:
        ordering = ["page", "-number"]
        permissions = [("publish_content", "Publish edits of restored pages")]
        constraints = [models.UniqueConstraint(fields=["page", "number"], name="uniq_content_revision")]

    def __str__(self):
        return f"{self.page} r{self.number}"

    def save(self, *args, **kwargs):
        if self.pk:
            raise Immutable("A content revision never changes: create a new one")
        self.content_hash = document_hash(self.document)
        super().save(*args, **kwargs)


class SiteStylesheet(TimeStamped):
    """A restored or migrated site's own CSS (apps.cms.sitecss): one stylesheet, edited in Content, added to every
    page of the site after the page's own styles. current: the draft (or the published one); published: what the
    site carries. Neither: the site as restored."""

    site = models.OneToOneField("sites.Site", related_name="stylesheet", on_delete=models.CASCADE)
    current_revision = models.ForeignKey(
        "StylesheetRevision", null=True, blank=True, related_name="+", on_delete=models.SET_NULL
    )
    published_revision = models.ForeignKey(
        "StylesheetRevision", null=True, blank=True, related_name="+", on_delete=models.SET_NULL
    )
    published_at = models.DateTimeField(null=True, blank=True)

    def __str__(self):
        return f"{self.site} CSS"

    @property
    def has_draft(self) -> bool:
        return self.current_revision_id != self.published_revision_id


class StylesheetRevision(models.Model):
    """One saved state of a site's CSS, checked and written as sitecss.check writes it. Immutable."""

    sheet = models.ForeignKey(SiteStylesheet, related_name="revisions", on_delete=models.CASCADE)
    number = models.PositiveIntegerField()
    css = models.TextField(blank=True)
    content_hash = models.CharField(max_length=64, editable=False)
    author = models.ForeignKey(settings.AUTH_USER_MODEL, null=True, blank=True, related_name="+",
                               on_delete=models.SET_NULL)  # fmt: skip
    note = models.CharField(max_length=255, blank=True)
    created_at = models.DateTimeField(default=timezone.now)

    class Meta:
        ordering = ["sheet", "-number"]
        constraints = [models.UniqueConstraint(fields=["sheet", "number"], name="uniq_stylesheet_revision")]

    def __str__(self):
        return f"{self.sheet} r{self.number}"

    def save(self, *args, **kwargs):
        if self.pk:
            raise Immutable("A stylesheet revision never changes: create a new one")
        self.content_hash = hashlib.sha256(self.css.encode()).hexdigest()
        super().save(*args, **kwargs)
