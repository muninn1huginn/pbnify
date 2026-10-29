"""Crawler Access, the library: network test sources, response templates and the traffic simulator (admins).

Like a rule change, a change here only changes what the platform would generate: the sites it touches show as
pending in Crawler Access and their servers get it through an apply (validated, health-checked, rolled back).
"""

from django.db import transaction
from django.db.models import Count, Q
from rest_framework import serializers, status, viewsets
from rest_framework.decorators import action, api_view, permission_classes
from rest_framework.response import Response

from apps.crawlers import simulate as sim
from apps.crawlers import templates as tpl
from apps.crawlers.models import (
    Experiment,
    NetworkSource,
    ResponseTemplate,
    ResponseTemplateVersion,
)
from apps.crawlers.policy import InvalidRule, check_sources_join, effective_policy
from apps.crawlers.services import audit
from apps.crawlers.sources import ImportErrors, InvalidSource, expand, import_rows, normalize, parse_csv
from apps.projects.access import sites_for

from .crawlers import ADMIN, _bad
from .export import csv_response
from .permissions import Heavy

MAX_IMPORT_BYTES = 1024 * 1024


# --- request bodies of the action endpoints (validated like any serializer: a bad body is a 400) ---------
class BulkInput(serializers.Serializer):
    ids = serializers.ListField(child=serializers.IntegerField(), allow_empty=False, max_length=5000)
    enabled = serializers.BooleanField()


class RollbackInput(serializers.Serializer):
    version = serializers.IntegerField(min_value=1)


class PreviewInput(serializers.Serializer):
    template = serializers.PrimaryKeyRelatedField(queryset=ResponseTemplate.objects.all(), required=False)
    version = serializers.IntegerField(min_value=1, required=False)
    html = serializers.CharField(required=False, allow_blank=True, trim_whitespace=False)
    css = serializers.CharField(required=False, allow_blank=True, trim_whitespace=False)
    headers = serializers.DictField(child=serializers.CharField(allow_blank=True), required=False)
    status = serializers.ChoiceField(choices=ResponseTemplate.Status.choices, default=403)


class SimulateInput(serializers.Serializer):
    site_id = serializers.IntegerField()
    user_agents = serializers.ListField(child=serializers.CharField(max_length=1000, allow_blank=True),
                                        required=False, default=list, max_length=50)  # fmt: skip
    source_ids = serializers.ListField(child=serializers.IntegerField(), required=False, default=list)
    ips = serializers.ListField(child=serializers.CharField(max_length=64), required=False, default=list,
                                max_length=50)  # fmt: skip


def _valid(serializer_class, data) -> dict:
    s = serializer_class(data=data)
    s.is_valid(raise_exception=True)
    return s.validated_data


def _in_running_experiment(source_or_template_filter: Q) -> bool:
    return Experiment.objects.filter(source_or_template_filter, status=Experiment.Status.RUNNING).exists()


# --- network sources ------------------------------------------------------------------------------------
class SourceSerializer(serializers.ModelSerializer):
    experiments = serializers.IntegerField(source="experiment_count", read_only=True, default=0)

    class Meta:
        model = NetworkSource
        fields = ["id", "name", "group", "purpose", "cidr", "enabled", "notes", "experiments", "updated_at"]

    def validate_cidr(self, value):
        try:
            cidr = normalize(value)
        except InvalidSource as exc:
            raise serializers.ValidationError(str(exc)) from exc
        clash = NetworkSource.objects.filter(cidr=cidr).exclude(pk=getattr(self.instance, "pk", None)).first()
        if clash:
            raise serializers.ValidationError(f"{cidr} is already listed as “{clash.name}”")
        return cidr

    def validate(self, attrs):
        merged = {f: attrs.get(f, getattr(self.instance, f, None)) for f in ("cidr", "group", "enabled")}
        if merged["enabled"] is not False:
            _check_join([(merged["cidr"], merged["group"] or "")], "cidr")
        return attrs


def _check_join(pairs: list[tuple[str, str]], field: str = "detail") -> None:
    """A source may not bring the platform's own address into a network rule's group (check_sources_join)."""
    try:
        check_sources_join(pairs)
    except InvalidRule as exc:
        raise serializers.ValidationError({field: str(exc)}) from exc


def _source_fields(s: NetworkSource) -> dict:
    return {"name": s.name, "group": s.group, "purpose": s.purpose, "cidr": s.cidr, "enabled": s.enabled}


