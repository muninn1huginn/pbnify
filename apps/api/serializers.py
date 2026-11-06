import re

from django.core.exceptions import ValidationError as DjangoValidationError
from django.db import transaction
from rest_framework import serializers

from apps.core.models import Job, JobStep
from apps.dns.models import DnsProvider
from apps.domains.models import DOMAIN_RE, Domain, Registrar, Tag
from apps.infra.models import SSH_USER_RE, Server, validate_ssh_host
from apps.projects.access import default_project, domains_for
from apps.projects.models import Project
from apps.sites.models import BrandProfile, Site, Template
from apps.wayback.ids import host_key
from apps.wayback.models import WaybackSnapshotPlan
from apps.wayback.scope import parse_patterns


class RegistrarSerializer(serializers.ModelSerializer):
    class Meta:
        model = Registrar
        fields = ["id", "name", "api_type", "balance", "is_active"]


def _visible_project(user, project):
    """Projects can be picked only among those the user sees (admins: any; operators: own and shared)."""
    from apps.projects.access import projects_for

    if project is not None and not projects_for(user).filter(pk=project.pk).exists():
        raise serializers.ValidationError("No such project")
    return project


def _may_move(user, domain, project):
    """Taking a domain out of its project is for that project's owner and admins, not for people it is shared with."""
    from apps.projects.access import can_manage

    if domain is not None and domain.project_id and project is not None and project.pk != domain.project_id:
        if not can_manage(user, domain.project):
            raise serializers.ValidationError("Only the owner of its project can move this domain")
    return project


def _allowed_source(user, source):
    """The "already owned" source skips the registrar's ownership check at launch: only admins vouch for that."""
    from apps.projects.access import is_admin

    if source == Domain.Source.OWNED and not is_admin(user):
        raise serializers.ValidationError("Only admins mark domains as already owned")
    return source


def has_content(site) -> bool:
    """Pages the Content editor can open: a restored archive, a migrated site's approved import, or the AI
    Generator's pages (apps.cms.sources)."""
    if site.kind == site.Kind.WAYBACK:
        plan = getattr(site, "wayback_plan", None)
        return bool(plan and plan.output_dir)
    if site.kind == site.Kind.MIGRATED:
        job = getattr(site, "migration", None)
        return bool(job and job.approved_hash)
    return getattr(site, "ai_spec", None) is not None


class TagSerializer(serializers.ModelSerializer):
    class Meta:
        model = Tag
        fields = ["id", "name", "color"]

    def validate_name(self, name):
        try:
            name = Tag.clean_name(name)
        except DjangoValidationError as exc:
            raise serializers.ValidationError(exc.messages) from exc
        if Tag.objects.filter(name__iexact=name).exclude(pk=getattr(self.instance, "pk", None)).exists():
            raise serializers.ValidationError("There is a tag with this name")
        return name


class DomainSerializer(serializers.ModelSerializer):
    registrar_name = serializers.CharField(source="registrar.name", read_only=True, default=None)
    project_name = serializers.CharField(source="project.name", read_only=True, default=None)
    site_id = serializers.IntegerField(source="site.id", read_only=True, default=None)
    site = serializers.SerializerMethodField()
    tags = serializers.SerializerMethodField()

    def get_tags(self, domain):
        return [{"id": t.id, "name": t.name, "color": t.color} for t in domain.tags.all()]  # prefetched

    def get_site(self, domain):
        """The site on the domain, if any: the Sites page lists domains and their sites in one table."""
        site = getattr(domain, "site", None)
        if site is None:
            return None
        row = {"id": site.id, "kind": site.kind, "status": site.status, "locale": site.locale,
               "server_name": site.server.name if site.server_id else None,
               "brand_name": site_name(site),
               "went_live_at": site.went_live_at, "has_content": has_content(site)}  # fmt: skip
        if "traffic" in self.context:  # the list's page: its last 7 days, read for the page at once
            row["traffic"] = self.context["traffic"].get(site.id)
        request = self.context.get("request")
        if request is not None and request.user.is_superuser:  # the file manager is for admins only
            row["server_id"] = site.server_id
            row["files_path"] = site.remote_path or None  # set once the site is deployed
        return row

    class Meta:
        model = Domain
        fields = [
            "id", "name", "source", "status", "registrar", "registrar_name", "expires_at", "auto_renew",
            "whois_privacy", "metric_dr", "metric_rd", "spam_score", "score", "purchase_price",
            "purchase_approved_at", "notes", "site_id", "site", "project", "project_name", "created_at", "tags",
        ]  # fmt: skip
        read_only_fields = ["status", "expires_at", "purchase_approved_at", "score", "created_at"]

    def validate_project(self, project):
        from apps.projects.access import is_admin

        user = self.context["request"].user
        if project is None and self.instance is not None and self.instance.project_id and not is_admin(user):
            # the project is who sees the domain: out of every project, only admins would
            raise serializers.ValidationError("A domain stays in a project")
        return _may_move(user, self.instance, _visible_project(user, project))

    def validate_source(self, source):
        return _allowed_source(self.context["request"].user, source)

    def validate_purchase_price(self, price):
        from apps.projects.access import is_admin

        if not is_admin(self.context["request"].user):
            raise serializers.ValidationError("Only admins set purchase prices")
        return price


