"""Work the web app hands to the deploy worker, which holds the deploy key (see apps.core.remote)."""

from django.contrib.auth import get_user_model

from apps.core.remote import remote_task
from apps.sites.hreflang import HreflangError

from .deployers import DeployError
from .services import BuildFailed, SiteBusy, UndeployFailed


def _user(user_id):
    return get_user_model().objects.filter(pk=user_id).first()


@remote_task(BuildFailed)
def rollback_site(site_id: int, release: str | None) -> str:
    from apps.sites.models import Site

    from .services import rollback

    return rollback(Site.objects.select_related("domain", "server__provider").get(pk=site_id), release)


@remote_task(SiteBusy, UndeployFailed)
def delete_site(site_id: int, user_id: int, everything: bool) -> dict:
    from apps.sites.models import Site

    from .services import delete_site

    site = Site.objects.select_related("domain", "server__provider").get(pk=site_id)
    return delete_site(site, _user(user_id), everything=everything)


@remote_task(HreflangError, DeployError)
def update_hreflang(site_id: int, changes: dict) -> list[str]:
    from apps.sites.hreflang import update
    from apps.sites.models import Site

    return update(Site.objects.select_related("domain", "server__provider").get(pk=site_id), **changes)
