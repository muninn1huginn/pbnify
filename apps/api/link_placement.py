"""Link Placement API: acceptors, anchor plans, placements and their workflow, donors, jobs, settings.

Reads go through apps.linkplacement.services' querysets (an operator sees the acceptors open to them and their
own plans on their own sites); the workflow goes through its functions, which check who may do what and record
it in the audit log. Service errors come back as 400/403 with the reason.
"""

from django.core.exceptions import PermissionDenied, ValidationError
from django.db.models import Count, Q
from rest_framework import serializers, status, viewsets
from rest_framework.decorators import action, api_view, permission_classes
from rest_framework.pagination import PageNumberPagination
from rest_framework.permissions import IsAuthenticated
from rest_framework.response import Response

from apps.aigen.providers import ProviderError
from apps.core.models import Job
from apps.core.ratelimit import RateLimited
from apps.core.remote import RemoteFailed
from apps.linkplacement import donors, services
from apps.linkplacement.bulk import import_csv
from apps.linkplacement.models import (
    Acceptor,
    AnchorPlan,
    LinkPlacementSettings,
    Placement,
    PlacementRevision,
)
from apps.linkplacement.pages import page_check, target_path
from apps.linkplacement.safety import UnsafeUrl, check_acceptor_url, reachable
from apps.projects.access import is_admin, sites_for
from apps.sites.models import Site

from .common import bad, guarded, request_ids
from .permissions import AdminWrites, IsAdmin, SecondFactorDone
from .preview import link_preview_url


def _guarded(fn):
    return guarded(fn, unavailable=(ProviderError, RateLimited, RemoteFailed))


def _choices(choices):
    return [{"value": v, "label": label} for v, label in choices]


def _job(job: Job | None) -> dict | None:
    if job is None:
        return None
    return {"id": job.pk, "job_type": job.job_type, "status": job.status, "error": job.error,
            "created_at": job.created_at, "finished_at": job.finished_at}  # fmt: skip


# --- acceptors ------------------------------------------------------------------------------------------


class AcceptorSerializer(serializers.ModelSerializer):
    placement_count = serializers.IntegerField(read_only=True, default=0)
    live_count = serializers.IntegerField(read_only=True, default=0)

    class Meta:
        model = Acceptor
        fields = ["id", "name", "target_url", "domain", "topic", "description", "status", "allowed_users",
                  "placement_count", "live_count", "created_at", "updated_at"]  # fmt: skip
        read_only_fields = ["domain"]

    def validate_target_url(self, value):
        try:
            return check_acceptor_url(value)
        except UnsafeUrl as exc:
            raise serializers.ValidationError(str(exc)) from exc

    def to_representation(self, instance):
        out = super().to_representation(instance)
        if not is_admin(self.context["request"].user):
            out.pop("allowed_users", None)
        return out


class AcceptorViewSet(viewsets.ModelViewSet):
    """Admins keep the catalogue; operators read the active acceptors open to them."""

    permission_classes = [IsAuthenticated, SecondFactorDone, AdminWrites]
    serializer_class = AcceptorSerializer
    pagination_class = None

    def get_queryset(self):
        qs = (
            services.acceptors_for(self.request.user)
            .prefetch_related("allowed_users")
            .annotate(
                placement_count=Count("placements", distinct=True),
                live_count=Count("placements", filter=Q(placements__in_site=True), distinct=True),
            )
        )
        p = self.request.query_params
        if p.get("status"):
            qs = qs.filter(status=p["status"])
        if p.get("topic"):
            qs = qs.filter(topic__icontains=p["topic"])
        if p.get("q"):
            qs = qs.filter(Q(name__icontains=p["q"]) | Q(target_url__icontains=p["q"]) | Q(topic__icontains=p["q"]))
        return qs.order_by("name")

    def perform_create(self, serializer):
        acceptor = serializer.save(created_by=self.request.user)
        services.audit("acceptor_created", acceptor, actor=self.request.user, url=acceptor.target_url)

    def perform_update(self, serializer):
        before = {f: getattr(serializer.instance, f) for f in ("name", "target_url", "topic", "status")}
        acceptor = serializer.save()
        changes = {f: [v, getattr(acceptor, f)] for f, v in before.items() if getattr(acceptor, f) != v}
        services.audit("acceptor_updated", acceptor, actor=self.request.user, changes=changes)

    def destroy(self, request, *args, **kwargs):
        acceptor = self.get_object()
        if acceptor.placements.exists():
            return bad("It has placements: deactivate it instead (they keep their history)")
        services.audit("acceptor_deleted", None, actor=request.user, name=acceptor.name, url=acceptor.target_url)
        acceptor.delete()
        return Response(status=status.HTTP_204_NO_CONTENT)

    @action(detail=True, methods=["post"], permission_classes=[IsAuthenticated, SecondFactorDone, IsAdmin])
    def check(self, request, pk=None):
        """Does the target URL answer? Public hosts only, every redirect checked."""
        try:
            return Response(reachable(self.get_object().target_url))
        except UnsafeUrl as exc:
            return bad(str(exc))