class BulkDomainCreateSerializer(serializers.Serializer):
    names = serializers.ListField(child=serializers.CharField(max_length=253), min_length=1, max_length=5000)
    registrar = serializers.PrimaryKeyRelatedField(queryset=Registrar.objects.all(), required=False, allow_null=True)
    source = serializers.ChoiceField(choices=Domain.Source.choices, default=Domain.Source.MANUAL)

    def validate_source(self, source):
        return _allowed_source(self.context["request"].user, source)

    def validate_names(self, names):
        names = [n.strip().lower().rstrip(".") for n in names if n.strip()]
        bad = [n for n in names if not DOMAIN_RE.match(n)]
        if bad:
            raise serializers.ValidationError(f"Not valid domain names: {', '.join(bad[:20])}")
        return names


class BrandProfileSerializer(serializers.ModelSerializer):
    class Meta:
        model = BrandProfile
        exclude = ["site", "logo_asset", "approved_by"]
        read_only_fields = ["slug", "approval_status", "approved_at", "created_at", "updated_at"]


class WaybackPlanSerializer(serializers.ModelSerializer):
    quality_ok = serializers.BooleanField(read_only=True)
    files_summary = serializers.SerializerMethodField()

    class Meta:
        model = WaybackSnapshotPlan
        fields = [
            "id", "source_host", "target_timestamp", "cutoff_timestamp", "timestamp_set_manually",
            "from_timestamp", "include_patterns", "exclude_patterns", "include_documents", "outbound_links",
            "strip_scripts", "subdomains",
            "subdomain_prefixes",
            "discovered_subdomains",
            "selection_report", "cdx_stats", "url_count", "quality_report", "review_status", "quality_ok",
            "files_summary", "output_dir", "progress", "updated_at",
        ]  # fmt: skip
        read_only_fields = [
            "cutoff_timestamp", "subdomain_prefixes", "discovered_subdomains",
            "selection_report", "cdx_stats", "url_count", "quality_report", "review_status", "output_dir", "progress",
            "updated_at",
        ]  # fmt: skip

    def get_files_summary(self, plan):
        from django.db.models import Count

        return {row["status"]: row["n"] for row in plan.files.values("status").annotate(n=Count("id"))}

    def validate(self, data):
        ts = data.get("target_timestamp", getattr(self.instance, "target_timestamp", ""))
        if data.get("timestamp_set_manually") and (not ts.isdigit() or not 8 <= len(ts) <= 14):
            raise serializers.ValidationError({"target_timestamp": "Use YYYYMMDD[hhmmss]"})
        frm = data.get("from_timestamp", "")
        if frm and (not frm.isdigit() or not 4 <= len(frm) <= 14):
            raise serializers.ValidationError({"from_timestamp": "Use YYYY[MMDD[hhmmss]]"})
        for field in ("include_patterns", "exclude_patterns"):
            try:
                parse_patterns(data.get(field, ""))
            except (ValueError, re.error) as exc:
                raise serializers.ValidationError({field: f"Invalid pattern: {exc}"}) from exc
        if "source_host" in data:
            data["source_host"] = data["source_host"].strip().lower().rstrip(".")
            if not DOMAIN_RE.match(host_key(data["source_host"])):
                raise serializers.ValidationError({"source_host": "A host name, like example.com"})
        if "subdomains" in data:
            main = host_key(data.get("source_host") or self.instance.source_host)
            subs = data["subdomains"]
            if not isinstance(subs, list) or not all(isinstance(h, str) for h in subs):
                raise serializers.ValidationError({"subdomains": "List of host names"})
            bad = [h for h in subs if not DOMAIN_RE.match(host_key(h)) or not host_key(h).endswith("." + main)]
            if bad:
                raise serializers.ValidationError({"subdomains": f"Not subdomains of {main}: {', '.join(bad)}"})
            data["subdomains"] = sorted({host_key(h) for h in subs})
        return data


