"""Crawler Access, gates and published IP lists (admins).

A gate opens its sites only to the clients chosen on it: bots by User-Agent (registry rules), published IP lists
and Network Sources groups; everyone else gets its template's answer (apps.crawlers.policy). Like any rule change,
saving one only changes what the platform would generate: its sites show as pending until an apply.

Published IP lists are read from their URLs daily (apps.traffic.ranges): the shipped ones (Google's groups, Bing,
OpenAI, …) and any an admin adds in the same form.
"""

from django.db import transaction
from django.db.models import Count
from rest_framework import mixins, serializers, viewsets
from rest_framework.decorators import action
from rest_framework.response import Response

from apps.crawlers.models import AccessGate, CrawlerRule, GateSite, NetworkSource, ResponseTemplate
from apps.crawlers.policy import GATE_STATUSES
from apps.crawlers.services import audit
from apps.sites.models import Site
from apps.traffic import ranges
from apps.traffic.models import BotRanges

from .crawlers import ADMIN, _bad


# --- gates ----------------------------------------------------------------------------------------------
class GateSerializer(serializers.ModelSerializer):
    rules = serializers.PrimaryKeyRelatedField(queryset=CrawlerRule.objects.all(), many=True, required=False)
    lists = serializers.PrimaryKeyRelatedField(queryset=BotRanges.objects.exclude(name=ranges.PLATFORM), many=True,
                                               required=False)  # fmt: skip
    groups = serializers.ListField(child=serializers.CharField(max_length=80), required=False)
    template = serializers.PrimaryKeyRelatedField(queryset=ResponseTemplate.objects.all())
    site_ids = serializers.ListField(child=serializers.IntegerField(), required=False, max_length=20000)

    class Meta:
        model = AccessGate
        fields = ["id", "name", "enabled", "rules", "lists", "groups", "template", "retry_after", "notes",
                  "site_ids", "updated_at"]  # fmt: skip

    def to_representation(self, gate):
        data = super().to_representation(gate)
        data["site_ids"] = sorted(gate.site_links.values_list("site_id", flat=True))
        return data

    def validate_template(self, value):
        if value.status not in GATE_STATUSES:
            raise serializers.ValidationError("A gate answers 403, 404, 410, 500 or 503: pick such a template")
        return value

    def validate_lists(self, value):
        if empty := [r.name for r in value if not r.cidrs]:
            raise serializers.ValidationError(f"Not read yet (no addresses): {', '.join(empty)}")
        return value

    def validate_groups(self, value):
        groups = sorted({g.strip() for g in value if g.strip()})
        known = set(NetworkSource.objects.filter(group__in=groups, enabled=True).values_list("group", flat=True))
        if missing := [g for g in groups if g not in known]:
            raise serializers.ValidationError(f"No enabled Network Sources in: {', '.join(missing)}")
        return groups

    def validate_site_ids(self, value):
        ids = sorted(set(value))
        found = set(Site.objects.filter(pk__in=ids).values_list("pk", flat=True))
        if missing := [i for i in ids if i not in found]:
            raise serializers.ValidationError(f"No such sites: {missing[:10]}")
        taken = (GateSite.objects.filter(site_id__in=ids).exclude(gate=self.instance)
                 .select_related("site__domain", "gate"))  # fmt: skip
        if clash := taken.first():
            raise serializers.ValidationError(
                f"{clash.site} is behind “{clash.gate}” already ({taken.count()} such site(s)): a site has one gate"
            )
        return ids

    def validate(self, attrs):
        """It lets someone in, counting what this change leaves as it was."""
        gate = self.instance

        def kept(field):
            if field in attrs:
                return attrs[field]
            if gate is None:
                return []
            return gate.groups if field == "groups" else list(getattr(gate, field).all())

        if not any(kept(f) for f in ("rules", "lists", "groups")):
            raise serializers.ValidationError("Choose whom the sites stay open to: bots, IP lists or groups")
        return attrs

    def _save_sites(self, gate, site_ids):
        if site_ids is None:
            return
        GateSite.objects.filter(gate=gate).exclude(site_id__in=site_ids).delete()
        have = set(GateSite.objects.filter(gate=gate).values_list("site_id", flat=True))
        GateSite.objects.bulk_create([GateSite(gate=gate, site_id=i) for i in site_ids if i not in have])

    @transaction.atomic
    def create(self, data):
        site_ids = data.pop("site_ids", [])
        gate = super().create(data)
        self._save_sites(gate, site_ids)
        return gate

    @transaction.atomic
    def update(self, gate, data):
        site_ids = data.pop("site_ids", None)
        gate = super().update(gate, data)
        self._save_sites(gate, site_ids)
        return gate


