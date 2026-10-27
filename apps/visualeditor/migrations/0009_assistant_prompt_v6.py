"""Version 6 of the Visual Editor assistant's prompt: the site's pages (site_pages, where a link inside the site may
go) and where to ask for what a page cannot do (the whole site, the design system). Published over a version seeded
here (1 to 5) only: a version an operator published in AI prompts is kept, and this one is added as a draft beside
it. Runs keep the version they were planned with."""

import hashlib

from django.db import migrations
from django.utils import timezone

SEEDED = {
    "120b6a2efe38a534149f6d66f7689d918dbfc301cac0488ee06a6730a2e54a65",  # version 1
    "83da268d6dec7625e5a62677783262adefbc9e5c54eaccc6a11e5fa5457d791d",  # version 2
    "ec89a7be836da7bde17d699e84866a4ca61a4492b50aa502b3e4bede93aa4c4b",  # version 3
    "24febfae4c6d0e40d2b1fb96ec73e7a9d9287463bccc074176a2173dcaf27156",  # version 4
    "7114f0d9f4b4d62229dd3d1dc2ac4c4dc6230d1ff06591c3e849ea7a139dc36d",  # version 5
}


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
    ours = published is None or published.checksum in SEEDED
    if ours and published is not None:
        preset.versions.filter(pk=published.pk).update(status="retired")
    number = (preset.versions.order_by("-number").values_list("number", flat=True).first() or 0) + 1
    Version.objects.create(
        preset=preset, number=number, system=system, template=template, status="published" if ours else "draft",
        checksum=checksum, changelog="The site's pages for links; the whole site and the design system elsewhere",
        published_at=timezone.now() if ours else None,
    )  # fmt: skip


class Migration(migrations.Migration):
    dependencies = [("visualeditor", "0008_seed_design_prompt")]

    operations = [migrations.RunPython(publish, migrations.RunPython.noop)]