def site_name(site) -> str | None:
    """An AI site is named in its generator spec; a site from before the generator, in its brand profile."""
    spec = getattr(site, "ai_spec", None)
    if spec is not None and spec.brand_name:
        return spec.brand_name
    brand = getattr(site, "brand", None)
    return brand.brand_name if brand else None


class SiteListSerializer(serializers.ModelSerializer):
    domain_name = serializers.CharField(source="domain.name", read_only=True)
    server_name = serializers.CharField(source="server.name", read_only=True, default=None)
    brand_name = serializers.SerializerMethodField()
    project = serializers.IntegerField(source="domain.project_id", read_only=True, default=None)
    project_name = serializers.CharField(source="domain.project.name", read_only=True, default=None)

    class Meta:
        model = Site
        fields = ["id", "domain", "domain_name", "kind", "status", "locale", "server", "server_name", "brand_name",
                  "project", "project_name", "current_release", "went_live_at", "created_at"]  # fmt: skip
        read_only_fields = ["status", "server", "current_release", "went_live_at", "created_at"]

    def get_brand_name(self, site) -> str | None:
        return site_name(site)


class SiteCreateSerializer(SiteListSerializer):
    """A site on an existing free domain, or on a new one created in the same step."""

    domain = serializers.PrimaryKeyRelatedField(queryset=Domain.objects.all(), required=False, allow_null=True)
    new_domain = serializers.CharField(max_length=253, required=False, allow_blank=True, write_only=True)
    registrar = serializers.PrimaryKeyRelatedField(queryset=Registrar.objects.all(), required=False, allow_null=True,
                                                   write_only=True)  # fmt: skip
    dns_provider = serializers.PrimaryKeyRelatedField(queryset=DnsProvider.objects.filter(is_active=True),
                                                      required=False, allow_null=True, write_only=True)  # fmt: skip
    server = serializers.PrimaryKeyRelatedField(
        queryset=Server.objects.exclude(status=Server.Status.DELETED), required=False, allow_null=True
    )  # chosen by hand; empty = automatic placement at launch
    project = serializers.PrimaryKeyRelatedField(queryset=Project.objects.all(), required=False, allow_null=True,
                                                 write_only=True)  # fmt: skip

    class Meta(SiteListSerializer.Meta):
        fields = SiteListSerializer.Meta.fields + [
            "template", "new_domain", "registrar", "dns_provider",
        ]  # fmt: skip

    def validate_project(self, project):
        return _visible_project(self.context["request"].user, project)

    def validate_kind(self, kind):
        if kind == Site.Kind.HREFLANG and self.context.get("hreflang_of") is None:
            raise serializers.ValidationError("An hreflang copy is made from its main site's page")
        return kind

    def validate(self, data):
        name = data.get("new_domain", "").strip().lower().rstrip(".")
        if name.startswith(("http://", "https://")) or "/" in name:
            name = name.split("://")[-1].split("/")[0]
        domain = data.get("domain")
        mine = domains_for(self.context["request"].user)
        if domain and not mine.filter(pk=domain.pk).exists():
            raise serializers.ValidationError({"domain": "No such domain"})
        if name and Domain.objects.filter(name=name).exists() and not mine.filter(name=name).exists():
            raise serializers.ValidationError({"new_domain": f"{name} is in a project you have no access to"})
        if bool(domain) == bool(name):
            raise serializers.ValidationError({"domain": "Choose an existing domain or enter a new one"})
        if name:
            if not DOMAIN_RE.match(name):
                raise serializers.ValidationError({"new_domain": f"{name!r} is not a valid domain name"})
            existing = Domain.objects.filter(name=name).first()
            if existing and hasattr(existing, "site"):
                raise serializers.ValidationError({"new_domain": f"{name} already has a site"})
            if not existing and not data.get("registrar"):
                raise serializers.ValidationError({"registrar": "Choose the registrar the domain is at"})
            data["new_domain"] = name
        elif hasattr(domain, "site"):
            raise serializers.ValidationError({"domain": f"{domain.name} already has a site"})
        dns = data.get("dns_provider")
        server = data.get("server")
        if server is not None and server.uses_tunnel and dns is not None and dns.pk != server.tunnel_provider_id:
            raise serializers.ValidationError({
                "dns_provider": f"{server.name} serves through a Cloudflare Tunnel of '{server.tunnel_provider}': "
                "the domain's DNS must be there too"
            })  # fmt: skip
        target = domain or Domain.objects.filter(name=name).first()
        try:
            _may_move(self.context["request"].user, target, data.get("project"))
        except serializers.ValidationError as exc:
            raise serializers.ValidationError({"project": exc.detail}) from exc
        if dns and target and target.dns_zone_id and target.dns_provider_id != dns.pk:
            raise serializers.ValidationError({
                "dns_provider": f"{target.name} already has a zone at {target.dns_provider}; change it on the site page"
            })  # fmt: skip
        return data

    @transaction.atomic
    def create(self, data):
        name = data.pop("new_domain", "")
        registrar = data.pop("registrar", None)
        dns = data.pop("dns_provider", None)
        user = self.context["request"].user
        project = data.pop("project", None)
        if name:
            # An existing free domain with this name (e.g. a candidate already in the pool) is reused.
            domain, _ = Domain.objects.get_or_create(name=name, defaults={"registrar": registrar, "created_by": user})
            data["domain"] = domain
        domain = data["domain"]
        if project is not None or domain.project_id is None:
            domain.project = project or domain.project or default_project(user)
            domain.save(update_fields=["project", "updated_at"])
        if dns and not domain.dns_zone_id:
            domain.dns_provider = dns
            domain.save(update_fields=["dns_provider", "updated_at"])
        return super().create(data)


