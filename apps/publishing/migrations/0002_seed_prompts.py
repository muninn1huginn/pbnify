"""Version 1 of the two Publishing prompts, published. Later versions are made in AI prompts."""

import hashlib

from django.db import migrations
from django.utils import timezone


def seed(apps, schema_editor):
    from apps.publishing.prompts import DEFAULTS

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
    apps.get_model("aigen", "PromptPreset").objects.filter(purpose__startswith="publishing_").delete()


class Migration(migrations.Migration):
    dependencies = [("publishing", "0001_publishing"), ("aigen", "0017_publishing")]

    operations = [migrations.RunPython(seed, unseed)]
