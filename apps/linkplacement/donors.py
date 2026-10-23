"""Which sites may carry a placement: live and healthy, deployed by a deploy that succeeded, buildable again
(the placement is published by a fresh build), and not in the middle of another change.

The same checks run when the list is shown, when a placement is prepared and when it is published: a site that
was fine when the plan was made may not be by then.
"""

from django.contrib.contenttypes.models import ContentType
from django.db.models import Q

from apps.core.models import Job
from apps.sites.models import Site

DEPLOY_JOBS = ("launch_site", "redeploy_site")
ACTIVE = (Job.Status.PENDING, Job.Status.RUNNING, Job.Status.WAITING)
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


def buildable(site) -> str:
    """Why the site cannot be built again now, or ""."""
    from apps.aigen.services import approved_release, has_generator

    if site.kind == Site.Kind.WAYBACK:
        plan = getattr(site, "wayback_plan", None)
        return (
            "" if plan is not None and plan.quality_ok and plan.output_dir else "the restored archive is not approved"
        )
    if has_generator(site):
        return "" if approved_release(site) is not None else "the AI site has no approved release"
    brand = getattr(site, "brand", None)
    return "" if brand is not None and brand.approval_status == "approved" else "the brand profile is not approved"


def problems(site, *, last_deploy: Job | None = None, busy: Job | None = None, check_busy: bool = True) -> list[str]:
    """Why the site cannot carry a placement now (empty = it can)."""
    out = []
    if site.status != Site.Status.LIVE:
        out.append(f"the site is {site.get_status_display().lower()}, not live")
    if not (site.last_health or {}).get("ok"):
        out.append("the last health check did not pass")
    if not site.server_id or not site.current_release or not site.remote_path:
        out.append("the site has no deployed release on a server")
    if last_deploy is None:
        last_deploy = Job.objects.filter(content_type__model="site", object_id=str(site.pk),
                                         job_type__in=DEPLOY_JOBS).order_by("-created_at").first()  # fmt: skip
    if last_deploy is not None and last_deploy.status not in (Job.Status.SUCCEEDED, *ACTIVE):
        out.append(f"the last deploy (job #{last_deploy.pk}) {last_deploy.status}")
    if check_busy:
        busy = busy if busy is not None else busy_job(site)
        if busy is not None:
            out.append(f"job #{busy.pk} ({busy.job_type}) is changing the site")
    if reason := buildable(site):
        out.append(reason)
    return out


def rows(sites) -> list[dict]:
    """Every site with what an operator needs to pick it and why it cannot be picked."""
    from .models import Placement

    sites = list(sites.select_related("domain", "server", "brand", "ai_spec", "wayback_plan").order_by("domain__name"))
    ids = [str(s.pk) for s in sites]
    last: dict[str, Job] = {}
    for job in Job.objects.filter(content_type__model="site", object_id__in=ids, job_type__in=DEPLOY_JOBS).order_by(
        "object_id", "-created_at"
    ):
        last.setdefault(job.object_id, job)
    busy: dict[str, Job] = {}
    for job in Job.objects.filter(content_type__model="site", object_id__in=ids, status__in=ACTIVE):
        busy.setdefault(job.object_id, job)
    publishing = Placement.objects.filter(donor_site__in=sites, job__job_type=PUBLISH_JOB, job__status__in=ACTIVE)
    for p in publishing.select_related("job"):
        busy.setdefault(str(p.donor_site_id), p.job)
    out = []
    for site in sites:
        found = problems(site, last_deploy=last.get(str(site.pk)), check_busy=False)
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
