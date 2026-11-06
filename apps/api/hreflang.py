"""A site's hreflang copy (apps.sites.hreflang): what the pair is, a copy made on a new or free domain, its codes and
x-default changed, the Link header as both sites send it now. Everything on a site the person may see."""

from django.db import transaction
from rest_framework import serializers, status
from rest_framework.decorators import api_view, throttle_classes
from rest_framework.response import Response

from apps.core import remote
from apps.deploy import tasks as deploy_tasks
from apps.deploy.deployers import DeployError
from apps.sites import hreflang
from apps.sites.hreflang import HreflangError
from apps.sites.models import Site

from .common import visible_site
from .permissions import Heavy


def _side(site: Site | None) -> dict | None:
    if site is None:
        return None
    return {"id": site.pk, "domain": site.domain.name, "code": site.hreflang_code, "status": site.status,
            "current_release": site.current_release, "deployed": hreflang.is_deployed(site)}  # fmt: skip


def state(site: Site) -> dict:
    """The pair as the site's page shows it, from either side. role: "main", "copy" or None (no pair yet; then
    blocker says why a copy cannot be made, or is None)."""
    both = hreflang.pair(site)
    if both is None:
        return {"role": None, "blocker": hreflang.main_blocker(site), "suggested_code": hreflang.suggested_code(site),
                "main": _side(site), "copy": None, "x_default": site.hreflang_x_default, "header": [],
                "in_step": True}  # fmt: skip
    main, copy = both
    return {
        "role": "copy" if site.kind == Site.Kind.HREFLANG else "main",
        "blocker": None,
        "suggested_code": "",
        "main": _side(main),
        "copy": _side(copy),
        "x_default": main.hreflang_x_default,
        "header": [{"hreflang": code, "origin": origin} for code, origin in hreflang.alternates(site)],
        "in_step": hreflang.in_step(copy),
    }


class CopyCreate(serializers.Serializer):
    main_code = serializers.CharField(max_length=35)
    code = serializers.CharField(max_length=35)
    x_default = serializers.BooleanField(default=True)


class PairUpdate(serializers.Serializer):
    main_code = serializers.CharField(max_length=35, required=False)
    code = serializers.CharField(max_length=35, required=False)
    x_default = serializers.BooleanField(required=False)


def _bad(detail: str) -> Response:
    return Response({"detail": detail}, status=status.HTTP_400_BAD_REQUEST)


@api_view(["GET", "POST", "PATCH"])
def pair(request, pk: int):
    """GET: the pair. POST on a main site: a copy on a new or free domain ({main_code, code, x_default} and the
    domain fields of a new site: domain | new_domain, registrar, dns_provider, server); it launches like any site.
    PATCH: {main_code, code, x_default}, put live on whichever of the two is deployed."""
    from .serializers import SiteCreateSerializer, SiteDetailSerializer

    site = visible_site(request, pk, "server__provider")
    if request.method == "GET":
        return Response(state(site))
    if request.method == "POST":
        codes = CopyCreate(data=request.data)
        codes.is_valid(raise_exception=True)
        if blocker := hreflang.main_blocker(site):
            return _bad(blocker)
        fields = {k: request.data.get(k) for k in ("domain", "new_domain", "registrar", "dns_provider", "server")
                  if request.data.get(k) not in (None, "")}  # fmt: skip
        creator = SiteCreateSerializer(
            data={**fields, "kind": Site.Kind.HREFLANG, "locale": site.locale, "project": site.domain.project_id},
            context={"request": request, "hreflang_of": site},
        )
        creator.is_valid(raise_exception=True)
        try:
            with transaction.atomic():
                copy = creator.save()
                hreflang.attach(site, copy, main_code=codes.validated_data["main_code"],
                                copy_code=codes.validated_data["code"],
                                x_default=codes.validated_data["x_default"])  # fmt: skip
        except HreflangError as exc:
            return _bad(str(exc))
        return Response(SiteDetailSerializer(copy, context={"request": request}).data, status=status.HTTP_201_CREATED)
    changes = PairUpdate(data=request.data)
    changes.is_valid(raise_exception=True)
    main = site.hreflang_of if site.kind == Site.Kind.HREFLANG else site
    data = changes.validated_data
    renamed = {"main_code": data.get("main_code"), "copy_code": data.get("code"), "x_default": data.get("x_default")}
    try:  # on the deploy worker: the snippets of both sites are written there
        remote.call(deploy_tasks.update_hreflang, main.pk, {k: v for k, v in renamed.items() if v is not None},
                    queue="deploy")  # fmt: skip
    except HreflangError as exc:
        return _bad(str(exc))
    except (DeployError, remote.RemoteFailed) as exc:
        return Response({"detail": f"Not changed: the server refused the new header: {exc}"[:500]},
                        status=status.HTTP_502_BAD_GATEWAY)  # fmt: skip
    return Response(state(Site.objects.select_related("domain").get(pk=site.pk)))


@api_view(["POST"])
@throttle_classes([Heavy])
def check(request, pk: int):
    """Both sites' home pages asked now: the alternates their Link header names, against the expected ones."""
    site = visible_site(request, pk, "server__provider")
    if hreflang.pair(site) is None:
        return _bad("The site has no hreflang copy")
    return Response({"sites": hreflang.live_check(site)})