def _gate_fields(gate: AccessGate) -> dict:
    return {"enabled": gate.enabled, "rules": sorted(gate.rules.values_list("name", flat=True)),
            "lists": sorted(gate.lists.values_list("name", flat=True)), "groups": gate.groups,
            "template": gate.template.name, "sites": gate.site_links.count()}  # fmt: skip


class GateViewSet(viewsets.ModelViewSet):
    permission_classes = ADMIN
    serializer_class = GateSerializer
    pagination_class = None

    def get_queryset(self):
        return AccessGate.objects.select_related("template").prefetch_related("rules", "lists")

    def perform_create(self, serializer):
        gate = serializer.save(created_by=self.request.user)
        audit("gate_created", gate, actor=self.request.user, **_gate_fields(gate))

    def perform_update(self, serializer):
        before = _gate_fields(serializer.instance)
        gate = serializer.save()
        after = _gate_fields(gate)
        audit("gate_updated", gate, actor=self.request.user,
              changes={k: [before[k], after[k]] for k in after if before[k] != after[k]})  # fmt: skip

    def perform_destroy(self, instance):
        audit("gate_deleted", None, actor=self.request.user, name=instance.name, **_gate_fields(instance))
        instance.delete()


# --- published IP lists ---------------------------------------------------------------------------------
class IpListSerializer(serializers.ModelSerializer):
    prefixes = serializers.SerializerMethodField()
    gates = serializers.IntegerField(source="gate_count", read_only=True, default=0)

    class Meta:
        model = BotRanges
        fields = ["id", "name", "label", "url", "builtin", "prefixes", "fetched_at", "error", "gates"]
        read_only_fields = ["builtin", "fetched_at", "error"]

    def get_prefixes(self, row) -> int:
        return len(row.cidrs or [])

    def validate(self, attrs):
        try:
            ranges.validate_new(attrs.get("name", ""), attrs.get("url", ""))
        except ranges.InvalidList as exc:
            raise serializers.ValidationError(str(exc)) from exc
        return attrs


class IpListViewSet(mixins.ListModelMixin, mixins.CreateModelMixin, mixins.DestroyModelMixin,
                    viewsets.GenericViewSet):  # fmt: skip
    """GET the lists (the shipped ones included); POST {name, label, url}: a new list, read at once; DELETE one
    an admin added and no gate uses; POST <id>/refresh/: read it again now."""

    permission_classes = ADMIN
    serializer_class = IpListSerializer
    pagination_class = None

    def get_queryset(self):
        return (BotRanges.objects.exclude(name=ranges.PLATFORM).annotate(gate_count=Count("gates"))
                .order_by("-builtin", "name"))  # fmt: skip

    def list(self, request, *args, **kwargs):
        ranges.ensure_builtin()
        return super().list(request, *args, **kwargs)

    def perform_create(self, serializer):
        row = serializer.save()
        ranges.fetch(row)
        audit("ip_list_added", None, actor=self.request.user, name=row.name, url=row.url)
        serializer.instance = self.get_queryset().get(pk=row.pk)

    def destroy(self, request, *args, **kwargs):
        row = self.get_object()
        if row.builtin:
            return _bad("A list shipped with the platform stays")
        if row.gate_count:
            return _bad(f"{row.gate_count} gate(s) open sites to it: take it off them first")
        audit("ip_list_deleted", None, actor=request.user, name=row.name, url=row.url)
        row.delete()
        return Response(status=204)

    @action(detail=False, methods=["get"])
    def catalogue(self, request):
        """Known lists in the same form, not added yet: [{name, label, url, note}]."""
        have = set(BotRanges.objects.values_list("url", flat=True))
        return Response([{"name": n, "label": label, "url": url, "note": note}
                         for n, (label, url, note) in ranges.CATALOGUE.items() if url not in have])  # fmt: skip

    @action(detail=True, methods=["post"])
    def refresh(self, request, pk=None):
        row = self.get_object()
        if not row.url:
            return _bad("This list has no URL")
        ranges.fetch(row)
        return Response(self.get_serializer(self.get_queryset().get(pk=row.pk)).data)
