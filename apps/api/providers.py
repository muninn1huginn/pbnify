"""Provider settings for the UI: credentials are write-only, every change is audited (without values)."""

import re
from collections import Counter

from django.conf import settings
from django.core.exceptions import ValidationError
from django.db.models import ProtectedError
from django.utils import timezone
from rest_framework import status
from rest_framework.decorators import api_view, throttle_classes
from rest_framework.response import Response

from apps.core.http import ProviderError
from apps.core.models import AuditLog
from apps.core.ratelimit import RateLimited
from apps.dns.models import DnsProvider
from apps.domains.models import Registrar
from apps.infra.egress import PURPOSES, scrub
from apps.infra.models import EgressProxy, HostingProvider

from .permissions import Heavy

KINDS = {"registrar": Registrar, "dns": DnsProvider, "hosting": HostingProvider, "proxy": EgressProxy}
OPERATOR_KINDS = ("registrar", "dns", "hosting")  # what operators pick for their sites (names only)

# What each provider type needs; drives the credential form in the UI.
CREDENTIAL_FIELDS = {
    "namecheap": [
        {"name": "api_user", "label": "API user", "secret": False, "required": True},
        {"name": "username", "label": "Username (if different)", "secret": False, "required": False},
        {"name": "api_key", "label": "API key", "secret": True, "required": True},
        {"name": "client_ip", "label": "Whitelisted client IP", "secret": False, "required": True,
         "help": "Namecheap only accepts API calls from whitelisted IPs: "
                 "add this platform's public IP in Profile → Tools → API Access."},
        {"name": "sandbox", "label": "Sandbox", "secret": False, "required": False, "type": "bool"},
    ],
    "dynadot": [
        {"name": "api_key", "label": "API key", "secret": True, "required": True},
        {"name": "sandbox", "label": "Sandbox", "secret": False, "required": False, "type": "bool",
         "help": "Dynadot sandbox is pre-funded; test here first."},
    ],
    "hostinger": [
        {"name": "api_token", "label": "API token", "secret": True, "required": True,
         "help": "hPanel → Profile → API → create a token. Used for your domains' name servers; buy in hPanel."},
    ],
    "cloudflare": [
        {"name": "api_token", "label": "API token", "secret": True, "required": True,
         "help": "Custom token with Zone → Zone → Edit (creates zones for new domains), Zone → DNS → Edit, "
                 "Zone → Zone Settings → Edit (turns on Always Use HTTPS) and, for servers behind NAT, "
                 "Account → Cloudflare Tunnel → Edit; Zone resources: all zones of the account."},
        {"name": "account_id", "label": "Account ID", "secret": False, "required": True},
    ],
    "vultr": [{"name": "api_token", "label": "API key", "secret": True, "required": True,
               "help": "Account → API. If 'Access control' is on, allow this platform's public IP."}],
    "digitalocean": [
        {"name": "api_token", "label": "Personal access token (read + write)", "secret": True, "required": True},
    ],
    "manual": [],
    "fake": [],
}  # fmt: skip
_PROXY_FIELDS = [
    {"name": "host", "label": "Host", "secret": False, "required": True},
    {"name": "port", "label": "Port", "secret": False, "required": True},
    {"name": "username", "label": "Username", "secret": False, "required": False},
    {"name": "password", "label": "Password", "secret": True, "required": False},
]
CREDENTIAL_FIELDS.update(http=_PROXY_FIELDS, https=_PROXY_FIELDS, socks5=_PROXY_FIELDS)