# --- placements -----------------------------------------------------------------------------------------


class PlacementSerializer(serializers.ModelSerializer):
    plan_name = serializers.CharField(source="plan.name", read_only=True)
    acceptor_name = serializers.CharField(source="acceptor.name", read_only=True)
    target_url = serializers.CharField(source="acceptor.target_url", read_only=True)
    donor_domain = serializers.CharField(source="donor_site.domain.name", read_only=True)
    revision = serializers.IntegerField(source="current_revision.number", read_only=True, default=None)
    approved_revision_number = serializers.IntegerField(source="approved_revision.number", read_only=True,
                                                        default=None)  # fmt: skip
    published_revision_number = serializers.IntegerField(source="published_revision.number", read_only=True,
                                                         default=None)  # fmt: skip
    approved_by_name = serializers.CharField(source="approved_by.username", read_only=True, default=None)
    job_info = serializers.SerializerMethodField()
    link = serializers.SerializerMethodField()
    page_url = serializers.SerializerMethodField()
    preview_url = serializers.SerializerMethodField()
    confirm_duplicate = serializers.BooleanField(write_only=True, required=False, default=False)

    class Meta:
        model = Placement
        fields = ["id", "plan", "plan_name", "acceptor", "acceptor_name", "target_url", "donor_site", "donor_domain",
                  "anchor_text", "placement_type", "source_page_url", "new_page_topic", "new_page_path",
                  "nav_placement", "link_kind", "disclosure_type", "page_path", "link", "page_url", "preview_url",
                  "duplicate_confirmed_at",
                  "confirm_duplicate", "status", "error", "suggestion", "in_site", "revision",
                  "approved_revision_number", "published_revision_number", "submitted_at", "approved_by_name",
                  "approved_at", "deployed_release", "published_at", "last_verified_at", "cost_usd", "job_info",
                  "created_at", "updated_at"]  # fmt: skip
        read_only_fields = ["status", "error", "suggestion", "in_site", "submitted_at", "approved_at", "page_path",
                            "deployed_release", "published_at", "last_verified_at", "cost_usd",
                            "duplicate_confirmed_at"]  # fmt: skip
        extra_kwargs = {"nav_placement": {"required": False}}

    def get_job_info(self, obj):
        return _job(obj.job)

    def get_link(self, obj):
        """The link as it is (published revision) or will be (current), else as it would be made."""
        revision = obj.published_revision or obj.current_revision
        if revision is not None:
            change = revision.change
            rel, label, page = change["rel"], change["label"], revision.page
        else:
            cfg = self.context.setdefault("lp_settings", LinkPlacementSettings.current())
            rel, label, page = (cfg.link_rel if obj.paid else ""), "", target_path(obj) or ""
        return {"kind": obj.link_kind, "type": obj.placement_type, "target_url": obj.acceptor.target_url,
                "anchor": obj.anchor_text, "page": page, "rel": rel, "label": label, "paid": obj.paid}  # fmt: skip

    def _page(self, obj) -> str:
        revision = obj.published_revision or obj.current_revision
        return (revision.page if revision is not None else target_path(obj)) or ""

    def get_page_url(self, obj):
        """The page of the donor the link is on (live) or goes on; "" while a new page has no address yet."""
        page = self._page(obj)
        return obj.donor_site.base_url.rstrip("/") + page if page.startswith("/") else ""

    def get_preview_url(self, obj):
        """That page in the preview of the current revision, while there is one built for it."""
        page = self._page(obj)
        if not obj.current_revision_id or (obj.preview or {}).get("revision") != obj.current_revision_id:
            return ""
        return link_preview_url(obj.pk) + page.lstrip("/")

    def validate(self, attrs):
        user = self.context["request"].user
        instance = self.instance
        if instance is not None:
            if instance.status not in Placement.EDITABLE or instance.in_site:
                raise serializers.ValidationError({"detail": "Only a draft, a failed or a removed placement changes"})
            if "plan" in attrs and attrs["plan"] != instance.plan:
                raise serializers.ValidationError({"plan": "A placement stays in its plan"})
        plan = attrs.get("plan") or (instance.plan if instance else None)
        if plan is None or not services.plans_for(user).filter(pk=plan.pk).exists():
            raise serializers.ValidationError({"plan": "Not a plan of yours"})
        acceptor = attrs.get("acceptor") or (instance.acceptor if instance else None)
        if acceptor is None or not services.acceptors_for(user).filter(pk=acceptor.pk, status="active").exists():
            raise serializers.ValidationError({"acceptor": "Pick an active acceptor you may use"})
        site = attrs.get("donor_site") or (instance.donor_site if instance else None)
        if site is None or not sites_for(user).filter(pk=site.pk).exists():
            raise serializers.ValidationError({"donor_site": "Not a site of yours"})
        if instance is None and "nav_placement" not in attrs:
            attrs["nav_placement"] = LinkPlacementSettings.current().default_nav
        confirmed = attrs.pop("confirm_duplicate", False)
        draft = Placement(**{**({f.name: getattr(instance, f.name) for f in Placement._meta.concrete_fields}
                                if instance else {}), **attrs})  # fmt: skip
        errors, found = services.check_new(draft, user)
        if errors:
            raise serializers.ValidationError(errors)
        blocking = [d for d in found if d["blocking"]]
        if blocking and not confirmed:
            raise serializers.ValidationError({"duplicate": [d["reason"] for d in blocking]})
        if draft.new_page_path:
            attrs["new_page_path"] = draft.new_page_path  # as normalised by the checks
        self.context["duplicates"] = blocking
        return attrs

    def save(self, **kwargs):
        placement = super().save(**kwargs)
        if self.context.get("duplicates"):
            services.confirm_duplicate(placement, self.context["request"].user, self.context["duplicates"])
        return placement


