"""The generator's prompts without footprints: a page never talks about itself, its rules, the site's editors or
review, never turns a rule into a sentence ("contact details will be published later"), repeats no disclaimer and
ends with no recap. Published over a version a migration seeded only: a version an operator published in AI prompts
is kept, and this one is added as a draft beside it. Runs keep the version they started with."""

import hashlib

from django.db import migrations
from django.utils import timezone

PURPOSES = ("blueprint", "content", "translation", "structure")


def publish(apps, schema_editor):
    from apps.aigen.prompts import DEFAULTS

    Preset = apps.get_model("aigen", "PromptPreset")
    Version = apps.get_model("aigen", "PromptVersion")
    for purpose in PURPOSES:
        slug, description, system, template = DEFAULTS[purpose]
        preset, _ = Preset.objects.get_or_create(purpose=purpose, defaults={"slug": slug, "description": description})
        checksum = hashlib.sha256(f"{system}\x00{template}".encode()).hexdigest()
        if preset.versions.filter(checksum=checksum).exists():
            continue
        published = preset.versions.filter(status="published").first()
        ours = published is None or published.published_by_id is None  # seeded by a migration, not an operator's
        if ours and published is not None:
            preset.versions.filter(pk=published.pk).update(status="retired")
        number = (preset.versions.order_by("-number").values_list("number", flat=True).first() or 0) + 1
        Version.objects.create(
            preset=preset, number=number, system=system, template=template, status="published" if ours else "draft",
            checksum=checksum, changelog="No footprints: no talk about the page, its rules, the link or a review; no stray disclaimers, recaps"
            " or stock phrases",
            published_at=timezone.now() if ours else None,
        )  # fmt: skip


class Migration(migrations.Migration):
    dependencies = [("aigen", "0024_translation_purpose_label")]

    operations = [migrations.RunPython(publish, migrations.RunPython.noop)]
