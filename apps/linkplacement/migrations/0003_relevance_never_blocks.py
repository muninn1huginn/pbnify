"""The passage goes on the chosen page whatever its relevance: the setting goes, and version 2 of the two passage
prompts (which never decline) is published over the current one."""

import hashlib

from django.db import migrations
from django.utils import timezone


def publish_passage_prompts(apps, schema_editor):
    from apps.linkplacement.prompts import DEFAULTS

    Preset = apps.get_model("aigen", "PromptPreset")
    Version = apps.get_model("aigen", "PromptVersion")
    for purpose in ("link_homepage", "link_existing_page"):
        slug, description, system, template = DEFAULTS[purpose]
        preset, _ = Preset.objects.get_or_create(purpose=purpose, defaults={"slug": slug, "description": description})
        checksum = hashlib.sha256(f"{system}\x00{template}".encode()).hexdigest()
        if preset.versions.filter(checksum=checksum).exists():
            continue
        preset.versions.filter(status="published").update(status="retired")
        number = (preset.versions.order_by("-number").values_list("number", flat=True).first() or 0) + 1
        Version.objects.create(
            preset=preset, number=number, system=system, template=template, status="published", checksum=checksum,
            changelog="Never declines: the link goes on the chosen page, relevance is only for the editor",
            published_at=timezone.now(),
        )  # fmt: skip


class Migration(migrations.Migration):
    dependencies = [
        ("linkplacement", "0002_seed_prompts"),
    ]

    operations = [
        migrations.RemoveField(model_name="linkplacementsettings", name="min_relevance"),
        migrations.RunPython(publish_passage_prompts, migrations.RunPython.noop),
    ]