def _serialize(kind: str, obj, usage: dict | None = None) -> dict:
    creds = obj.credentials or {}
    fields = CREDENTIAL_FIELDS.get(obj.api_type, [])
    data = {
        "kind": kind, "id": obj.pk, "name": obj.name, "api_type": obj.api_type, "is_active": obj.is_active,
        "fields": fields,
        # Values of secrets never leave the server; non-secret values are shown.
        "credentials": {f["name"]: ("" if f["secret"] else creds.get(f["name"], "")) for f in fields},
        "configured": {f["name"]: bool(creds.get(f["name"])) for f in fields},
        "complete": all(creds.get(f["name"]) for f in fields if f["required"]),
        "last_check": obj.last_check,
    }  # fmt: skip
    if kind in ("registrar", "hosting"):
        data["paid_operations_enabled"] = obj.paid_operations_enabled
    if kind == "hosting":
        data.update(auto_provision=obj.auto_provision, regions=obj.regions, default_plan=obj.default_plan,
                    default_capacity=obj.default_capacity, monthly_cost=str(obj.monthly_cost))  # fmt: skip
    if kind == "dns":
        data["max_zones"] = obj.max_zones
    if kind == "proxy":
        data.update(purposes=obj.purposes, requests_per_minute=obj.requests_per_minute,
                    monthly_cost=str(obj.monthly_cost))  # fmt: skip
    if kind == "registrar":
        data.update(balance=None if obj.balance is None else str(obj.balance),
                    low_balance_threshold=str(obj.low_balance_threshold))  # fmt: skip
    data["usage"] = (usage or _usage())[kind].get(obj.pk, {})
    data["health"], data["health_reason"] = _health(kind, obj, data)
    return data


def _usage() -> dict[str, dict[int, dict]]:
    """What each provider carries, counted in a handful of queries for the whole list (not per row)."""
    from django.db.models import Count, Q, Sum

    from apps.domains.models import Domain
    from apps.infra.models import Server

    usage: dict[str, dict[int, dict]] = {"registrar": {}, "dns": {}, "hosting": {}, "proxy": {}}
    for row in (
        Domain.objects.exclude(registrar=None).values("registrar").annotate(domains=Count("id"), sites=Count("site"))
    ):
        usage["registrar"][row["registrar"]] = {"domains": row["domains"], "sites": row["sites"]}
    for row in (
        Domain.objects.exclude(dns_provider=None)
        .exclude(dns_zone_id="")
        .values("dns_provider")
        .annotate(zones=Count("id"), sites=Count("site"))
    ):
        usage["dns"][row["dns_provider"]] = {"zones": row["zones"], "sites": row["sites"]}
    for row in Server.objects.exclude(tunnel_provider=None).values("tunnel_provider").annotate(n=Count("id")):
        usage["dns"].setdefault(row["tunnel_provider"], {})["tunnels"] = row["n"]
    live = ~Q(status=Server.Status.DELETED)
    for row in (
        Server.objects.filter(live)
        .values("provider")
        .annotate(
            servers=Count("id", distinct=True),
            active=Count("id", filter=Q(status=Server.Status.ACTIVE), distinct=True),
            sites=Count("sites", filter=~Q(sites__status="archived")),
        )
    ):
        usage["hosting"][row["provider"]] = {k: row[k] for k in ("servers", "active", "sites")}
    for row in (
        Server.objects.filter(live).values("provider").annotate(capacity=Sum("capacity"), cost=Sum("monthly_cost"))
    ):
        usage["hosting"].setdefault(row["provider"], {}).update(
            capacity=row["capacity"] or 0, cost=str(row["cost"] or 0)
        )
    return usage


