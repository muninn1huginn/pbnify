"""Crawler Access: the User-Agent registry, network rules, per-site policies, rollouts, experiments, change log.

Admins change everything here; an operator can see the policy of a site in their projects. A change to a
rule or an override only changes what the platform would generate: servers get it through an apply (a
rollout), which validates, health-checks and rolls back per site.
"""

import hashlib
import secrets

from django.db import transaction
from django.db.models import Count, OuterRef, Q, Subquery
from django.db.models.functions import Coalesce
from rest_framework import mixins, serializers, status, viewsets
from rest_framework.decorators import action, api_view, permission_classes
from rest_framework.response import Response

from apps.core import remote
from apps.core.models import AuditLog
from apps.crawlers import tasks as crawler_tasks
from apps.crawlers.models import (
    ACTION_STATUS,
    BLOCKING,
    NETWORK_ACTIONS,
    AccessGate,
    Action,
    Category,
    CrawlerRule,
    Experiment,
    ExperimentVariant,
    NetworkRule,
    NetworkSource,
    ResponseTemplate,
    Rollout,
    SiteAccessState,
    SiteCrawlerOverride,
    SiteNetworkOverride,
)
from apps.crawlers.policy import (
    GATE_STATUSES,
    InvalidRule,
    check_network_group,
    effective_policy,
    validate_network_action,
    validate_rule,
)
from apps.crawlers.services import (
    ExperimentError,
    audit,
    deployed_sites,
    pending_site_ids,
    start_experiment,
    start_rollout,
    stop_experiment,
)
from apps.crawlers.signatures import SEARCH_ENGINE_TOKENS
from apps.crawlers.templates import template_statuses
from apps.projects.access import sites_for
from apps.sites.models import Site

from .permissions import IsAdmin, SecondFactorDone

ADMIN = [IsAdmin, SecondFactorDone]


def _choices(choices):
    return [{"value": v, "label": label} for v, label in choices]


def _bad(detail) -> Response:
    return Response({"detail": detail}, status=status.HTTP_400_BAD_REQUEST)


# --- registry -------------------------------------------------------------------------------------------
class RuleSerializer(serializers.ModelSerializer):
    sites_overridden = serializers.IntegerField(read_only=True, default=0)

    class Meta:
        model = CrawlerRule
        fields = ["id", "name", "category", "pattern", "match", "action", "enabled", "retry_after", "rate_events",
                  "rate_window", "sample_user_agent", "notes", "sites_overridden", "updated_at"]  # fmt: skip

    def validate(self, attrs):
        merged = {f: attrs.get(f, getattr(self.instance, f, None)) for f in ("pattern", "match", "category", "action")}
        merged["match"] = merged["match"] or CrawlerRule.Match.CONTAINS
        merged["action"] = merged["action"] or Action.ALLOW
        try:
            validate_rule(**merged)
            # an override or a running test may give the rule another action: none of them may block a search engine
            if self.instance and merged["category"] == Category.SEARCH_ENGINES:
                if self.instance.overrides.filter(action__in=BLOCKING).exists():
                    raise InvalidRule("Some sites block this client: clear their overrides first")
        except InvalidRule as exc:
            raise serializers.ValidationError({"pattern": str(exc)}) from exc
        return attrs


