from django.utils import timezone

from apps.builder.static_builder import build_site, build_wayback
from apps.sites.models import Site

from .deployers import get_deployer
from .health import http_health, local_health


class BuildFailed(Exception):
    pass


def build_and_upload(site) -> str:
    result = build_wayback(site) if site.kind == Site.Kind.WAYBACK else build_site(site)
    if result.problems:
        raise BuildFailed("; ".join(result.problems[:20]))
    deployer = get_deployer(site.server)
    deployer.upload(site.domain.name, result.release, result.path)
    return result.release


def activate_release(site, release: str) -> None:
    deployer = get_deployer(site.server)
    deployer.activate(site.domain.name, release)
    deployer.configure_web(site.domain.name)
    if site.current_release != release:
        site.previous_release = site.current_release
        site.current_release = release
    site.remote_path = str(deployer.site_root(site.domain.name))
    site.save(update_fields=["previous_release", "current_release", "remote_path", "updated_at"])


def health_check(site) -> dict:
    deployer = get_deployer(site.server)
    if site.server.provider.is_fake:
        result = local_health(deployer, site.domain.name)
    else:
        result = http_health(site.domain.name)
    result["checked_at"] = timezone.now().isoformat()
    site.last_health = result
    site.save(update_fields=["last_health", "updated_at"])
    return result


def rollback(site) -> str:
    """Switch `current` back to the previous release (or the one before current on the node)."""
    deployer = get_deployer(site.server)
    releases = deployer.list_releases(site.domain.name)
    target = site.previous_release if site.previous_release in releases else None
    if target is None:
        older = [r for r in releases if r < site.current_release]
        if not older:
            raise BuildFailed("Немає попереднього релізу для відкату")
        target = older[-1]
    deployer.activate(site.domain.name, target)
    site.previous_release, site.current_release = site.current_release, target
    site.save(update_fields=["previous_release", "current_release", "updated_at"])
    return target