def _health(kind: str, obj, data: dict) -> tuple[str, str]:
    """One state per provider for the list: inactive, incomplete, unchecked, failing, warning or ok (+ why)."""
    check = obj.last_check or {}
    use = data.get("usage", {})
    if not obj.is_active:
        return "inactive", "switched off"
    if not data["complete"]:
        return "incomplete", "credentials missing"
    if not check.get("checked_at"):
        return "unchecked", "never checked"
    if not check.get("ok"):
        return "failing", (check.get("error") or "check failed")[:200]
    if check.get("missing_permissions"):
        return "warning", f"token cannot use: {check['missing_permissions']}"
    if kind == "registrar" and obj.balance is not None and obj.balance < obj.low_balance_threshold:
        return "warning", f"balance {obj.balance} below {obj.low_balance_threshold}"
    if kind == "dns" and obj.max_zones and use.get("zones", 0) >= 0.9 * obj.max_zones:
        return "warning", f"{use.get('zones', 0)} of {obj.max_zones} zones used"
    if kind == "hosting" and use.get("capacity") and use.get("sites", 0) >= 0.9 * use["capacity"]:
        return "warning", f"{use['sites']} of {use['capacity']} site slots used"
    if kind == "proxy" and not obj.purposes:
        return "warning", "carries nothing: no purpose selected"
    return "ok", ""


def _types(model) -> list[dict]:
    return [{"value": v, "label": label} for v, label in model.ApiType.choices]


@api_view(["GET", "POST"])
def providers(request):
    if request.method == "GET" and not request.user.is_superuser:
        # Operators pick a registrar or DNS account for their sites: names only, no settings, balances or checks.
        names = [
            {"kind": kind, "id": obj.pk, "name": obj.name, "api_type": obj.api_type, "is_active": obj.is_active}
            for kind in OPERATOR_KINDS
            for obj in KINDS[kind].objects.order_by("name")
        ]
        return Response({"providers": names, "types": {}, "can_edit": False})
    if request.method == "GET":
        usage = _usage()
        return Response({
            "paid_operations_enabled": settings.PAID_OPERATIONS_ENABLED,
            "public_ip": settings.PLATFORM_PUBLIC_IP,
            "types": {kind: _types(model) for kind, model in KINDS.items()},
            "purposes": [{"value": k, "label": v} for k, v in PURPOSES.items()],
            "providers": [
                _serialize(kind, obj, usage) for kind, model in KINDS.items() for obj in model.objects.order_by("name")
            ],
            "can_edit": request.user.is_superuser,
        })  # fmt: skip
    if not request.user.is_superuser:
        return Response({"detail": "Only administrators manage providers"}, status=status.HTTP_403_FORBIDDEN)
    kind, name, api_type = (
        request.data.get("kind"),
        (request.data.get("name") or "").strip(),
        request.data.get("api_type"),
    )
    model = KINDS.get(kind)
    if model is None or not name or api_type not in dict(model.ApiType.choices):
        return Response({"detail": "kind, name and a valid api_type are required"}, status=status.HTTP_400_BAD_REQUEST)
    if model.objects.filter(name=name).exists():
        return Response({"detail": "A provider with this name exists"}, status=status.HTTP_400_BAD_REQUEST)
    obj = model.objects.create(name=name, api_type=api_type)
    AuditLog.record(AuditLog.Kind.CONFIG, obj, actor=request.user, action="provider_created", api_type=api_type)
    return Response(_serialize(kind, obj), status=status.HTTP_201_CREATED)


EDITABLE = {
    "registrar": ["is_active", "paid_operations_enabled"],
    "dns": ["is_active", "max_zones"],
    "hosting": [
        "is_active",
        "paid_operations_enabled",
        "auto_provision",
        "regions",
        "default_plan",
        "default_capacity",
    ],
    "proxy": ["is_active", "purposes", "requests_per_minute", "monthly_cost"],
}