class Pages(PageNumberPagination):
    page_size = 100
    page_size_query_param = "page_size"
    max_page_size = 1000


class PlacementViewSet(viewsets.ModelViewSet):
    serializer_class = PlacementSerializer
    pagination_class = Pages

    def get_queryset(self):
        qs = services.placements_for(self.request.user).select_related(
            "plan", "acceptor", "donor_site__domain", "job", "current_revision", "approved_revision",
            "published_revision", "approved_by",
        )  # fmt: skip
        p = self.request.query_params
        for name in ("plan", "acceptor", "donor_site", "placement_type"):
            if p.get(name):
                qs = qs.filter(**{name: p[name]})
        if p.get("status"):
            qs = qs.filter(status__in=p["status"].split(","))
        if p.get("in_site") in ("true", "false"):
            qs = qs.filter(in_site=p["in_site"] == "true")
        if p.get("q"):
            qs = qs.filter(Q(anchor_text__icontains=p["q"]) | Q(donor_site__domain__name__icontains=p["q"])
                           | Q(acceptor__name__icontains=p["q"]))  # fmt: skip
        return qs.order_by("-created_at")

    def perform_create(self, serializer):
        placement = serializer.save(created_by=self.request.user)
        services.audit("created", placement, actor=self.request.user)
        services.refresh_plan(placement.plan)

    def destroy(self, request, *args, **kwargs):
        """Deleted; one in its site is taken out of it first (the site is redeployed without it)."""
        done = services.delete([self.get_object()], request.user)
        if done["skipped"]:
            reason = done["skipped"][0]["reason"]
            return bad(reason, status.HTTP_403_FORBIDDEN if reason == services.ADMINS_TAKE_OUT else 400)
        return Response(status=status.HTTP_204_NO_CONTENT)

    BULK = {"prepare": services.prepare, "submit": services.submit, "deploy": services.deploy,
            "verify": services.verify_now}  # fmt: skip

    @action(detail=False, methods=["post"])
    def bulk(self, request):
        """{"ids": [...], "action": delete | unpublish | prepare | submit | deploy | verify}: each placement the
        user may see, one by one; those that cannot are skipped with the reason.
        {"done": [ids], "skipped": [{"id", "reason"}], "redeploys": [job ids]}"""
        name = str(request.data.get("action", ""))
        if name not in (*self.BULK, "delete", "unpublish"):
            return bad(f"action: delete, unpublish or {', '.join(self.BULK)}")
        chosen = list(self.get_queryset().filter(pk__in=request_ids(request)))
        if name in ("delete", "unpublish"):
            return Response(services.take_out(chosen, request.user, delete=name == "delete"))
        out = {"done": [], "skipped": [], "redeploys": []}
        for placement in chosen:
            try:
                self.BULK[name](placement, request.user)
                out["done"].append(placement.pk)
            except (ValidationError, PermissionDenied, ProviderError, RateLimited, RemoteFailed) as exc:
                reason = "; ".join(getattr(exc, "messages", None) or [str(exc) or "Not allowed"])
                out["skipped"].append({"id": placement.pk, "reason": reason})
        return Response(out)

    def retrieve(self, request, *args, **kwargs):
        placement = self.get_object()
        return Response(self._detail(placement))

    def _detail(self, placement: Placement) -> dict:
        user = self.request.user
        placement.refresh_from_db()
        out = PlacementSerializer(placement, context={"request": self.request}).data
        files = services.preview_files(placement)
        out["current"] = services.revision_json(placement.current_revision)
        out["approved"] = services.revision_json(placement.approved_revision)
        out["published"] = services.revision_json(placement.published_revision)
        out["preview"] = {
            "available": files is not None and placement.preview.get("revision") == placement.current_revision_id,
            "url": link_preview_url(placement.pk) if files is not None else None,
            "before_url": link_preview_url(placement.pk, before=True) if files is not None else None,
            "path": placement.current_revision.page if placement.current_revision else "/",
            "revision": placement.preview.get("revision"),
            "notes": placement.preview.get("notes") or [],
            "changed": len(set(placement.preview.get("changed") or [])),
        }
        live = placement.published_revision if placement.in_site else None
        # The page itself on the donor's site, as it is published (a new page: the new page), for "Open".
        out["live_url"] = placement.donor_site.base_url.rstrip("/") + live.page if live is not None else None
        out["revisions"] = [{"id": r.pk, "number": r.number, "author_kind": r.author_kind,
                             "author": getattr(r.author, "username", None), "note": r.note, "created_at": r.created_at,
                             "content_hash": r.content_hash}
                            for r in placement.revisions.select_related("author")]  # fmt: skip
        out["verifications"] = [{"id": v.pk, "ok": v.ok, "http_status": v.http_status, "release": v.release,
                                 "url": v.url, "checks": v.checks, "checked_at": v.checked_at}
                                for v in placement.verifications.all()[:10]]  # fmt: skip
        out["job"] = _job(placement.job)
        if placement.job is not None:
            out["job"]["steps"] = [{"name": s.name, "status": s.status, "error": s.error.split("\n\n")[0][:500]}
                                   for s in placement.job.steps.all()]  # fmt: skip
        out["can"] = {
            "edit": placement.status in Placement.EDITABLE and not placement.in_site,
            "prepare": placement.status not in Placement.WORKING,
            "submit": placement.status == "ready_for_review" and not placement.submitted_at,
            "approve": services.can_approve(user) and placement.status == "ready_for_review",
            "deploy": is_admin(user) and placement.status == "approved",
            "rollback": is_admin(user) and placement.in_site and bool(placement.deployed_release),
            "unpublish": is_admin(user) and placement.in_site,
            "verify": placement.in_site,
            "delete": placement.status not in Placement.WORKING and (not placement.in_site or is_admin(user)),
        }
        return out

    def _act(self, fn):
        placement = self.get_object()

        def run():
            fn(placement)
            return Response(self._detail(placement))

        return _guarded(run)

    @action(detail=True, methods=["post"])
    def prepare(self, request, pk=None):
        return self._act(lambda p: services.prepare(p, request.user, notes=str(request.data.get("notes", ""))))

    @action(detail=True, methods=["post"])
    def edit(self, request, pk=None):
        fields = {k: request.data[k] for k in ("text", "section", "title", "meta_description", "nav_label", "blocks",
                                                "nav") if k in request.data}  # fmt: skip
        return self._act(lambda p: services.edit(p, request.user, fields, str(request.data.get("note", ""))))

    @action(detail=True, methods=["post"], url_path="rebuild-preview")
    def rebuild_preview(self, request, pk=None):
        return self._act(lambda p: services.rebuild_preview(p, request.user))

    @action(detail=True, methods=["post"])
    def submit(self, request, pk=None):
        return self._act(lambda p: services.submit(p, request.user))

    @action(detail=True, methods=["post"], url_path="send-back")
    def send_back(self, request, pk=None):
        return self._act(lambda p: services.send_back(p, request.user, str(request.data.get("notes", "")).strip()))

    @action(detail=True, methods=["post"])
    def approve(self, request, pk=None):
        return self._act(lambda p: services.approve(p, request.user, str(request.data.get("content_hash", ""))))

    @action(detail=True, methods=["post"])
    def deploy(self, request, pk=None):
        return self._act(lambda p: services.deploy(p, request.user))

    @action(detail=True, methods=["post"])
    def rollback(self, request, pk=None):
        return self._act(lambda p: services.rollback(p, request.user))

    @action(detail=True, methods=["post"])
    def unpublish(self, request, pk=None):
        return self._act(lambda p: services.unpublish(p, request.user))

    @action(detail=True, methods=["post"])
    def verify(self, request, pk=None):
        return self._act(lambda p: services.verify_now(p, request.user))

    @action(detail=True, methods=["post"])
    def restore(self, request, pk=None):
        """Bring back an earlier revision as the next one (to review, approve and deploy like any other)."""
        return self._act(lambda p: services.restore(p, request.user, request.data.get("revision")))

    @action(detail=True, methods=["post"], url_path="use-suggestion")
    def use_suggestion(self, request, pk=None):
        """Follow Claude's advice for a page that did not fit: another page, or a new page on its topic."""
        return self._act(lambda p: services.use_suggestion(p, request.user, str(request.data.get("use", ""))))

    @action(detail=True, methods=["get"])
    def diff(self, request, pk=None):
        return Response(services.diff(self.get_object()))

    @action(detail=True, methods=["get"])
    def revisions(self, request, pk=None):
        revisions = PlacementRevision.objects.filter(placement=self.get_object()).select_related("author")
        return Response([services.revision_json(r) for r in revisions])


