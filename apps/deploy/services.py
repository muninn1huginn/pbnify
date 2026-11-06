import hashlib
import os
import shutil
import time
from pathlib import Path

from django.conf import settings
from django.db import transaction
from django.utils import timezone

from apps.builder.look import Look
from apps.builder.static_builder import build_migrated, build_site, build_wayback
from apps.domains.models import domain_dir
from apps.sites.models import Site

from .deployers import get_deployer
from .health import http_health, local_health
from .models import Release


class BuildFailed(Exception):
    pass


def build(site, release: str | None = None, *, exclude_placement: int | None = None):
    """The site as it is deployed: its own build, the published content edits of a restored site (apps.cms.overlay),
    its published posts (apps.publishing.overlay), then the link placements that are in the site
    (apps.linkplacement.overlay). A preview of a placement builds without it (exclude_placement). An AI site's
    edits are in its approved release already."""
    from apps.aigen.services import build_for_deploy, has_generator
    from apps.cms.overlay import apply_published
    from apps.linkplacement.overlay import apply_live
    from apps.publishing.overlay import apply_published as apply_posts

    release = release or timezone.now().strftime("%Y%m%d%H%M%S%f")
    if site.kind == Site.Kind.HREFLANG:  # the main site's live release, posts and placements included
        from apps.sites.hreflang import build_copy

        return build_copy(site, release)
    if site.kind in (Site.Kind.WAYBACK, Site.Kind.MIGRATED):
        result = build_wayback(site, release) if site.kind == Site.Kind.WAYBACK else build_migrated(site, release)
        edits = apply_published(site, result.path)  # before placements: a placement goes into the edited text
        result.problems += edits.problems
        result.files = sorted(set(result.files) | set(edits.changed))
    elif has_generator(site):  # only the approved release, rebuilt and checked against its preview
        result = build_for_deploy(site, release)
    else:
        result = build_site(site, release)
    posts = apply_posts(site, result.path)  # before placements: a placement may go into a post
    result.files = sorted(set(result.files) | set(posts.changed))
    applied = apply_live(site, result.path, exclude=exclude_placement)
    result.problems += applied.problems
    result.files = sorted(set(result.files) | set(applied.changed))
    return result


def settle_mtimes(build_path: Path, previous: Path | None) -> int:
    """Each file's time is when its content last changed, not the deploy's: a file the live release has byte for
    byte keeps that release's time, a new or changed one takes now, minus up to 15 minutes by its content (files
    written one by one, not all in one second). The node serves it as Last-Modified; rsync's --link-dest then
    shares the unchanged files with the live release. Returns how many files kept their time."""
    now, kept = time.time(), 0
    for path in build_path.rglob("*"):
        if not path.is_file():
            continue
        data = path.read_bytes()
        old = previous / path.relative_to(build_path) if previous else None
        if old is not None and old.is_file() and old.stat().st_size == len(data) and old.read_bytes() == data:
            when, kept = old.stat().st_mtime, kept + 1
        else:
            when = now - int.from_bytes(hashlib.sha256(data).digest()[:4]) % 900
        os.utime(path, (when, when))
    return kept


def build_and_upload(site) -> str:
    result = build(site)
    if result.problems:
        raise BuildFailed("; ".join(result.problems[:20]))
    live = domain_dir(settings.BUILD_ROOT, site.domain.name) / site.current_release if site.current_release else None
    settle_mtimes(result.path, live if live is not None and live != result.path and live.is_dir() else None)
    deployer = get_deployer(site.server)
    deployer.upload(site.domain.name, result.release, result.path)
    size = sum(p.stat().st_size for p in result.path.rglob("*") if p.is_file())
    Release.objects.update_or_create(
        site=site, name=result.release,
        defaults={"files": len(result.files), "size_bytes": size, "pruned": False, "source": result.source},
    )  # fmt: skip
    return result.release


def _mark_active(site, release: str) -> None:
    """Record the switch and mirror the node's pruning (it keeps the newest DEPLOY_KEEP_RELEASES dirs)."""
    Release.objects.update_or_create(site=site, name=release, defaults={"activated_at": timezone.now()})
    names = sorted(Release.objects.filter(site=site, pruned=False).values_list("name", flat=True))
    Release.objects.filter(site=site, name__in=names[: -settings.DEPLOY_KEEP_RELEASES]).update(pruned=True)