class RuleViewSet(viewsets.ModelViewSet):
    permission_classes = ADMIN
    serializer_class = RuleSerializer
    pagination_class = None

    def get_queryset(self):
        qs = CrawlerRule.objects.annotate(sites_overridden=Count("overrides"))
        if category := self.request.query_params.get("category"):
            qs = qs.filter(category=category)
        return qs

    def perform_create(self, serializer):
        rule = serializer.save(created_by=self.request.user)
        audit("rule_created", rule, actor=self.request.user, **_rule_fields(rule))

    def perform_update(self, serializer):
        before = _rule_fields(serializer.instance)
        rule = serializer.save()
        after = _rule_fields(rule)
        audit("rule_updated", rule, actor=self.request.user,
              changes={k: [before[k], after[k]] for k in after if before[k] != after[k]})  # fmt: skip

    def perform_destroy(self, instance):
        if instance.experiments.filter(status=Experiment.Status.RUNNING).exists():
            raise serializers.ValidationError({"detail": "A running experiment tests this client: stop it first"})
        audit("rule_deleted", None, actor=self.request.user, name=instance.name, **_rule_fields(instance))
        instance.delete()

    @action(detail=False, methods=["post"])
    def bulk(self, request):
        """{"ids": [...], "enabled": bool?, "action": str?}: switch or re-point many rules at once."""
        ids = request.data.get("ids") or []
        changes = {k: request.data[k] for k in ("enabled", "action") if k in request.data}
        if not ids or not changes:
            return _bad("Give ids and enabled and/or action")
        if "action" in changes and changes["action"] not in Action.values:
            return _bad("Unknown action")
        rules = list(CrawlerRule.objects.filter(pk__in=ids))
        try:
            for rule in rules:
                validate_rule(pattern=rule.pattern, match=rule.match, category=rule.category,
                              action=changes.get("action", rule.action))  # fmt: skip
        except InvalidRule as exc:
            return _bad(f"{rule.name}: {exc}")
        with transaction.atomic():
            CrawlerRule.objects.filter(pk__in=[r.pk for r in rules]).update(**changes)
            audit("rules_bulk", None, actor=request.user, rules=[r.name for r in rules],
                  **{("rule_action" if k == "action" else k): v for k, v in changes.items()})  # fmt: skip
        return Response({"updated": len(rules)})


def _rule_fields(rule) -> dict:
    # "rule_action": the change log entry's own "action" names the event
    return {"category": rule.category, "pattern": rule.pattern, "match": rule.match, "rule_action": rule.action,
            "enabled": rule.enabled}  # fmt: skip


# --- network rules --------------------------------------------------------------------------------------
class NetworkRuleSerializer(serializers.ModelSerializer):
    networks = serializers.IntegerField(read_only=True, default=0)
    sites_overridden = serializers.IntegerField(read_only=True, default=0)

    class Meta:
        model = NetworkRule
        fields = ["id", "name", "group", "action", "enabled", "retry_after", "notes", "networks", "sites_overridden",
                  "updated_at"]  # fmt: skip

    def validate_group(self, value):
        value = value.strip()
        if not NetworkSource.objects.filter(group=value).exists():
            raise serializers.ValidationError(f"No Network Sources group “{value}”: add its addresses there first")
        try:
            check_network_group(value)
        except InvalidRule as exc:
            raise serializers.ValidationError(str(exc)) from exc
        return value

    def validate_action(self, value):
        try:
            validate_network_action(value)
        except InvalidRule as exc:
            raise serializers.ValidationError(str(exc)) from exc
        return value


def network_rules_annotated():
    """Network rules with how many enabled networks their group has now and how many sites set them."""
    enabled_nets = NetworkSource.objects.filter(group=OuterRef("group"), enabled=True).values("group")
    return NetworkRule.objects.annotate(
        networks=Coalesce(Subquery(enabled_nets.annotate(n=Count("pk")).values("n")[:1]), 0),
        sites_overridden=Count("overrides", distinct=True),
    )


def _network_rule_fields(rule) -> dict:
    return {"group": rule.group, "rule_action": rule.action, "enabled": rule.enabled}