# --- plans ----------------------------------------------------------------------------------------------


class PlanSerializer(serializers.ModelSerializer):
    created_by_name = serializers.CharField(source="created_by.username", read_only=True, default=None)
    counts = serializers.SerializerMethodField()

    class Meta:
        model = AnchorPlan
        fields = ["id", "name", "notes", "status", "created_by_name", "counts", "created_at", "updated_at"]
        read_only_fields = ["status"]

    def get_counts(self, obj):
        if (counts := self.context.get("counts")) is not None:  # the list's, in one query
            return counts.get(obj.pk, {})
        rows = obj.placements.values("status").annotate(n=Count("pk"))
        return {r["status"]: r["n"] for r in rows}


class PlanViewSet(viewsets.ModelViewSet):
    serializer_class = PlanSerializer
    pagination_class = None

    def get_queryset(self):
        qs = services.plans_for(self.request.user).select_related("created_by")
        if q := self.request.query_params.get("q"):
            qs = qs.filter(name__icontains=q)
        return qs.order_by("-created_at")

    def list(self, request, *args, **kwargs):
        plans = list(self.filter_queryset(self.get_queryset()))
        counts = {}
        rows = (Placement.objects.filter(plan__in=[p.pk for p in plans]).values("plan_id", "status")
                .annotate(n=Count("pk")).order_by())  # fmt: skip
        for r in rows:
            counts.setdefault(r["plan_id"], {})[r["status"]] = r["n"]
        context = {**self.get_serializer_context(), "counts": counts}
        return Response(self.get_serializer_class()(plans, many=True, context=context).data)

    def perform_create(self, serializer):
        plan = serializer.save(created_by=self.request.user)
        services.audit("plan_created", plan, actor=self.request.user)

    def destroy(self, request, *args, **kwargs):
        """Deleted with its placements; those in sites are taken out of them first (services.delete). Refused
        whole, before anything changes, if one of them cannot be."""
        plan = self.get_object()
        placements = list(plan.placements.select_related("donor_site__domain"))
        if blocked := [f"#{p.pk}: {why}" for p in placements if (why := services.why_not_removed(p, request.user))]:
            return bad("Some of its placements cannot be deleted now: " + "; ".join(blocked))
        done = services.delete(placements, request.user)
        if done["skipped"]:
            return bad("; ".join(f"#{s['id']}: {s['reason']}" for s in done["skipped"]))
        services.audit("plan_deleted", None, actor=request.user, name=plan.name)
        plan.delete()
        return Response(status=status.HTTP_204_NO_CONTENT)

    @action(detail=True, methods=["post"], url_path="import")
    def import_csv(self, request, pk=None):
        """{csv, dry_run, confirm_duplicates, run}: every row checked; made only when all are fine."""
        plan = self.get_object()
        flags = {k: bool(request.data.get(k, k == "dry_run")) for k in ("dry_run", "confirm_duplicates", "run")}
        return _guarded(lambda: Response(import_csv(plan, request.user, str(request.data.get("csv", "")), **flags)))

    @action(detail=True, methods=["post"])
    def run(self, request, pk=None):
        """Prepare every placement of the plan that has not been (or failed)."""
        plan = self.get_object()
        return _guarded(lambda: Response({"started": len(services.run_plan(plan, request.user))}))