def site_web_config(site, deployer, access=None, redirects: str | None = None, hreflang: str | None = None) -> str:
    """The site's Caddy snippet from everything that shapes it: kind, look, crawler access policy, redirects (the
    live ones, unless a redirect deploy hands the ones it is putting live) and its hreflang Link header (the pair's,
    unless the caller hands the lines it is putting live). An hreflang copy serves its main site's files, so it takes
    that site's script policy and look."""
    from apps.crawlers.policy import effective_policy
    from apps.redirects.services import live_config
    from apps.sites.hreflang import caddy_lines

    shaped = site.hreflang_of if site.kind == site.Kind.HREFLANG and site.hreflang_of_id else site
    # Restored and migrated sites keep their inline scripts and styles (or no scripts at all); generated ones get the
    # strict policy.
    plan = None
    if shaped.kind == site.Kind.WAYBACK:
        plan = getattr(shaped, "wayback_plan", None)
    elif shaped.kind == site.Kind.MIGRATED:
        plan = getattr(shaped, "migration", None)
    return deployer.render_web(site.domain.name, legacy=plan is not None, scripts=not (plan and plan.strip_scripts),
                               look=Look.for_site(shaped), access=access or effective_policy(site),
                               redirects=live_config(site) if redirects is None else redirects,
                               hreflang=caddy_lines(site) if hreflang is None else hreflang)  # fmt: skip


def configure_site_web(site, deployer=None, redirects: str | None = None, hreflang: str | None = None) -> dict:
    """Write the site's snippet on its server: kept, validated and reloaded there (deployers.write_script)."""
    from apps.crawlers.policy import effective_policy

    deployer = deployer or get_deployer(site.server)
    access = effective_policy(site)
    conf = site_web_config(site, deployer, access, redirects, hreflang)
    return {"config": conf, "validated": deployer.write_web({site.domain.name: conf}),
            "access_hash": access.access_hash()}  # fmt: skip


def apply_site_web(site, deployer=None, hreflang: str | None = None) -> dict:
    """configure_site_web, recorded as the snippet the site now has (apps.crawlers keeps it for a rollback)."""
    from apps.crawlers.models import SiteAccessState
    from apps.crawlers.services import record_applied

    applied = configure_site_web(site, deployer, hreflang=hreflang)
    record_applied(SiteAccessState.objects.get_or_create(site=site)[0], applied["config"], applied["access_hash"])
    return applied


def activate_release(site, release: str) -> None:
    deployer = get_deployer(site.server)
    deployer.activate(site.domain.name, release)
    if site.current_release != release:  # before the snippet: an hreflang copy's header waits for its first release
        site.previous_release = site.current_release
        site.current_release = release
    apply_site_web(site, deployer)
    site.remote_path = str(deployer.site_root(site.domain.name))
    site.save(update_fields=["previous_release", "current_release", "remote_path", "updated_at"])
    _mark_active(site, release)
    from apps.aigen.services import has_generator, on_activated
    from apps.sites.hreflang import after_activated

    if has_generator(site):
        on_activated(site, release)
    after_activated(site)


def probe(site, *, read_cert: bool = True) -> dict:
    """The site's health over the network (or its files, on a fake server). No database access, so many can run
    in threads at once (apps.monitoring.tasks.check_all_sites)."""
    if site.server.provider.is_fake:
        result = local_health(get_deployer(site.server), site.domain.name)
    else:
        result = http_health(site.domain.name, read_cert=read_cert)
    now = timezone.now().isoformat()
    result["checked_at"] = now
    if read_cert:
        result["ssl_checked_at"] = now
    else:  # the certificate was read earlier: keep showing what was found then
        previous = site.last_health or {}
        result["ssl_days_left"] = previous.get("ssl_days_left")
        result["ssl_checked_at"] = previous.get("ssl_checked_at")
    return result


def record_health(site, result: dict) -> dict:
    site.last_health = result
    site.save(update_fields=["last_health", "updated_at"])
    return result


def health_check(site) -> dict:
    return record_health(site, probe(site))


def rollback(site, release: str | None = None) -> str:
    """Switch `current` to `release`, or back to the previous one (or the one before current on the node). Not an
    hreflang copy: it serves its main site's release, so the main site is the one rolled back."""
    if site.kind == Site.Kind.HREFLANG:
        raise BuildFailed("An hreflang copy follows its main site: roll back the main site, the copy follows")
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
    apply_site_web(site, deployer)  # the snippet follows the files: the redirects are sorted by what they serve
    site.save(update_fields=["previous_release", "current_release", "updated_at"])
    _mark_active(site, target)
    from apps.sites.hreflang import after_activated

    after_activated(site)  # its hreflang copy follows it back
    return target


class SiteBusy(Exception):
    pass


class UndeployFailed(Exception):
    pass


def release_domain(domain) -> dict:
    """Undo what the platform did outside: name servers back to the registrar's, the DNS zone deleted.

    Name servers go first, so the domain never points at a zone that no longer exists. Raises on failure.
    """
    done = {}
    if domain.dns_zone_id and domain.registrar is not None:
        registrar = domain.registrar.adapter()
        target = domain.original_nameservers or registrar.default_nameservers
        if target:
            registrar.set_nameservers(domain.name, target)
            done["nameservers"] = target
        else:
            done["nameservers"] = f"left as they are: set them in {domain.registrar}"
    if domain.dns_zone_id and domain.dns_provider is not None:
        domain.dns_provider.adapter().delete_zone(domain.dns_zone_id)
        done["dns_zone_deleted"] = f"{domain.dns_provider} {domain.dns_zone_id}"
    return done


