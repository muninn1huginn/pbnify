"""Reusable components of an AI site.

A component is a block (or a section with its blocks) kept once for the site: its master. A page holds instances:
ordinary blocks, as the builder, QA and the Content editor know them, marked {"component": {"ref", "version"}}.
What an instance changed against its master's version (its overrides) is worked out, never stored, so it survives
any editor. A new version of the master goes to every page's instances as each page's next revision.
"""

from django.conf import settings
from django.db import models
from django.utils import timezone

from apps.aigen.models import GenerationRun


class Component(models.Model):
    run = models.ForeignKey(GenerationRun, related_name="components", on_delete=models.CASCADE)
    key = models.CharField(max_length=16, help_text="c + 8 letters or digits: what instances refer to")
    name = models.CharField(max_length=80)
    description = models.CharField(max_length=300, blank=True)
    version = models.PositiveIntegerField(default=1, help_text="The master's current version")
    properties = models.JSONField(
        null=True, blank=True, help_text="What an instance may have of its own (components.PROPERTIES); null: all"
    )
    created_at = models.DateTimeField(default=timezone.now)
    updated_at = models.DateTimeField(auto_now=True)

    class Meta:
        ordering = ["run", "name"]
        constraints = [
            models.UniqueConstraint(fields=["run", "key"], name="uniq_component_key"),
            models.UniqueConstraint(fields=["run", "name"], name="uniq_component_name"),
        ]

    def __str__(self):
        return self.name


class ComponentVersion(models.Model):
    """The master as it was at a version: what an instance of that version is compared with."""

    component = models.ForeignKey(Component, related_name="versions", on_delete=models.CASCADE)
    version = models.PositiveIntegerField()
    block = models.JSONField(help_text="The master block (the default variant), without ids")
    variants = models.JSONField(default=dict, blank=True, help_text="{name: master block} of the other variants")
    author = models.ForeignKey(settings.AUTH_USER_MODEL, null=True, blank=True, on_delete=models.SET_NULL)
    created_at = models.DateTimeField(default=timezone.now)

    class Meta:
        ordering = ["component", "-version"]
        constraints = [models.UniqueConstraint(fields=["component", "version"], name="uniq_component_version")]


class PageTemplate(models.Model):
    """A page's blocks kept to start a new page from or to remake one with (apps.visualeditor.templates)."""

    run = models.ForeignKey(GenerationRun, related_name="page_templates", on_delete=models.CASCADE)
    name = models.CharField(max_length=80)
    description = models.CharField(max_length=300, blank=True)
    blocks = models.JSONField(help_text="The page's blocks without ids; an instance keeps its component's mark")
    source = models.CharField(max_length=500, blank=True, help_text="The path of the page it was saved from")
    author = models.ForeignKey(settings.AUTH_USER_MODEL, null=True, blank=True, on_delete=models.SET_NULL)
    created_at = models.DateTimeField(default=timezone.now)

    class Meta:
        ordering = ["run", "name"]
        constraints = [models.UniqueConstraint(fields=["run", "name"], name="uniq_page_template_name")]

    def __str__(self):
        return self.name