# --- donors, jobs, settings, meta ------------------------------------------------------------------------


@api_view(["GET"])
def donor_sites(request):
    """The user's sites that can carry a placement now (?all=1: every site, with why the others cannot).
    A picker asks for a few: ?q=<part of the domain>&limit=50 (at most 100), and ?id= keeps its chosen site in."""
    p = request.query_params
    sites = sites_for(request.user).exclude(status=Site.Status.ARCHIVED)
    if p.get("limit", "").isdigit():
        found = sites.filter(domain__name__icontains=p.get("q", "").strip()).order_by("domain__name")
        ids = list(found.values_list("pk", flat=True)[: min(int(p["limit"]) or 1, 100)])
        if p.get("id", "").isdigit():
            ids.append(int(p["id"]))
        sites = sites.filter(pk__in=ids)
    rows = donors.rows(sites)
    if request.query_params.get("all") != "1":
        rows = [r for r in rows if r["available"]]
    return Response(rows)


@api_view(["POST"])
def check_page(request):
    """{donor_site, url}: is there a page at this address of the donor, and what to do (edit it or make it)."""
    site = sites_for(request.user).filter(pk=request.data.get("donor_site") or 0).select_related("domain").first()
    if site is None:
        return bad("donor_site: not a site of yours", status.HTTP_404_NOT_FOUND)
    try:
        return Response(page_check(site, str(request.data.get("url", ""))))
    except UnsafeUrl as exc:
        return bad(str(exc))


