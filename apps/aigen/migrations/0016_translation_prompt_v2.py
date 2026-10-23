import hashlib

from django.db import migrations
from django.utils import timezone


def publish_translation(apps, schema_editor):
    """The translation prompt that localizes the images' alt texts and captions and writes for the target market,
    published over the first one. Runs keep the version they started with."""
    from apps.aigen.prompts import DEFAULTS

    slug, description, system, template = DEFAULTS["translation"]
    Preset = apps.get_model("aigen", "PromptPreset")
    Version = apps.get_model("aigen", "PromptVersion")
    preset, _ = Preset.objects.get_or_create(purpose="translation", defaults={"slug": slug, "description": description})
    checksum = hashlib.sha256(f"{system}\x00{template}".encode()).hexdigest()
    if preset.versions.filter(checksum=checksum).exists():
        return
    preset.versions.filter(status="published").update(status="retired")
    number = (preset.versions.order_by("-number").values_list("number", flat=True).first() or 0) + 1
    Version.objects.create(
        preset=preset, number=number, system=system, template=template, status="published", checksum=checksum,
        changelog="Localizes the images' alt texts and captions; title, description and slug for the target market",
        published_at=timezone.now(),
    )  # fmt: skip


class Migration(migrations.Migration):
    dependencies = [
        ("aigen", "0015_link_placement_purposes"),
    ]

    operations = [
        migrations.RunPython(publish_translation, migrations.RunPython.noop),
    ]
