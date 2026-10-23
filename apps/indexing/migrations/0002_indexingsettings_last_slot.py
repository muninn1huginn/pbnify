from django.db import migrations, models


class Migration(migrations.Migration):
    dependencies = [("indexing", "0001_initial")]

    operations = [
        migrations.AddField(
            model_name="indexingsettings",
            name="last_slot",
            field=models.DateTimeField(
                blank=True, help_text="Start of the last slot run, or the time the schedule last changed", null=True
            ),
        ),
        migrations.AlterField(
            model_name="indexingsettings",
            name="last_run_at",
            field=models.DateTimeField(blank=True, help_text="The last run, scheduled or by hand", null=True),
        ),
    ]
