"""Where an event's object lives in the console, and who may see it.

Links are built here from the object, never taken from outside, and checked again (safe_path) wherever one is
stored or followed: a notification can only lead to a page of PBNify itself.
Recipients follow the same rules as the API (apps.projects.access): admins see everything, an operator the objects
of their projects; platform-wide objects (servers, providers, budgets) are for admins only.
"""

import re
from urllib.parse import urljoin

from django.conf import settings
from django.contrib.auth import get_user_model
from django.db.models import Q

_SAFE = re.compile(r"^/(?![/\\])[A-Za-z0-9\-._~/?#\[\]@!$&'()*+,;=%]*$")


def safe_path(url: str) -> str:
    """The path if it stays inside PBNify ("/sites/3?tab=ai"), else "" (no scheme, no //host, no backslashes)."""
    url = (url or "").strip()
    return url if len(url) <= 500 and _SAFE.fullmatch(url) else ""


def absolute(path: str) -> str:
    """For messages read outside the console (Telegram, email); "" if the platform's address is unknown."""
    from .models import NotificationSettings

    base = NotificationSettings.current().public_url or settings.PLATFORM_URL
    path = safe_path(path)
    if not base or not path or not base.startswith(("https://", "http://")):
        return ""
    return urljoin(base.rstrip("/") + "/", path.lstrip("/"))


def object_type(obj) -> str:
    return obj._meta.label_lower if obj is not None else ""


def url_for(obj) -> str:
    """The console page of an object (the SPA's routes)."""
    if obj is None:
        return ""
    label = object_type(obj)
    pk = obj.pk
    routes = {
        "sites.site": lambda: f"/sites/{pk}",
        "domains.domain": lambda: f"/sites/{obj.site.pk}" if getattr(obj, "site", None) else "/sites",
        "core.job": lambda: f"/jobs/{pk}",
        "infra.server": lambda: "/servers",
        "infra.hostingprovider": lambda: "/providers",
        "domains.registrar": lambda: "/providers",
        "linkplacement.placement": lambda: f"/link-placement?placement={pk}",
        "aigen.generationrun": lambda: f"/sites/{obj.site_id}?tab=ai",
        "wayback.waybacksnapshotplan": lambda: f"/sites/{obj.site_id}?tab=wayback",
        "core.apiquota": lambda: "/costs",
    }
    try:
        return safe_path(routes[label]()) if label in routes else ""
    except Exception:  # noqa: BLE001 - a dangling relation must not cost the event its record
        return ""


def _domain_of(obj):
    """The domain whose project decides who sees the object, or None for a platform-wide object."""
    label = object_type(obj)
    if label == "domains.domain":
        return obj
    if label == "sites.site":
        return obj.domain
    if label == "linkplacement.placement":
        return obj.donor_site.domain
    if label in ("aigen.generationrun", "wayback.waybacksnapshotplan"):
        return obj.site.domain
    if label == "core.job":
        target = obj.target
        return _domain_of(target) if target is not None and object_type(target) != "core.job" else None
    return None


def admins():
    return get_user_model().objects.filter(is_active=True, is_superuser=True)


def audience(obj):
    """Everyone who may see the object: admins, and for a project's object its owner and members (as the API: who
    added the domain does not count, apps.projects.access)."""
    domain = _domain_of(obj) if obj is not None else None
    return admins() if domain is None else audience_of_domains([domain])


def may_see(user, event) -> bool:
    """May the person still get this event now (a delivery waits: quiet hours, the digest, a retry)? An object of a
    project: only while they are in its audience (removed from the project meanwhile: no). Otherwise the people the
    event was addressed to, or admins."""
    if not user.is_active:
        return False
    if user.is_superuser:
        return True
    from .dispatch import related_object

    obj = related_object(event)
    if obj is not None and _domain_of(obj) is not None:
        return audience(obj).filter(pk=user.pk).exists()
    return event.audience is not None and user.pk in event.audience


def audience_of_domains(domains):
    """Everyone who may see any of these domains (and their sites), in one query."""
    projects = {d.project_id for d in domains if d.project_id}
    who = Q(is_superuser=True)
    if projects:
        who |= Q(owned_projects__in=projects) | Q(project_memberships__project__in=projects)
    return get_user_model().objects.filter(is_active=True).filter(who).distinct()