class SourceViewSet(viewsets.ModelViewSet):
    permission_classes = ADMIN
    serializer_class = SourceSerializer
    pagination_class = None

    def get_queryset(self):
        qs = NetworkSource.objects.annotate(experiment_count=Count("experiments", distinct=True))
        if group := self.request.query_params.get("group"):
            qs = qs.filter(group=group)
        return qs

    def perform_create(self, serializer):
        source = serializer.save(created_by=self.request.user)
        audit("source_created", source, actor=self.request.user, **_source_fields(source))

    def perform_update(self, serializer):
        before = _source_fields(serializer.instance)
        source = serializer.save()
        after = _source_fields(source)
        audit("source_updated", source, actor=self.request.user,
              changes={k: [before[k], after[k]] for k in after if before[k] != after[k]})  # fmt: skip

    def perform_destroy(self, instance):
        if _in_running_experiment(Q(sources=instance)):
            raise serializers.ValidationError({"detail": "A running experiment is scoped to it: stop it first"})
        audit("source_deleted", None, actor=self.request.user, **_source_fields(instance))
        instance.delete()

    @action(detail=False, methods=["post"])
    def bulk(self, request):
        """{"ids": [...], "enabled": bool}: switch many sources at once."""
        data = _valid(BulkInput, request.data)
        sources = list(NetworkSource.objects.filter(pk__in=data["ids"]))
        enabled = data["enabled"]
        with transaction.atomic():
            NetworkSource.objects.filter(pk__in=[s.pk for s in sources]).update(enabled=enabled)
            audit("sources_bulk", None, actor=request.user, sources=[s.cidr for s in sources], enabled=enabled)
        return Response({"updated": len(sources)})

    @action(detail=False, methods=["post"], url_path="add_many")
    def add_many(self, request):
        """A pool at once: {"addresses": text (lines, commas, spaces; "a-b" ranges), "name", "group", "notes",
        "enabled", "dry_run"}. All or nothing on a bad part; networks already listed are skipped and reported."""
        data = request.data
        found, bad = expand(str(data.get("addresses") or ""))
        listed = set(NetworkSource.objects.filter(cidr__in=found).values_list("cidr", flat=True))
        new = [c for c in found if c not in listed]
        out = {"new": new, "listed": sorted(listed), "errors": bad}
        name = str(data.get("name") or "").strip()[:80]
        if data.get("dry_run"):
            return Response(out)
        if bad or not new or not name:
            detail = "; ".join(bad) or ("Give it a name" if new else "Nothing new to add")
            return Response({**out, "detail": detail}, status=status.HTTP_400_BAD_REQUEST)
        group = str(data.get("group") or "").strip()[:80]
        if data.get("enabled", True) is not False:
            _check_join([(c, group) for c in new])
        with transaction.atomic():
            NetworkSource.objects.bulk_create(
                NetworkSource(name=name, group=group, cidr=c,
                              enabled=data.get("enabled", True) is not False, notes=str(data.get("notes") or ""),
                              created_by=request.user)
                for c in new
            )  # fmt: skip
            audit("sources_added", None, actor=request.user, name=name, sources=new[:200], count=len(new))
        return Response({**out, "created": len(new)}, status=status.HTTP_201_CREATED)

    @action(detail=False, methods=["get"], throttle_classes=[Heavy])
    def export(self, request):
        """Every source as CSV, in the columns an import reads back."""
        return csv_response("network-sources", [
            ("name", lambda s: s.name), ("group", lambda s: s.group), ("purpose", lambda s: s.purpose),
            ("cidr", lambda s: s.cidr), ("enabled", lambda s: s.enabled), ("notes", lambda s: s.notes),
        ], NetworkSource.objects.order_by("group", "name", "cidr").iterator())  # fmt: skip

    @action(detail=False, methods=["post"], url_path="import")
    def import_csv(self, request):
        """A CSV file (multipart "file") or {"csv": text}. All rows or none: every bad line is reported.
        "dry_run": validate only. Sources with a network already listed are updated."""
        upload = request.FILES.get("file")
        if (upload.size if upload else len(str(request.data.get("csv") or ""))) > MAX_IMPORT_BYTES:
            return _bad(f"The file is over {MAX_IMPORT_BYTES // 1024} KiB: split it")
        try:
            text = upload.read().decode("utf-8-sig") if upload else str(request.data.get("csv") or "")
        except UnicodeDecodeError:
            return _bad("The file is not UTF-8 text")
        try:
            rows = parse_csv(text)
        except ImportErrors as exc:
            return Response({"detail": str(exc), "errors": exc.errors}, status=status.HTTP_400_BAD_REQUEST)
        except InvalidSource as exc:
            return _bad(str(exc))
        _check_join([(r["cidr"], r["group"]) for r in rows if r["enabled"]])
        if str(request.data.get("dry_run", "")).lower() in ("1", "true", "yes"):
            return Response({"rows": len(rows), "dry_run": True})
        counts = import_rows(rows, request.user)
        audit("sources_imported", None, actor=request.user, rows=len(rows), **counts)
        return Response({"rows": len(rows), **counts})


