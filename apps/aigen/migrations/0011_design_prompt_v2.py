import hashlib

from django.db import migrations
from django.utils import timezone


def publish_design(apps, schema_editor):
    """The design prompt that writes CSS and header buttons too, published over the tokens-only one."""
    from apps.aigen.prompts import DEFAULTS

    slug, description, system, template = DEFAULTS["design"]
    Preset = apps.get_model("aigen", "PromptPreset")
    Version = apps.get_model("aigen", "PromptVersion")
    preset, _ = Preset.objects.get_or_create(purpose="design", defaults={"slug": slug, "description": description})
    checksum = hashlib.sha256(f"{system}\x00{template}".encode()).hexdigest()
    if preset.versions.filter(checksum=checksum).exists():
        return
    preset.versions.filter(status="published").update(status="retired")
    number = (preset.versions.order_by("-number").values_list("number", flat=True).first() or 0) + 1
    Version.objects.create(
        preset=preset, number=number, system=system, template=template, status="published", checksum=checksum,
        changelog="Designs the whole site: tokens, its own CSS, header buttons, what it could not do",
        published_at=timezone.now(),
    )  # fmt: skip
    preset.description = description
    preset.save(update_fields=["description"])


class Migration(migrations.Migration):
    dependencies = [
        ("aigen", "0010_alter_generationspec_page_target"),
    ]

    operations = [
        migrations.RunPython(publish_design, migrations.RunPython.noop),
    ]
