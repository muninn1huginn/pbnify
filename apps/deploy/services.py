from django.conf import settings
from django.utils import timezone

from apps.builder.static_builder import build_site, build_wayback
from apps.sites.models import Site

from .deployers import get_deployer
from .health import http_health, local_health
from .models import Release


class BuildFailed(Exception):
    pass


def build_and_upload(site) -> str:
    result = build_wayback(site) if site.kind == Site.Kind.WAYBACK else build_site(site)
    if result.problems:
        raise BuildFailed("; ".join(result.problems[:20]))
    deployer = get_deployer(site.server)
    deployer.upload(site.domain.name, result.release, result.path)
    size = sum(p.stat().st_size for p in result.path.rglob("*") if p.is_file())
    Release.objects.update_or_create(
        site=site, name=result.release, defaults={"files": len(result.files), "size_bytes": size, "pruned": False}
    )
    return result.release


def _mark_active(site, release: str) -> None:
    """Record the switch and mirror the node's pruning (it keeps the newest DEPLOY_KEEP_RELEASES dirs)."""
    Release.objects.update_or_create(site=site, name=release, defaults={"activated_at": timezone.now()})
    names = sorted(Release.objects.filter(site=site, pruned=False).values_list("name", flat=True))
    Release.objects.filter(site=site, name__in=names[: -settings.DEPLOY_KEEP_RELEASES]).update(pruned=True)


def activate_release(site, release: str) -> None:
    deployer = get_deployer(site.server)
    deployer.activate(site.domain.name, release)
    deployer.configure_web(site.domain.name)
    if site.current_release != release:
        site.previous_release = site.current_release
        site.current_release = release
    site.remote_path = str(deployer.site_root(site.domain.name))
    site.save(update_fields=["previous_release", "current_release", "remote_path", "updated_at"])
    _mark_active(site, release)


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


def rollback(site, release: str | None = None) -> str:
    """Switch `current` to `release`, or back to the previous one (or the one before current on the node)."""
    deployer = get_deployer(site.server)
    releases = deployer.list_releases(site.domain.name)
    if release is not None:
        if release not in releases:
            raise BuildFailed(f"Release {release} is no longer on the server")
        if release == site.current_release:
            raise BuildFailed(f"Release {release} is already current")
        target = release
    else:
        target = site.previous_release if site.previous_release in releases else None
        if target is None:
            older = [r for r in releases if r < site.current_release]
            if not older:
                raise BuildFailed("No previous release to roll back to")
            target = older[-1]
    deployer.activate(site.domain.name, target)
    site.previous_release, site.current_release = site.current_release, target
    site.save(update_fields=["previous_release", "current_release", "updated_at"])
    _mark_active(site, target)
    return target
