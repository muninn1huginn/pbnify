"""apps.editorial is gone: a Stage 1 register of external link destinations and article links that no code read or
wrote (only its Django admin pages); Link Placement does that job. Its two tables were empty in production.

Its tables, content types, permissions and migration records go. Dropping the records means a rollback to code that
still has the app recreates the tables with its own migrations instead of finding them missing.

# deploy: destructive-ok the old web never reads or writes these tables (only the editorial admin pages did)
"""

from django.db import migrations

TABLES = ("editorial_editoriallink", "editorial_editorialdestination")  # the link first: it references the other


def forget_the_app(apps, schema_editor):
    # through the ORM, so permissions, user/group permission rows and admin log entries go with the content types
    apps.get_model("contenttypes", "ContentType").objects.filter(app_label="editorial").delete()
    schema_editor.execute("DELETE FROM django_migrations WHERE app = 'editorial'")


class Migration(migrations.Migration):
    dependencies = [
        ("sites", "0008_hreflang"),
        ("contenttypes", "0002_remove_content_type_name"),
        ("auth", "0012_alter_user_first_name_max_length"),
        ("admin", "0003_logentry_add_action_flag_choices"),
    ]

    operations = [
        migrations.RunSQL([f"DROP TABLE IF EXISTS {t}" for t in TABLES], reverse_sql=migrations.RunSQL.noop),
        migrations.RunPython(forget_the_app, migrations.RunPython.noop),
    ]
