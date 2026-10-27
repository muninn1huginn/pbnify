"""Version 2 of the Visual Editor assistant's prompt: image blocks (their alt text and caption may be improved, the
image itself is a person's choice). Published over the seeded version 1 only: a version an operator published in
AI prompts is kept, and this one is added as a draft beside it. Runs keep the version they were planned with."""

import hashlib

from django.db import migrations
from django.utils import timezone

SEEDED_V1 = "120b6a2efe38a534149f6d66f7689d918dbfc301cac0488ee06a6730a2e54a65"


def publish(apps, schema_editor):
    from apps.visualeditor.assistant.prompts import DEFAULTS, PURPOSE

    slug, description, system, template = DEFAULTS[PURPOSE]
    Preset = apps.get_model("aigen", "PromptPreset")
    Version = apps.get_model("aigen", "PromptVersion")
    preset, _ = Preset.objects.get_or_create(purpose=PURPOSE, defaults={"slug": slug, "description": description})
    checksum = hashlib.sha256(f"{system}\x00{template}".encode()).hexdigest()
    if preset.versions.filter(checksum=checksum).exists():
        return
    published = preset.versions.filter(status="published").first()
    ours = published is None or published.checksum == SEEDED_V1
    if ours and published is not None:
        preset.versions.filter(pk=published.pk).update(status="retired")
    number = (preset.versions.order_by("-number").values_list("number", flat=True).first() or 0) + 1
    Version.objects.create(
        preset=preset, number=number, system=system, template=template, status="published" if ours else "draft",
        checksum=checksum, changelog="Image blocks: alt text and caption may be improved, the image is not changed",
        published_at=timezone.now() if ours else None,
    )  # fmt: skip


class Migration(migrations.Migration):
    dependencies = [("visualeditor", "0003_seed_assistant_prompt")]

    operations = [migrations.RunPython(publish, migrations.RunPython.noop)]