def delete_site(site, user, *, everything: bool = False) -> dict:
    """Remove a site everywhere: from its server first (so nothing keeps serving it), then the platform.

    By default the domain, its DNS zone and its registrar settings stay, so a new site can be created on
    the domain later. everything=True also gives the domain back (name servers to the registrar's, DNS
    zone deleted) and removes it from the platform; it stays registered to its owner.
    If the server, registrar or DNS cannot be cleaned up, nothing is deleted on the platform: retry.
    """
    from apps.core.models import AuditLog, Job
    from apps.domains.models import Domain
    from apps.monitoring.models import Alert

    active = Job.objects.filter(
        content_type__model="site", object_id=str(site.pk),
        status__in=Job.ACTIVE,
    )  # fmt: skip
    if active.exists():
        raise SiteBusy(f"Job #{active.first().pk} is still running for this site; wait or cancel it first")
    from apps.sites.hreflang import copy_of, is_deployed

    if (copy := copy_of(site)) is not None:
        raise SiteBusy(f"{copy.domain.name} is this site's hreflang copy: delete it first")
    main = site.hreflang_of if site.kind == Site.Kind.HREFLANG else None
    if main is not None and is_deployed(main):  # first its main site stops naming it: nothing points at a gone site
        try:
            apply_site_web(main, hreflang="")
        except Exception as exc:  # noqa: BLE001 - SSH/Caddy errors of any kind: stop before anything is removed
            raise UndeployFailed(f"the Link header of {main.domain.name} could not be taken off: {exc}") from exc
    domain = site.domain
    server = site.server
    undeployed = False
    if site.server_id is not None:
        try:
            get_deployer(site.server).remove(domain.name)
        except Exception as exc:  # noqa: BLE001 - SSH/IO errors of any kind: stop before touching the platform
            raise UndeployFailed(str(exc)) from exc
        undeployed = True
    released = {}
    if everything:
        try:
            released = release_domain(domain)
        except Exception as exc:  # noqa: BLE001 - registrar/DNS errors of any kind: keep the records for a retry
            raise UndeployFailed(f"giving the domain back failed: {exc}") from exc
    plan = getattr(site, "wayback_plan", None)
    local_dirs = [domain_dir(settings.BUILD_ROOT, domain.name)]
    if plan is not None:
        local_dirs.append(settings.WAYBACK_ROOT / str(plan.pk))
    summary = {
        "domain": domain.name,
        "site_kind": site.kind,
        "server": str(site.server or ""),
        "undeployed": undeployed,
        **released,
    }
    with transaction.atomic():
        Alert.objects.filter(key__startswith=f"site:{site.pk}:", resolved_at__isnull=True).update(
            resolved_at=timezone.now()
        )
        AuditLog.record(AuditLog.Kind.CONFIG, site, actor=user, action="site_deleted", **summary)
        # The jobs stay as history (object_repr keeps the name) but no longer point at the id: a later site
        # given the same id must not show them as its own.
        Job.objects.filter(content_type__model="site", object_id=str(site.pk)).update(object_id="")
        site.delete()
        if everything:
            AuditLog.record(AuditLog.Kind.CONFIG, domain, actor=user, action="domain_removed", **released)
            domain.delete()
            summary["domain_removed"] = True
        elif domain.status == Domain.Status.LIVE:
            domain.status = Domain.Status.CONFIGURED
            domain.save(update_fields=["status", "updated_at"])
    for path in local_dirs:  # after the commit: a failed delete must not lose the files
        shutil.rmtree(path, ignore_errors=True)
    if server is not None and server.uses_tunnel:
        from apps.infra.tunnel import sync_ingress

        try:
            sync_ingress(server)
        except Exception as exc:  # noqa: BLE001 - the site is gone; a stale hostname only answers 404
            summary["tunnel_sync_error"] = str(exc)[:200]
    return summary


def delete_domain(domain, user, *, everything: bool = False) -> bool:
    """Delete the site on the domain; everything=True also gives the domain back and removes it, with or without
    a site. False: there was nothing to do (no site, and the domain was to stay). Raises if cleanup fails."""
    from apps.core.models import AuditLog

    if getattr(domain, "site", None) is not None:
        delete_site(domain.site, user, everything=everything)
        return True
    if not everything:
        return False
    released = release_domain(domain)
    AuditLog.record(AuditLog.Kind.CONFIG, domain, actor=user, action="domain_removed", **released)
    domain.delete()
    return True
