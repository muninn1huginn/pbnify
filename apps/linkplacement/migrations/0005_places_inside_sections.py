"""A passage may follow a paragraph inside a section (a place "section-2:1"), not only a whole section: a home page
without headings was one section, so its passage always went to the end. The two insert prompts get a version that
lists those places and puts a home page's passage in the upper part of its text. Published over a version seeded
here (1 to 3) only: a version an operator published in AI prompts is kept, and this one is added as a draft beside
it. Placements keep the version they were written with."""

import hashlib

from django.db import migrations
from django.utils import timezone

SEEDED = {
    "link_homepage": {
        "575d6cd336eeb5b0b5438b1aa461cc8976928d5c8d25024233dd39d101b44748",
        "70e0f712e2142967fa87cac4bf4e86fab3e465dd47a267a3af99b30c3553ecb2",
        "9e099b5386ca17c1ea3d4415d81c4ead7046758feaf9f1f2a37786a9c421f4b0",
    },
    "link_existing_page": {
        "2e1c9565650e04b70fafbc23b09dc383091f5f41baac03eb0fcdca808a33ecf2",
        "a34f217107aaf69438728ace657369c8ec08ac4d970841be68d9c18677ab0b79",
        "188f4b59958fa3cf80f97d5f8fe337c8757e43a1faccbb956d34ae1c8b68aa55",
    },
}


def publish(apps, schema_editor):
    from apps.linkplacement.prompts import DEFAULTS

    Preset = apps.get_model("aigen", "PromptPreset")
    Version = apps.get_model("aigen", "PromptVersion")
    for purpose, seeded in SEEDED.items():
        slug, description, system, template = DEFAULTS[purpose]
        preset, _ = Preset.objects.get_or_create(purpose=purpose, defaults={"slug": slug, "description": description})
        checksum = hashlib.sha256(f"{system}\x00{template}".encode()).hexdigest()
        if preset.versions.filter(checksum=checksum).exists():
            continue
        published = preset.versions.filter(status="published").first()
        ours = published is None or published.checksum in seeded
        if ours and published is not None:
            preset.versions.filter(pk=published.pk).update(status="retired")
        number = (preset.versions.order_by("-number").values_list("number", flat=True).first() or 0) + 1
        Version.objects.create(
            preset=preset, number=number, system=system, template=template, status="published" if ours else "draft",
            checksum=checksum, changelog="Places inside a section; a home page's passage in the upper part",
            published_at=timezone.now() if ours else None,
        )  # fmt: skip


class Migration(migrations.Migration):
    dependencies = [("linkplacement", "0004_dofollow_links"), ("aigen", "0024_translation_purpose_label")]

    operations = [migrations.RunPython(publish, migrations.RunPython.noop)]