class NetworkRuleViewSet(viewsets.ModelViewSet):
    permission_classes = ADMIN
    serializer_class = NetworkRuleSerializer
    pagination_class = None

    def get_queryset(self):
        return network_rules_annotated()

    def perform_create(self, serializer):
        rule = serializer.save(created_by=self.request.user)
        audit("network_rule_created", rule, actor=self.request.user, **_network_rule_fields(rule))
        serializer.instance = self.get_queryset().get(pk=rule.pk)  # answered with its counts, as the list shows it

    def perform_update(self, serializer):
        before = _network_rule_fields(serializer.instance)
        rule = serializer.save()
        after = _network_rule_fields(rule)
        audit("network_rule_updated", rule, actor=self.request.user,
              changes={k: [before[k], after[k]] for k in after if before[k] != after[k]})  # fmt: skip
        serializer.instance = self.get_queryset().get(pk=rule.pk)

    def perform_destroy(self, instance):
        audit("network_rule_deleted", None, actor=self.request.user, name=instance.name,
              **_network_rule_fields(instance))  # fmt: skip
        instance.delete()

    @action(detail=False, methods=["post"])
    def bulk(self, request):
        """{"ids": [...], "enabled": bool?, "action": str?}: switch or re-point many network rules at once."""
        ids = request.data.get("ids") or []
        changes = {k: request.data[k] for k in ("enabled", "action") if k in request.data}
        if not ids or not changes:
            return _bad("Give ids and enabled and/or action")
        try:
            if "action" in changes:
                validate_network_action(changes["action"])
        except InvalidRule as exc:
            return _bad(str(exc))
        rules = list(NetworkRule.objects.filter(pk__in=ids))
        with transaction.atomic():
            NetworkRule.objects.filter(pk__in=[r.pk for r in rules]).update(**changes)
            audit("network_rules_bulk", None, actor=request.user, rules=[r.name for r in rules],
                  **{("rule_action" if k == "action" else k): v for k, v in changes.items()})  # fmt: skip
        return Response({"updated": len(rules)})


PENDING_SAMPLE = 20


def _pending_summary(deployed) -> dict:
    """How many sites wait for an apply, and the first few by name: the page never carries every site."""
    ids = pending_site_ids(deployed)
    sample = deployed.filter(pk__in=ids).order_by("domain__name").values("pk", "domain__name")[:PENDING_SAMPLE]
    return {"pending_count": len(ids), "pending_sample": [{"id": s["pk"], "domain": s["domain__name"]} for s in sample]}


SITE_PAGE = 50


@api_view(["GET"])
@permission_classes(ADMIN)
def sites(request):
    """Deployed sites to pick from, searched on the server: ?q= (domain contains), ?ids=1,2 (these, e.g. the ones
    already picked), ?pending=1 (waiting for an apply), ?limit= (at most SITE_PAGE). {"count", "results"}."""
    qs = deployed_sites().order_by("domain__name")
    if q := request.query_params.get("q", "").strip():
        qs = qs.filter(domain__name__icontains=q)
    if ids := request.query_params.get("ids"):
        try:
            qs = qs.filter(pk__in=[int(i) for i in ids.split(",") if i])
        except ValueError:
            return _bad("ids: numbers separated by commas")
    if request.query_params.get("pending") in ("1", "true"):
        qs = qs.filter(pk__in=pending_site_ids(qs))
    try:
        limit = max(1, min(int(request.query_params.get("limit", SITE_PAGE)), SITE_PAGE))
    except ValueError:
        return _bad("limit: a number")
    rows = qs.values("pk", "domain__name", "server__name")[:limit]
    return Response({"count": qs.count(), "results": [{"id": r["pk"], "domain": r["domain__name"],
                                                       "server": r["server__name"]} for r in rows]})  # fmt: skip


@api_view(["GET"])
@permission_classes(ADMIN)
def overview(request):
    deployed = deployed_sites()
    return Response({
        "categories": _choices(Category.choices),
        "actions": _choices(Action.choices),
        "matches": _choices(CrawlerRule.Match.choices),
        "search_engine_tokens": SEARCH_ENGINE_TOKENS,
        "rules": CrawlerRule.objects.count(),
        "enabled": CrawlerRule.objects.filter(enabled=True).count(),
        "deployed_count": deployed.count(),
        **_pending_summary(deployed),
        "running_experiments": Experiment.objects.filter(status=Experiment.Status.RUNNING).count(),
        "network_rules": NetworkRule.objects.count(),
        "network_rules_enabled": NetworkRule.objects.filter(enabled=True).count(),
        "gates": AccessGate.objects.count(),
        "gate_statuses": list(GATE_STATUSES),
        "network_actions": [a for a in _choices(Action.choices) if a["value"] in NETWORK_ACTIONS],
        "action_statuses": {a: code for a, code in ACTION_STATUS.items()},
        "environments": _choices(Experiment.Environment.choices),
        "purposes": _choices(NetworkSource.Purpose.choices),
        "template_statuses": template_statuses(),
        "sources": NetworkSource.objects.count(),
        "sources_enabled": NetworkSource.objects.filter(enabled=True).count(),
        "templates": ResponseTemplate.objects.count(),
        "default_templates": {t.status: {"id": t.pk, "name": t.name}
                              for t in ResponseTemplate.objects.filter(is_default=True)},
    })  # fmt: skip