@api_view(["PATCH", "DELETE"])
def provider_detail(request, kind: str, pk: int):
    model = KINDS.get(kind)
    obj = model.objects.filter(pk=pk).first() if model else None
    if obj is None:
        return Response(status=status.HTTP_404_NOT_FOUND)
    if not request.user.is_superuser:
        return Response({"detail": "Only administrators manage providers"}, status=status.HTTP_403_FORBIDDEN)
    if request.method == "DELETE":
        return _delete(request, obj)
    changed = []
    for field in EDITABLE[kind]:
        if field in request.data:
            setattr(obj, field, request.data[field])
            changed.append(field)
    incoming = request.data.get("credentials") or {}
    allowed = {f["name"]: f for f in CREDENTIAL_FIELDS.get(obj.api_type, [])}
    creds = dict(obj.credentials or {})
    for key, value in incoming.items():
        if key not in allowed:
            continue
        if allowed[key].get("type") == "bool":
            creds[key] = bool(value)
        elif value not in (None, ""):  # empty = keep the stored secret
            creds[key] = str(value).strip()
        changed.append(f"credentials.{key}")
    if (
        obj.api_type == "cloudflare"
        and re.fullmatch(r"[0-9a-f]{32}", creds.get("api_token", ""))
        and not re.fullmatch(r"[0-9a-f]{32}", creds.get("account_id", ""))
    ):
        return Response({"detail": "The API token looks like an Account ID (32 hex characters): are the two fields "
                                   "swapped?"}, status=status.HTTP_400_BAD_REQUEST)  # fmt: skip
    obj.credentials = creds
    try:
        obj.full_clean(exclude=["credentials"])  # also converts "6" -> 6 for numeric fields
    except ValidationError as exc:
        return Response(exc.message_dict, status=status.HTTP_400_BAD_REQUEST)
    obj.save()
    # Values are never logged: only which settings changed.
    AuditLog.record(
        AuditLog.Kind.CONFIG, obj, actor=request.user, action="provider_updated", fields=sorted(set(changed))
    )
    return Response(_serialize(kind, obj))


def _delete(request, obj):
    try:
        obj.delete()
    except ProtectedError as exc:
        users = Counter(row._meta for row in exc.protected_objects)
        used_by = ", ".join(
            f"{n} {meta.verbose_name if n == 1 else meta.verbose_name_plural}" for meta, n in users.items()
        )
        return Response(
            {"detail": f"{obj.name} is used by {used_by}. Deactivate it instead, or move those first."},
            status=status.HTTP_409_CONFLICT,
        )
    AuditLog.record(AuditLog.Kind.CONFIG, None, actor=request.user, action="provider_deleted", name=obj.name,
                    api_type=obj.api_type)  # fmt: skip
    return Response(status=status.HTTP_204_NO_CONTENT)


@api_view(["POST"])
@throttle_classes([Heavy])
def provider_check(request, kind: str, pk: int):
    """Free, read-only call proving the credentials work. Hosting also refreshes the cheapest plan/price."""
    if not request.user.is_superuser:
        return Response({"detail": "Only administrators manage providers"}, status=status.HTTP_403_FORBIDDEN)
    model = KINDS.get(kind)
    obj = model.objects.filter(pk=pk).first() if model else None
    if obj is None:
        return Response(status=status.HTTP_404_NOT_FOUND)
    result = {"checked_at": timezone.now().isoformat()}
    try:
        adapter = obj.adapter()
        result.update(ok=True, **adapter.verify())
        if kind == "hosting" and obj.api_type != "manual":  # own servers have no plans
            region = (obj.regions or [""])[0]
            plan = adapter.cheapest_plan(region)
            result["cheapest_plan"] = {"region": region, "plan": plan.plan_id, "monthly_cost": str(plan.monthly_cost),
                                       "description": plan.description}  # fmt: skip
            if not obj.default_plan:
                obj.monthly_cost = plan.monthly_cost  # used to pick the cheapest provider for new servers
    except (ProviderError, RateLimited, KeyError, NotImplementedError) as exc:
        message = f"missing credential {exc}" if isinstance(exc, KeyError) else str(exc)
        result.update(ok=False, error=scrub(message)[:500])
    except Exception as exc:  # noqa: BLE001 - network errors etc. must reach the operator, not a 500
        result.update(ok=False, error=scrub(f"{type(exc).__name__}: {exc}")[:500])
    obj.last_check = result
    obj.save()
    return Response(_serialize(kind, obj))