class SiteDetailSerializer(SiteListSerializer):
    brand = BrandProfileSerializer(read_only=True, default=None)
    wayback_plan = WaybackPlanSerializer(read_only=True, default=None)
    template_name = serializers.CharField(source="template.name", read_only=True, default=None)
    preview_urls = serializers.SerializerMethodField()
    overview = serializers.SerializerMethodField()
    has_ai = serializers.SerializerMethodField()
    has_content = serializers.SerializerMethodField()
    launch_blocker = serializers.SerializerMethodField()
    build_blocker = serializers.SerializerMethodField()
    hreflang = serializers.SerializerMethodField()
    tags = TagSerializer(source="domain.tags", many=True, read_only=True)

    class Meta(SiteListSerializer.Meta):
        fields = SiteListSerializer.Meta.fields + [
            "template", "template_name", "previous_release", "remote_path", "last_health", "brand", "wayback_plan",
            "preview_urls", "overview", "has_ai", "has_content", "launch_blocker", "build_blocker",
            "hreflang", "tags",
        ]  # fmt: skip
        # The domain is fixed once the site exists: a PATCH must not re-point it at another domain.
        # So are the platform's own records of what is deployed and how it answered.
        read_only_fields = [*SiteListSerializer.Meta.read_only_fields, "domain", "previous_release", "remote_path",
                            "last_health"]  # fmt: skip

    def get_overview(self, site):
        from apps.projects.access import is_admin

        from .site_overview import site_overview

        request = self.context.get("request")
        return site_overview(site, admin=bool(request and is_admin(request.user)))

    def get_launch_blocker(self, site) -> str | None:
        """Why Launch would be refused now (the content's approval), or None."""
        from apps.pipeline.launch import launch_blocker

        return launch_blocker(site)

    def get_build_blocker(self, site) -> str | None:
        """Why Rebuild & redeploy would be refused now (a build or release not approved), or None."""
        from apps.pipeline.launch import build_blocker

        return build_blocker(site)

    def get_hreflang(self, site) -> dict:
        """The site's hreflang pair (apps.api.hreflang.state)."""
        from .hreflang import state

        return state(site)

    def get_has_content(self, site) -> bool:
        return has_content(site)

    def get_has_ai(self, site) -> bool:
        from apps.aigen.services import has_generator

        return has_generator(site)

    def get_preview_urls(self, site):
        from .preview import preview_url

        return {"wayback": preview_url(site.pk, "wayback"), "build": preview_url(site.pk, "build")}


