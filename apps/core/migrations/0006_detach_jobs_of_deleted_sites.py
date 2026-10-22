from django.db import migrations


def detach(apps, schema_editor):
    """Jobs of deleted sites kept pointing at their id; a new site given the same id showed them as its own."""
    Job = apps.get_model("core", "Job")
    Site = apps.get_model("sites", "Site")
    created = {str(pk): at for pk, at in Site.objects.values_list("pk", "created_at")}
    stale = [
        job.pk
        for job in Job.objects.filter(content_type__app_label="sites", content_type__model="site").exclude(object_id="")
        if job.object_id not in created or job.created_at < created[job.object_id]
    ]
    Job.objects.filter(pk__in=stale).update(object_id="")


class Migration(migrations.Migration):
    dependencies = [
        ("core", "0005_invite"),
        ("sites", "0004_drop_wordpress_kind"),
    ]

    operations = [migrations.RunPython(detach, migrations.RunPython.noop)]
