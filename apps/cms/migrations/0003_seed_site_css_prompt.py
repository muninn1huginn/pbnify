"""Version 1 of the prompt of the AI Editor's design edits of a restored site (its own CSS), published. Later
versions are made in AI prompts."""

import hashlib

from django.db import migrations
from django.utils import timezone


def seed(apps, schema_editor):
    from apps.cms.sitecss_ai import DEFAULTS

    Preset = apps.get_model("aigen", "PromptPreset")
    Version = apps.get_model("aigen", "PromptVersion")
    for purpose, (slug, description, system, template) in DEFAULTS.items():
        preset, _ = Preset.objects.get_or_create(purpose=purpose, defaults={"slug": slug, "description": description})
        if not preset.versions.exists():
            Version.objects.create(
                preset=preset, number=1, system=system, template=template, status="published",
                checksum=hashlib.sha256(f"{system}\x00{template}".encode()).hexdigest(),
                changelog="Initial version", published_at=timezone.now(),
            )  # fmt: skip


def unseed(apps, schema_editor):
    apps.get_model("aigen", "PromptPreset").objects.filter(purpose="site_css_edit").delete()


class Migration(migrations.Migration):
    dependencies = [("cms", "0002_site_stylesheet"), ("aigen", "0022_site_css_edit_purpose")]

    operations = [migrations.RunPython(seed, unseed)]
