import secrets

from django.db import migrations, models

import apps.sites.models


def give_each_site_a_seed(apps, schema_editor):
    Site = apps.get_model("sites", "Site")
    for site in Site.objects.all():
        site.look_seed = secrets.token_hex(8)
        site.save(update_fields=["look_seed"])


class Migration(migrations.Migration):
    dependencies = [
        ("sites", "0002_english_labels"),
    ]

    operations = [
        migrations.AddField(
            model_name="site",
            name="look_seed",
            field=models.CharField(
                blank=True,
                default=apps.sites.models.new_seed,
                help_text="Drives this site's look; a new seed gives a new look",
                max_length=32,
            ),
        ),
        migrations.RunPython(give_each_site_a_seed, migrations.RunPython.noop),
    ]
