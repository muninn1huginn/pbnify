"""The starting registry: known clients by category. Search engines on as Allow; everything else off."""

from django.db import migrations


def seed(apps, schema_editor):
    from apps.crawlers.signatures import CATALOG

    CrawlerRule = apps.get_model("crawlers", "CrawlerRule")
    for name, category, pattern, sample in CATALOG:
        CrawlerRule.objects.get_or_create(name=name, defaults={
            "category": category, "pattern": pattern, "match": "contains", "action": "allow",
            "enabled": category == "search_engines", "sample_user_agent": sample,
        })  # fmt: skip


class Migration(migrations.Migration):
    dependencies = [("crawlers", "0001_initial")]

    operations = [migrations.RunPython(seed, migrations.RunPython.noop)]