class JobStepSerializer(serializers.ModelSerializer):
    class Meta:
        model = JobStep
        fields = ["order", "name", "status", "attempts", "output", "error", "started_at", "finished_at"]


class JobListSerializer(serializers.ModelSerializer):
    target_model = serializers.CharField(source="content_type.model", read_only=True)

    class Meta:
        model = Job
        fields = ["id", "job_type", "status", "object_repr", "object_id", "target_model", "error", "created_at",
                  "finished_at", "dismissed_at"]  # fmt: skip


class JobDetailSerializer(JobListSerializer):
    steps = JobStepSerializer(many=True, read_only=True)

    class Meta(JobListSerializer.Meta):
        fields = JobListSerializer.Meta.fields + ["params", "log", "steps"]


class ServerBriefSerializer(serializers.ModelSerializer):
    """A server as an operator sees it: enough to choose one for a site, no addresses, SSH, audit or money."""

    provider_name = serializers.CharField(source="provider.name", read_only=True)
    site_count = serializers.IntegerField(read_only=True, default=0)

    class Meta:
        model = Server
        fields = ["id", "name", "provider_name", "ingress", "tunnel_provider", "region", "status", "capacity",
                  "site_count"]  # fmt: skip
        read_only_fields = fields


class ServerSerializer(serializers.ModelSerializer):
    provider_name = serializers.CharField(source="provider.name", read_only=True)
    provider_type = serializers.CharField(source="provider.api_type", read_only=True)
    site_count = serializers.IntegerField(read_only=True, default=0)

    class Meta:
        model = Server
        fields = ["id", "name", "provider", "provider_name", "provider_type", "ingress", "tunnel_provider", "tunnel_id",
                  "ipv4", "ipv6", "ssh_host", "ssh_user", "ssh_port", "region",
                  "asn", "subnet24", "status", "capacity", "site_count", "monthly_cost", "paid_until",
                  "provisioned_at", "security", "resources", "created_at"]  # fmt: skip
        read_only_fields = ["asn", "subnet24", "status", "provisioned_at", "security", "resources", "tunnel_id",
                            "created_at"]  # fmt: skip

    def validate(self, data):
        provider = data.get("provider") or getattr(self.instance, "provider", None)
        if provider is not None and provider.api_type != "manual":
            raise serializers.ValidationError({"provider": "Only 'Own server' providers take servers added by hand"})
        ingress = data.get("ingress", getattr(self.instance, "ingress", Server.Ingress.DIRECT))
        ipv4 = data.get("ipv4", getattr(self.instance, "ipv4", None))
        if ingress == Server.Ingress.TUNNEL:
            tunnel = data.get("tunnel_provider", getattr(self.instance, "tunnel_provider", None))
            if tunnel is None or tunnel.api_type not in ("cloudflare", "fake"):
                raise serializers.ValidationError({"tunnel_provider": "Choose the Cloudflare account for the tunnel"})
            if not ipv4 and not data.get("ssh_host", getattr(self.instance, "ssh_host", "")):
                raise serializers.ValidationError({"ssh_host": "Give the address the platform reaches it on by SSH"})
        elif not ipv4:
            raise serializers.ValidationError({"ipv4": "The public IPv4 is required: DNS points the sites at it"})
        return data


class PlacementPolicySerializer(serializers.ModelSerializer):
    class Meta:
        from apps.infra.models import PlacementPolicy

        model = PlacementPolicy
        fields = ["max_sites_per_subnet24", "max_sites_per_asn", "max_sites_per_provider",
                  "max_sites_per_dns_account", "failover_after_hours", "updated_at"]  # fmt: skip
        read_only_fields = ["updated_at"]


class ConnectionCheckSerializer(serializers.Serializer):
    host = serializers.CharField(max_length=253, validators=[validate_ssh_host])
    port = serializers.IntegerField(min_value=1, max_value=65535, default=22)
    user = serializers.RegexField(SSH_USER_RE, default="root")
    password = serializers.CharField(required=False, allow_blank=True, trim_whitespace=False, write_only=True)


class TemplateSerializer(serializers.ModelSerializer):
    class Meta:
        model = Template
        fields = ["id", "name", "engine", "layout", "is_active"]
