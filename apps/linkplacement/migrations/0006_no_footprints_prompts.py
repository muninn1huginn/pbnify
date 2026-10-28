"""Link Placement's prompts without footprints: a passage never comments on its link or anchor ("the word test serves
only as a way in"), nor on the rules. Published over a version a migration seeded only: a version an operator
published in AI prompts is kept, and this one is added as a draft beside it. Runs keep the version they started
with."""

import hashlib

from django.db import migrations
from django.utils import timezone

PURPOSES = ("link_homepage", "link_existing_page", "link_new_page")


def publish(apps, schema_editor):
    from apps.linkplacement.prompts import DEFAULTS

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
    dependencies = [("linkplacement", "0005_places_inside_sections"), ("aigen", "0025_no_footprints_prompts")]

    operations = [migrations.RunPython(publish, migrations.RunPython.noop)]