@api_view(["GET"])
def jobs(request):
    placements = services.placements_for(request.user)
    qs = services.jobs_for_placements(placements).order_by("-created_at")
    if request.query_params.get("status"):
        qs = qs.filter(status__in=request.query_params["status"].split(","))
    shown = list(qs.prefetch_related("steps")[:200])
    # the names of the shown jobs' placements only (all of them: 1.7 s at 20 000 placements)
    names = {str(p.pk): str(p) for p in placements.filter(pk__in={int(j.object_id) for j in shown})
             .select_related("donor_site__domain", "acceptor")}  # fmt: skip
    rows = []
    for job in shown:
        steps = list(job.steps.all())
        done = sum(1 for s in steps if s.status in ("done", "skipped"))
        current = next((s.name for s in steps if s.status in ("running", "pending", "failed")), "")
        rows.append({**_job(job), "placement": int(job.object_id), "placement_name": names.get(job.object_id, ""),
                     "progress": [done, len(steps)], "step": current})  # fmt: skip
    return Response(rows)


SETTINGS_FIELDS = ("link_rel", "disclosure_labels", "max_parallel", "max_per_site", "default_nav",
                   "model", "new_page_words", "daily_verify")  # fmt: skip


@api_view(["GET", "PUT"])
@permission_classes([IsAuthenticated, SecondFactorDone, IsAdmin])
def module_settings(request):
    cfg = LinkPlacementSettings.current()
    if request.method == "PUT":
        for name in SETTINGS_FIELDS:
            if name in request.data:
                setattr(cfg, name, request.data[name])
        try:
            cfg.full_clean()
        except ValidationError as exc:
            return bad(exc)
        if not 0 < cfg.max_parallel <= 20 or not 0 < cfg.max_per_site <= cfg.max_parallel:
            return bad("max_parallel: 1–20; max_per_site: 1 to max_parallel")
        cfg.save()
        services.audit("settings", cfg, actor=request.user, **{f: getattr(cfg, f) for f in SETTINGS_FIELDS})
    return Response({f: getattr(cfg, f) for f in SETTINGS_FIELDS})


@api_view(["GET"])
def meta(request):
    from apps.ai.models import MODELS

    return Response({
        "types": _choices(Placement.Type.choices),
        "statuses": _choices(Placement.Status.choices),
        "disclosures": _choices(Placement.Disclosure.choices),
        "navs": _choices(Placement.Nav.choices),
        "link_kinds": _choices(Placement.LinkKind.choices),
        "acceptor_statuses": _choices(Acceptor.Status.choices),
        "models": _choices(MODELS),
        "can_approve": services.can_approve(request.user),
        "is_admin": is_admin(request.user),
    })  # fmt: skip
