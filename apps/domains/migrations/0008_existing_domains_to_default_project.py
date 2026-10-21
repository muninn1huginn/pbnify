from django.conf import settings
from django.db import migrations


def to_default_project(apps, schema_editor):
    """Domains from before projects go into one project owned by the first admin (none yet: they stay
    without a project, which only admins see, until one is set)."""
    Domain = apps.get_model("domains", "Domain")
    Project = apps.get_model("projects", "Project")
    User = apps.get_model(*settings.AUTH_USER_MODEL.split("."))
    owner = User.objects.filter(is_superuser=True).order_by("pk").first()
    if owner is None or not Domain.objects.filter(project=None).exists():
        return
    project = Project.objects.create(name="Default", owner=owner)
    Domain.objects.filter(project=None).update(project=project)


class Migration(migrations.Migration):
    dependencies = [
        ("domains", "0007_domain_created_by_domain_project"),
        ("projects", "0001_initial"),
    ]

    operations = [migrations.RunPython(to_default_project, migrations.RunPython.noop)]