# --- one site -------------------------------------------------------------------------------------------
def _entries(policy) -> list[dict]:
    out = []
    for e in policy.entries:
        page = policy.template_for(e)
        out.append({"rule": e.rule_id, "name": e.name, "category": e.category, "action": e.action,
                    "source": e.source, "template": f"{page.name} v{page.number}" if page else None})  # fmt: skip
    return out


def _network_entries(policy) -> list[dict]:
    out = []
    for e in policy.networks:
        page = policy.template_for(e)
        out.append({"rule": e.rule_id, "name": e.name, "action": e.action, "source": e.source,
                    "networks": len(e.networks),
                    "template": f"{page.name} v{page.number}" if page else None})  # fmt: skip
    return out


def _gate_entry(policy) -> dict | None:
    """The gate the site is behind: whom it lets in and what everyone else gets."""
    if policy.gate is None:
        return None
    e, page = policy.gate.entry, policy.template_for(policy.gate.entry)
    return {"id": e.rule_id, "name": e.name, "action": e.action, "status": ACTION_STATUS[e.action],
            "user_agents": len(policy.gate.regexes), "networks": len(policy.gate.networks),
            "template": f"{page.name} v{page.number}" if page else None}  # fmt: skip


def _site_policy(site) -> dict:
    policy = effective_policy(site)
    state = SiteAccessState.objects.filter(site=site).first()
    overrides = dict(SiteCrawlerOverride.objects.filter(site=site).values_list("rule_id", "action"))
    net_overrides = dict(SiteNetworkOverride.objects.filter(site=site).values_list("rule_id", "action"))
    return {
        "site": site.pk,
        "domain": site.domain.name,
        "deployed": site.server_id is not None and bool(site.current_release),
        "logging": policy.logging,
        "entries": _entries(policy),
        # a controlled experiment: what its test sources get instead
        "scoped": {"scope": list(policy.scope), "entries": _entries(policy.scoped)} if policy.scoped else None,
        "overrides": {str(k): v for k, v in overrides.items()},
        "networks": _network_entries(policy),
        "network_overrides": {str(k): v for k, v in net_overrides.items()},
        "gate": _gate_entry(policy),
        "caddy": policy.render(),
        "pending": (state.applied_hash if state else "") != policy.access_hash(),
        "applied_at": state.applied_at if state else None,
        "has_previous": bool(state and state.previous_config),
        "last_result": state.last_result if state else {},
    }


def site_policy(request, site) -> Response:
    """GET: the site's effective policy. PUT (admins) {"overrides": {rule_id: action|null}, "network_overrides":
    {network rule id: action|null}}: set or clear. Served as /api/sites/<id>/crawler_policy/, so only those who see
    the site get here."""
    if request.method == "PUT":
        if not request.user.is_superuser:
            return Response({"detail": "Only admins can do this"}, status=status.HTTP_403_FORBIDDEN)
        error = _set_all_overrides([site], request.data, request.user)
        if error:
            return _bad(error)
    return Response(_site_policy(site))


def _set_all_overrides(sites, data, user) -> str | None:
    """Both kinds in one transaction: a refusal of either leaves the sites as they were."""
    overrides, net_overrides = data.get("overrides") or {}, data.get("network_overrides") or {}
    if not isinstance(overrides, dict) or not isinstance(net_overrides, dict):
        return "overrides and network_overrides: {rule id: action or null}"
    with transaction.atomic():
        error = (_set_overrides(sites, overrides, user) if overrides else None) or (
            _set_network_overrides(sites, net_overrides, user) if net_overrides else None)  # fmt: skip
        if error:
            transaction.set_rollback(True)
    return error


