"""The project alone decides who sees a domain now (apps.projects.access): an operator's domain that is in no project
goes to their first own project (one is made if they have none), so they keep it."""

from django.db import migrations


def into_projects(apps, schema_editor):
    Domain = apps.get_model("domains", "Domain")
    Project = apps.get_model("projects", "Project")
    orphans = Domain.objects.filter(project__isnull=True, created_by__isnull=False, created_by__is_superuser=False)
    for user_id in orphans.values_list("created_by_id", flat=True).distinct():
        project = Project.objects.filter(owner_id=user_id).order_by("created_at").first()
        if project is None:
            user = apps.get_model("auth", "User").objects.get(pk=user_id)
            project = Project.objects.create(name=f"{user.username}'s sites", owner_id=user_id)
        orphans.filter(created_by_id=user_id).update(project=project)


class Migration(migrations.Migration):
    dependencies = [
        ("domains", "0012_tags"),
        ("projects", "0001_initial"),
        ("auth", "0012_alter_user_first_name_max_length"),
    ]

    operations = [migrations.RunPython(into_projects, migrations.RunPython.noop)]