# --- response templates ---------------------------------------------------------------------------------
class VersionSerializer(serializers.ModelSerializer):
    created_by = serializers.CharField(source="created_by.username", default=None)

    class Meta:
        model = ResponseTemplateVersion
        fields = ["id", "number", "html", "css", "headers", "note", "created_by", "created_at"]


class TemplateSerializer(serializers.ModelSerializer):
    """The template and its current content. Writing html/css/headers saves a new version."""

    html = serializers.CharField(write_only=True, required=False, trim_whitespace=False)
    css = serializers.CharField(write_only=True, required=False, allow_blank=True, trim_whitespace=False)
    headers = serializers.DictField(child=serializers.CharField(), write_only=True, required=False)
    note = serializers.CharField(write_only=True, required=False, allow_blank=True, max_length=200)
    current = VersionSerializer(read_only=True)
    versions = serializers.IntegerField(source="version_count", read_only=True, default=0)
    variants = serializers.IntegerField(source="variant_count", read_only=True, default=0)

    class Meta:
        model = ResponseTemplate
        fields = ["id", "name", "status", "description", "is_default", "builtin", "current", "versions", "variants",
                  "html", "css", "headers", "note", "updated_at"]  # fmt: skip
        read_only_fields = ["is_default", "builtin"]

    def validate_status(self, value):
        if self.instance and value != self.instance.status:
            raise serializers.ValidationError("A template keeps its status: make a new one for another")
        return value

    def validate(self, attrs):
        content = {k: attrs[k] for k in ("html", "css", "headers") if k in attrs}
        if not self.instance and "html" not in content:
            raise serializers.ValidationError({"html": "A new template needs its HTML"})
        if content:
            current = getattr(self.instance, "current", None)
            merged = {"html": content.get("html", current.html if current else ""),
                      "css": content.get("css", current.css if current else ""),
                      "headers": content.get("headers", current.headers if current else {})}  # fmt: skip
            try:
                merged["headers"] = tpl.validate_content(**merged)
            except tpl.InvalidTemplate as exc:
                raise serializers.ValidationError({"html": str(exc)}) from exc
            attrs["_content"] = merged
        return attrs

    @staticmethod
    def _pop_content(attrs):
        content = attrs.pop("_content", None)
        note = attrs.pop("note", "")
        for k in ("html", "css", "headers"):
            attrs.pop(k, None)
        return content, note

    def create(self, attrs):
        content, note = self._pop_content(attrs)
        user = self.context["request"].user
        template = ResponseTemplate.objects.create(**attrs, created_by=user)
        tpl.save_version(template, **content, note=note or "created", actor=user)
        template.refresh_from_db()
        return template

    def update(self, template, attrs):
        content, note = self._pop_content(attrs)
        template = super().update(template, attrs)
        if content:
            tpl.save_version(template, **content, note=note, actor=self.context["request"].user)
            template.refresh_from_db()
        return template


def _template_fields(t: ResponseTemplate) -> dict:
    return {"name": t.name, "status": t.status, "version": t.current.number if t.current else None,
            "is_default": t.is_default}  # fmt: skip