def _set_network_overrides(sites, overrides: dict, user) -> str | None:
    rules = {str(r.pk): r for r in NetworkRule.objects.filter(pk__in=[k for k in overrides if str(k).isdigit()])}
    for rule_id, act in overrides.items():
        if str(rule_id) not in rules:
            return f"No network rule {rule_id}"
        if act is None:
            continue
        try:
            validate_network_action(act)
        except InvalidRule as exc:
            return f"{rules[str(rule_id)].name}: {exc}"
    with transaction.atomic():
        for site in sites:
            for rule_id, act in overrides.items():
                rule = rules[str(rule_id)]
                if act is None:
                    SiteNetworkOverride.objects.filter(site=site, rule=rule).delete()
                else:
                    SiteNetworkOverride.objects.update_or_create(site=site, rule=rule, defaults={"action": act})
        audit("network_overrides", None, actor=user, sites=[s.domain.name for s in sites][:500],
              overrides={rules[str(k)].name: v for k, v in overrides.items()})  # fmt: skip
    return None


def _set_overrides(sites, overrides: dict, user) -> str | None:
    rules = {str(r.pk): r for r in CrawlerRule.objects.filter(pk__in=[k for k in overrides if str(k).isdigit()])}
    for rule_id, act in overrides.items():
        rule = rules.get(str(rule_id))
        if rule is None:
            return f"No rule {rule_id}"
        if act is None:
            continue
        if act not in Action.values:
            return f"Unknown action {act}"
        try:
            validate_rule(pattern=rule.pattern, match=rule.match, category=rule.category, action=act)
        except InvalidRule as exc:
            return f"{rule.name}: {exc}"
    with transaction.atomic():
        for site in sites:
            for rule_id, act in overrides.items():
                rule = rules[str(rule_id)]
                if act is None:
                    SiteCrawlerOverride.objects.filter(site=site, rule=rule).delete()
                else:
                    SiteCrawlerOverride.objects.update_or_create(site=site, rule=rule, defaults={"action": act})
        audit("overrides", None, actor=user, sites=[s.domain.name for s in sites][:500],
              overrides={rules[str(k)].name: v for k, v in overrides.items()})  # fmt: skip
    return None


def share_of(site_ids: list[int], percent: int, seed: str) -> list[int]:
    """`percent` of the sites, picked by a hash of the seed and the site: the same seed picks the same sites, so a
    "half" can be shown, recorded and repeated; a new seed picks another half."""
    if percent >= 100:
        return sorted(site_ids)
    ranked = sorted(site_ids, key=lambda i: hashlib.sha256(f"{seed}:{i}".encode()).hexdigest())
    return sorted(ranked[: max(1, round(len(site_ids) * percent / 100))])


@api_view(["POST"])
@permission_classes(ADMIN)
def bulk_overrides(request):
    """The same per-site setting on many sites. {"overrides": {rule_id: action|null}} and/or {"network_overrides":
    {network rule id: action|null}}, and the sites as one of "site_ids": [...], "project": id, "all": true (deployed
    sites only), optionally "share": 1-100 percent of them picked by "seed". "dry_run": true only says which sites
    it would be. → {"sites", "of", "sample", "seed"}."""
    data = request.data
    pool = deployed_sites().filter(pk__in=sites_for(request.user).values("pk"))
    if data.get("all"):
        pass
    elif data.get("project"):
        pool = pool.filter(domain__project_id=data["project"])
    elif data.get("site_ids"):
        pool = sites_for(request.user).filter(pk__in=data["site_ids"])  # as before: any site the user sees
    else:
        return _bad("Pick the sites: site_ids, project or all")
    try:
        percent = min(100, max(1, int(data.get("share") or 100)))
    except (TypeError, ValueError):
        return _bad("share: a percent, 1-100")
    seed = str(data.get("seed") or "")[:40] or secrets.token_hex(4)
    ids = share_of(list(pool.values_list("pk", flat=True)), percent, seed)
    if not ids:
        return _bad("No sites")
    sites = list(Site.objects.filter(pk__in=ids).select_related("domain").order_by("domain__name"))
    out = {"sites": len(sites), "of": pool.count(), "sample": [s.domain.name for s in sites[:30]], "seed": seed}
    if data.get("dry_run"):
        return Response(out)
    if not (data.get("overrides") or data.get("network_overrides")):
        return _bad("Pick the rules and what the sites do")
    error = _set_all_overrides(sites, data, request.user)
    return _bad(error) if error else Response(out)


