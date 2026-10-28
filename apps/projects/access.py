"""Who sees what. Admins see everything; an operator sees the projects they own or that are shared with
them, the domains in those projects, the sites on those domains and the jobs on these sites and domains. The
project alone decides: who added a domain does not (moved to another project, it is that project's people's).
Every API queryset over these objects goes through here."""

from django.contrib.contenttypes.models import ContentType
from django.db.models import Q

from .models import Project


def is_admin(user) -> bool:
    return bool(user and user.is_authenticated and user.is_superuser)


def projects_for(user):
    qs = Project.objects.all()
    if is_admin(user):
        return qs
    return qs.filter(Q(owner=user) | Q(memberships__user=user)).distinct()


def can_manage(user, project) -> bool:
    """Rename, share, delete: the owner and admins."""
    return is_admin(user) or project.owner_id == user.pk


def domains_for(user):
    from apps.domains.models import Domain

    qs = Domain.objects.all()
    if is_admin(user):
        return qs
    return qs.filter(project__in=projects_for(user))


def sites_for(user):
    from apps.sites.models import Site

    qs = Site.objects.all()
    if is_admin(user):
        return qs
    return qs.filter(domain__in=domains_for(user))


def jobs_on(sites, domains):
    """Jobs on these sites and domains, and on the link placements these sites carry."""
    from apps.core.models import Job
    from apps.domains.models import Domain
    from apps.linkplacement.models import Placement
    from apps.sites.models import Site

    site_ids = [str(pk) for pk in sites.values_list("pk", flat=True)]
    domain_ids = [str(pk) for pk in domains.values_list("pk", flat=True)]
    placement_ids = [str(pk) for pk in Placement.objects.filter(donor_site__in=sites).values_list("pk", flat=True)]
    return Job.objects.filter(
        Q(content_type=ContentType.objects.get_for_model(Site), object_id__in=site_ids)
        | Q(content_type=ContentType.objects.get_for_model(Domain), object_id__in=domain_ids)
        | Q(content_type=ContentType.objects.get_for_model(Placement), object_id__in=placement_ids)
    )


def jobs_for(user):
    from apps.core.models import Job

    if is_admin(user):
        return Job.objects.all()
    return jobs_on(sites_for(user), domains_for(user))


def jobs_in_project(user, project_id):
    """The jobs on one project's sites and domains (that the user may see)."""
    sites = sites_for(user).filter(domain__project_id=project_id)
    return jobs_on(sites, domains_for(user).filter(project_id=project_id))


def default_project(user) -> Project:
    """Where an operator's new domains go when they do not pick a project: their first own one, made if none."""
    project = Project.objects.filter(owner=user).order_by("created_at").first()
    return project or Project.objects.create(name=f"{user.get_username()}'s sites", owner=user)