class TemplateViewSet(viewsets.ModelViewSet):
    permission_classes = ADMIN
    serializer_class = TemplateSerializer
    pagination_class = None

    def get_queryset(self):
        qs = ResponseTemplate.objects.select_related("current__created_by").annotate(
            version_count=Count("versions", distinct=True), variant_count=Count("variants", distinct=True)
        )
        if st := self.request.query_params.get("status"):
            qs = qs.filter(status=st)
        return qs

    def perform_create(self, serializer):
        t = serializer.save()
        audit("template_created", t, actor=self.request.user, **_template_fields(t))

    def perform_update(self, serializer):
        before = serializer.instance.current_id
        t = serializer.save()
        audit("template_updated", t, actor=self.request.user, new_version=t.current_id != before,
              **_template_fields(t))  # fmt: skip

    def perform_destroy(self, instance):
        if instance.is_default:
            raise serializers.ValidationError({"detail": "It is the default for its status: choose another first"})
        if instance.variants.exists():
            raise serializers.ValidationError({"detail": "An experiment's variant answers with it"})
        if gates := list(instance.gates.values_list("name", flat=True)):
            raise serializers.ValidationError({"detail": f"Gates answer with it: {', '.join(gates)}"})
        audit("template_deleted", None, actor=self.request.user, **_template_fields(instance))
        instance.delete()

    @action(detail=True, methods=["get"])
    def versions(self, request, pk=None):
        rows = self.get_object().versions.select_related("created_by")
        return Response(VersionSerializer(rows, many=True).data)

    @action(detail=True, methods=["post"])
    def rollback(self, request, pk=None):
        """{"version": n}: that version's content becomes current again, as a new version."""
        template = self.get_object()
        number = _valid(RollbackInput, request.data)["version"]
        try:
            version = tpl.rollback(template, number, request.user)
        except ResponseTemplateVersion.DoesNotExist:
            return _bad("No such version")
        audit("template_rollback", template, actor=request.user, to=number, version=version.number)
        return Response(TemplateSerializer(self.get_queryset().get(pk=template.pk)).data)

    @action(detail=True, methods=["post"])
    def default(self, request, pk=None):
        """{"is_default": bool}: answer every response of this status with this page (or with none)."""
        template = self.get_object()
        value = request.data.get("is_default")
        if not isinstance(value, bool):
            return _bad("Give is_default: true or false")
        if value and template.current_id is None:
            return _bad("The template has no content yet")
        tpl.make_default(template, value)
        audit("template_default", template, actor=request.user, **_template_fields(template))
        return Response(TemplateSerializer(self.get_queryset().get(pk=template.pk)).data)

    @action(detail=False, methods=["post"])
    def preview(self, request):
        """{"html", "css"?, "headers"?, "status"?}: the page and headers exactly as a client would get them,
        without saving anything; or {"template": id, "version": n?} for a saved one."""
        data = _valid(PreviewInput, request.data)
        if t := data.get("template"):
            try:
                v = t.versions.get(number=data["version"]) if data.get("version") else t.current
            except ResponseTemplateVersion.DoesNotExist:
                return _bad("No such version")
            if v is None:
                return _bad("The template has no content yet")
            html, css, headers, st = v.html, v.css, v.headers, t.status
        else:
            html, css, headers, st = data.get("html", ""), data.get("css", ""), data.get("headers", {}), data["status"]
        try:
            headers = tpl.validate_content(html, css, headers)
        except tpl.InvalidTemplate as exc:
            return _bad(str(exc))
        ref = tpl.TemplateRef(0, 0, 0, "preview", int(st), tpl.compose(html, css), headers)
        return Response({"status": ref.status, "body": ref.body, "headers": ref.response_headers,
                         "bytes": len(ref.body.encode()), "caddy": tpl.header_lines(ref, "\t")
                         + tpl.heredoc(ref.body, ref.status, "\t")})  # fmt: skip


# --- simulator ------------------------------------------------------------------------------------------
@api_view(["POST"])
@permission_classes(ADMIN)
def simulate(request):
    """{"site_id", "user_agents"?: [str], "source_ids"?: [id], "ips"?: [str]}: what the site's current policy
    (as the platform would generate it now, applied or not) answers each client. Nothing is sent anywhere."""
    data = _valid(SimulateInput, request.data)
    site = sites_for(request.user).filter(pk=data["site_id"]).select_related("domain").first()
    if site is None:
        return _bad("No such site")
    policy = effective_policy(site)
    agents = [{"label": ua[:60], "ua": ua} for ua in data["user_agents"] if ua.strip()]
    agents = agents or sim.default_user_agents(policy)
    sources = NetworkSource.objects.filter(enabled=True)
    sources = list(sources.filter(pk__in=data["source_ids"]) if data["source_ids"] else sources)
    if missing := sorted(set(data["source_ids"]) - {s.pk for s in sources}):  # not silently left out of the answer
        return _bad(f"No enabled network source with id {', '.join(map(str, missing))}")
    addresses = sim.default_addresses(sources)
    for ip in data["ips"]:
        try:
            addresses.append({"label": ip, "ip": normalize(ip).split("/")[0], "source": None})
        except InvalidSource as exc:
            return _bad(str(exc))
    return Response({"site": site.domain.name, "scope": list(policy.scope) if policy.scope is not None else None,
                     "rows": sim.simulate(policy, agents, addresses)})  # fmt: skip