def site_rollback(request, site) -> Response:
    """Put the site's previous Caddy config back on its server (the one before the last apply or deploy)."""
    if not request.user.is_superuser:
        return Response({"detail": "Only admins can do this"}, status=status.HTTP_403_FORBIDDEN)
    if site.server_id is None or not site.current_release:
        return _bad("The site is not deployed")
    try:
        result = remote.call(crawler_tasks.rollback_site, site.pk, request.user.pk, queue="deploy")
    except remote.RemoteFailed as exc:
        return Response({"detail": f"Rollback failed: {exc}"[:500]}, status=status.HTTP_502_BAD_GATEWAY)
    return Response({**result, "policy": _site_policy(site)})


# --- applying -------------------------------------------------------------------------------------------
class RolloutSerializer(serializers.ModelSerializer):
    created_by = serializers.CharField(source="created_by.username", default=None)
    failed = serializers.SerializerMethodField()
    done = serializers.SerializerMethodField()

    class Meta:
        model = Rollout
        fields = ["id", "reason", "status", "site_ids", "batch_size", "results", "created_by", "created_at",
                  "finished_at", "failed", "done"]  # fmt: skip

    def get_failed(self, obj):
        return sum(1 for r in obj.results.values() if not r.get("ok"))

    def get_done(self, obj):
        return len(obj.results)


@api_view(["POST"])
@permission_classes(ADMIN)
def apply(request):
    """{"site_ids": [...]?, "batch_size": n?}: apply the current policy; no ids = every site with changes."""
    ids = request.data.get("site_ids")
    if ids:
        site_ids = list(deployed_sites().filter(pk__in=ids).values_list("pk", flat=True))
    else:
        site_ids = pending_site_ids()
    if not site_ids:
        return _bad("Nothing to apply: no deployed site has changes")
    size = request.data.get("batch_size")
    rollout = start_rollout(site_ids, request.data.get("reason") or "policy change", request.user,
                            int(size) if size else None)  # fmt: skip
    return Response(RolloutSerializer(rollout).data, status=status.HTTP_201_CREATED)


class RolloutViewSet(viewsets.ReadOnlyModelViewSet):
    permission_classes = ADMIN
    serializer_class = RolloutSerializer
    queryset = Rollout.objects.select_related("created_by")


# --- experiments ----------------------------------------------------------------------------------------
class VariantSerializer(serializers.ModelSerializer):
    template = serializers.PrimaryKeyRelatedField(queryset=ResponseTemplate.objects.all(), allow_null=True,
                                                  required=False)  # fmt: skip
    template_name = serializers.CharField(source="template.name", read_only=True, default=None)

    class Meta:
        model = ExperimentVariant
        fields = ["key", "name", "action", "weight", "template", "template_name"]

    def validate(self, attrs):
        template, status_code = attrs.get("template"), ACTION_STATUS.get(attrs.get("action"))
        if template is not None and template.status != status_code:
            raise serializers.ValidationError({"template": f"{template.name} is a {template.status} page; this "
                                               f"variant answers {status_code or 'with the site itself'}"})  # fmt: skip
        return attrs


class ExperimentSerializer(serializers.ModelSerializer):
    variants = VariantSerializer(many=True)
    site_count = serializers.SerializerMethodField()

    class Meta:
        model = Experiment
        fields = ["id", "name", "hypothesis", "status", "environment", "sources", "rules", "sites", "variants", "seed",
                  "started_at", "stopped_at", "created_at", "site_count"]  # fmt: skip
        read_only_fields = ["status", "seed", "started_at", "stopped_at"]

    def get_site_count(self, obj):
        return obj.sites.count()

    def validate_variants(self, variants):
        keys = [v["key"] for v in variants]
        if len(variants) < 2 or len(set(keys)) != len(keys):
            raise serializers.ValidationError("Two or more variants with distinct keys")
        if any(v["weight"] < 1 for v in variants if "weight" in v):
            raise serializers.ValidationError("Weights are 1 or more")
        return variants

    def save_variants(self, exp, variants):
        exp.variants.all().delete()
        for v in variants:
            ExperimentVariant.objects.create(experiment=exp, **v)

    def create(self, data):
        variants = data.pop("variants")
        exp = super().create(data)
        self.save_variants(exp, variants)
        return exp

    def update(self, exp, data):
        if exp.status != Experiment.Status.DRAFT:
            raise serializers.ValidationError({"detail": "Only a draft can be changed"})
        variants = data.pop("variants", None)
        exp = super().update(exp, data)
        if variants is not None:
            self.save_variants(exp, variants)
        return exp


