"""Which sites may carry a placement: live and healthy, deployed by a deploy that succeeded, buildable again
(the placement is published by a fresh build), and not in the middle of another change.

The same checks run when the list is shown, when a placement is prepared and when it is published: a site that
was fine when the plan was made may not be by then.
"""

from django.contrib.contenttypes.models import ContentType
from django.db.models import CharField, Q
from django.db.models.functions import Cast

from apps.core.models import Job
from apps.sites.models import Site

DEPLOY_JOBS = ("launch_site", "redeploy_site")
# what rows() reads of a site and the objects it selects with it; a field left out costs a query a site
SITE_FIELDS = (
    "status", "kind", "locale", "look_seed", "last_health", "server_id", "current_release", "remote_path",
    "domain__name", "server__name",
    "brand__brand_name", "brand__tagline", "brand__cosmetic_niche", "brand__approval_status",
    "ai_spec__topic", "ai_spec__brand_name", "wayback_plan__review_status", "wayback_plan__output_dir",
    "migration__approved_hash",
)  # fmt: skip
ACTIVE = Job.ACTIVE
PUBLISH_JOB = "link_placement_publish"


def site_topic(site) -> str:
    spec = getattr(site, "ai_spec", None)
    if spec is not None:
        return spec.topic
    brand = getattr(site, "brand", None)
    if brand is not None:
        return brand.tagline or brand.get_cosmetic_niche_display() or brand.brand_name
    return ""


def site_name(site) -> str:
    spec = getattr(site, "ai_spec", None)
    brand = getattr(site, "brand", None)
    return (spec.brand_name if spec else "") or (brand.brand_name if brand else "") or site.domain.name


def busy_job(site, *, exclude_job: int | None = None, before: Job | None = None) -> Job | None:
    """A job that is changing the site now: one on the site itself, or another placement's publish on it.

    `before`: a publish waits only for the publishes queued before it, so two of them never wait for each other."""
    from .models import Placement

    placements = [str(pk) for pk in Placement.objects.filter(donor_site=site).values_list("pk", flat=True)]
    publishes = Q(content_type=ContentType.objects.get_for_model(Placement), object_id__in=placements,
                  job_type=PUBLISH_JOB)  # fmt: skip
    if before is not None:
        publishes &= Q(pk__lt=before.pk)
    jobs = Job.objects.filter(status__in=ACTIVE).filter(
        Q(content_type=ContentType.objects.get_for_model(Site), object_id=str(site.pk)) | publishes
    )
    return jobs.exclude(pk=exclude_job).order_by("created_at").first()


def buildable(site, *, released: set[int] | None = None) -> str:
    """Why the site cannot be built again now, or "". `released`: the ids of the sites with an approved AI release,
    when the caller looked them up for many sites at once."""
    from apps.aigen.services import approved_release

    if site.kind == Site.Kind.HREFLANG:  # a copy of its main site: a link goes there, and the copy repeats it
        return "an hreflang copy repeats its main site: place the link on the main site"
    if site.kind == Site.Kind.WAYBACK:
        plan = getattr(site, "wayback_plan", None)
        return (
            "" if plan is not None and plan.quality_ok and plan.output_dir else "the restored archive is not approved"
        )
    if site.kind == Site.Kind.MIGRATED:  # its deploy copies the approved build of the migration
        migration = getattr(site, "migration", None)
        return "" if migration is not None and migration.approved_hash else "the migration's build is not approved"
    if getattr(site, "ai_spec", None) is not None:  # one query less a site where the list selected it already
        has_release = site.pk in released if released is not None else approved_release(site) is not None
        return "" if has_release else "the AI site has no approved release"
    brand = getattr(site, "brand", None)
    return "" if brand is not None and brand.approval_status == "approved" else "the brand profile is not approved"


def problems(
    site,
    *,
    last_deploy: Job | None = None,
    deploy_known: bool = False,
    busy: Job | None = None,
    check_busy: bool = True,
    released: set[int] | None = None,
) -> list[str]:
    """Why the site cannot carry a placement now (empty = it can). deploy_known: last_deploy was looked up (None is
    then "never deployed", not "look it up"); released: see buildable()."""
    out = []
    if site.status != Site.Status.LIVE:
        out.append(f"the site is {site.get_status_display().lower()}, not live")
    if not (site.last_health or {}).get("ok"):
        out.append("the last health check did not pass")
    if not site.server_id or not site.current_release or not site.remote_path:
        out.append("the site has no deployed release on a server")
    if last_deploy is None and not deploy_known:
        last_deploy = Job.objects.filter(content_type__model="site", object_id=str(site.pk),
                                         job_type__in=DEPLOY_JOBS).order_by("-created_at").first()  # fmt: skip
    if last_deploy is not None and last_deploy.status not in (Job.Status.SUCCEEDED, *ACTIVE):
        out.append(f"the last deploy (job #{last_deploy.pk}) {last_deploy.status}")
    if check_busy:
        busy = busy if busy is not None else busy_job(site)
        if busy is not None:
            out.append(f"job #{busy.pk} ({busy.job_type}) is changing the site")
    if reason := buildable(site, released=released):
        out.append(reason)
    return out


def rows(sites) -> list[dict]:
    """Every site with what an operator needs to pick it and why it cannot be picked."""
    from apps.aigen.models import SiteRelease

    from .models import Placement

    # only the columns the checks read (the brand's JSON fields cost more than all the rest at 20 000 sites), and the
    # sites as a subquery, not 20 000 ids in each query
    chosen = sites
    sites = list(
        chosen.select_related("domain", "server", "brand", "ai_spec", "wayback_plan", "migration")
        .only(*SITE_FIELDS)
        .order_by("domain__name")
    )
    ids = chosen.annotate(sid=Cast("pk", CharField())).values("sid")
    last: dict[str, Job] = {}
    for job in Job.objects.filter(content_type__model="site", object_id__in=ids, job_type__in=DEPLOY_JOBS).order_by(
        "object_id", "-created_at"
    ):
        last.setdefault(job.object_id, job)
    busy: dict[str, Job] = {}
    for job in Job.objects.filter(content_type__model="site", object_id__in=ids, status__in=ACTIVE):
        busy.setdefault(job.object_id, job)
    publishing = Placement.objects.filter(donor_site__in=chosen, job__job_type=PUBLISH_JOB, job__status__in=ACTIVE)
    for p in publishing.select_related("job"):
        busy.setdefault(str(p.donor_site_id), p.job)
    # what each site would otherwise ask the database for itself: a query a site, 2 s for 5 000 sites
    ready = (SiteRelease.Status.APPROVED, SiteRelease.Status.DEPLOYED)
    released = set(
        SiteRelease.objects.filter(run__site__in=chosen, status__in=ready).values_list("run__site_id", flat=True)
    )
    out = []
    for site in sites:
        found = problems(
            site, last_deploy=last.get(str(site.pk)), deploy_known=True, check_busy=False, released=released
        )
        if job := busy.get(str(site.pk)):
            found.append(f"job #{job.pk} ({job.job_type}) is changing the site")
        out.append({
            "id": site.pk,
            "domain": site.domain.name,
            "server": site.server.name if site.server else None,
            "topic": site_topic(site),
            "locale": site.locale,
            "look": site.look_seed,
            "kind": site.kind,
            "status": site.status,
            "health_ok": bool((site.last_health or {}).get("ok")),
            "available": not found,
            "problems": found,
        })  # fmt: skip
    return out
