"""Every placed link is a plain dofollow link: no rel="sponsored", no "Sponsored" label. Placements become editorial,
the settings' rel is emptied, and the three prompts get a version that no longer calls the passage sponsored."""

import hashlib

from django.db import migrations, models
from django.utils import timezone


def to_dofollow(apps, schema_editor):
    from apps.linkplacement.prompts import DEFAULTS

    apps.get_model("linkplacement", "Placement").objects.update(link_kind="editorial")
    apps.get_model("linkplacement", "LinkPlacementSettings").objects.update(link_rel="")
    Preset = apps.get_model("aigen", "PromptPreset")
    Version = apps.get_model("aigen", "PromptVersion")
    for purpose, (slug, description, system, template) in DEFAULTS.items():
        preset, _ = Preset.objects.get_or_create(purpose=purpose, defaults={"slug": slug, "description": description})
        preset.description = description
        preset.save(update_fields=["description"])
        checksum = hashlib.sha256(f"{system}\x00{template}".encode()).hexdigest()
        if preset.versions.filter(checksum=checksum).exists():
            continue
        preset.versions.filter(status="published").update(status="retired")
        number = (preset.versions.order_by("-number").values_list("number", flat=True).first() or 0) + 1
        Version.objects.create(
            preset=preset, number=number, system=system, template=template, status="published", checksum=checksum,
            changelog="A plain dofollow link: not called sponsored", published_at=timezone.now(),
        )  # fmt: skip


class Migration(migrations.Migration):
    dependencies = [
        ("linkplacement", "0003_relevance_never_blocks"),
    ]

    operations = [
        migrations.AlterField(
            model_name="placement",
            name="link_kind",
            field=models.CharField(
                choices=[("sponsored", "Paid (sponsored)"), ("affiliate", "Affiliate"), ("editorial", "Independent editorial")],
                default="editorial",
                help_text="Editorial: a plain dofollow link, no label (the default); paid ones are labelled and get the rel",
                max_length=16,
            ),
        ),
        migrations.AlterField(
            model_name="linkplacementsettings",
            name="link_rel",
            field=models.CharField(blank=True, default="", help_text="rel of paid links; editorial ones (the default) carry none", max_length=64),
        ),
        migrations.RunPython(to_dofollow, migrations.RunPython.noop),
    ]