class ExperimentViewSet(mixins.ListModelMixin, mixins.RetrieveModelMixin, mixins.CreateModelMixin,
                        mixins.UpdateModelMixin, mixins.DestroyModelMixin, viewsets.GenericViewSet):  # fmt: skip
    permission_classes = ADMIN
    serializer_class = ExperimentSerializer
    queryset = Experiment.objects.prefetch_related("variants__template", "rules", "sites", "sources")

    def perform_create(self, serializer):
        exp = serializer.save(created_by=self.request.user)
        audit("experiment_created", exp, actor=self.request.user)

    def perform_update(self, serializer):
        # a draft's edits (environment, sources, variants and their pages) belong in the Change Log like any other
        exp = serializer.save()
        audit("experiment_updated", exp, actor=self.request.user, environment=exp.environment,
              fields=sorted(k for k in self.request.data if k in ExperimentSerializer.Meta.fields))  # fmt: skip

    def perform_destroy(self, instance):
        if instance.status == Experiment.Status.RUNNING:
            raise serializers.ValidationError({"detail": "Stop the experiment first"})
        audit("experiment_deleted", None, actor=self.request.user, name=instance.name)
        instance.delete()

    @action(detail=True, methods=["post"])
    def start(self, request, pk=None):
        try:
            rollout = start_experiment(self.get_object(), request.user)
        except ExperimentError as exc:
            return _bad(str(exc))
        return Response({"rollout": RolloutSerializer(rollout).data})

    @action(detail=True, methods=["post"])
    def stop(self, request, pk=None):
        try:
            rollout = stop_experiment(self.get_object(), request.user)
        except ExperimentError as exc:
            return _bad(str(exc))
        return Response({"rollout": RolloutSerializer(rollout).data})

    @action(detail=True, methods=["post"])
    def collect(self, request, pk=None):
        """Read the sites' new access-log lines now (the hourly collection does the same)."""
        exp = self.get_object()
        if exp.status != Experiment.Status.RUNNING:
            return _bad("The experiment is not running")
        try:
            samples = remote.call(crawler_tasks.collect_now, exp.pk, queue="deploy", timeout=300)
        except remote.RemoteFailed as exc:
            return Response({"detail": f"Collection failed: {exc}"[:500]}, status=status.HTTP_502_BAD_GATEWAY)
        return Response({"samples": samples})

    @action(detail=True, methods=["get"])
    def results(self, request, pk=None):
        exp = self.get_object()
        rows = exp.assignments.select_related("site__domain", "variant").order_by("variant__key", "bucket")
        assignments = [{"site": a.site.domain.name, "variant": a.variant.key, "bucket": a.bucket,
                        "assigned_at": a.assigned_at} for a in rows]  # fmt: skip
        return Response({"variants": crawler_tasks.results(exp), "assignments": assignments,
                         "seed": exp.seed, "status": exp.status, "started_at": exp.started_at})  # fmt: skip


# --- change log -----------------------------------------------------------------------------------------
@api_view(["GET"])
@permission_classes(ADMIN)
def changes(request):
    rows = AuditLog.objects.filter(kind=AuditLog.Kind.CONFIG).filter(Q(details__action__startswith="crawler_"))[:200]
    return Response([{"id": r.pk, "at": r.created_at, "actor": r.actor_label, "action": r.details.get("action", ""),
                      "object": r.object_repr, "details": {k: v for k, v in r.details.items() if k != "action"}}
                     for r in rows])  # fmt: skip
