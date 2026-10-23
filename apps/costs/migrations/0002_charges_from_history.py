"""What was spent before the charge ledger existed: Claude calls (UsageRecord), purchases and new servers
(AuditLog with an amount), and DataForSEO (summed per research only: one charge per research, at its last change)."""

import re

from django.db import migrations

BUCKET_OF_KIND = {"purchase": "domains", "renewal": "domains", "server_create": "servers"}


def forward(apps, schema_editor):
    Charge = apps.get_model("costs", "Charge")
    UsageRecord = apps.get_model("aigen", "UsageRecord")
    AuditLog = apps.get_model("core", "AuditLog")
    Domain = apps.get_model("domains", "Domain")
    Placement = apps.get_model("linkplacement", "Placement")
    SiteResearch = apps.get_model("seo", "SiteResearch")
    PageSeo = apps.get_model("seo", "PageSeo")

    def project_of(site):
        return site.domain.project_id if site is not None else None

    rows = []
    donors = dict(Placement.objects.values_list("pk", "donor_site"))
    sites = {}
    for u in UsageRecord.objects.select_related("run__site__domain").iterator():
        site = u.run.site if u.run_id else None
        if site is None and (m := re.match(r"lp(\d+):", u.idempotency_key)) and int(m[1]) in donors:
            pk = donors[int(m[1])]
            if pk not in sites:
                sites[pk] = apps.get_model("sites", "Site").objects.select_related("domain").get(pk=pk)
            site = sites[pk]
        rows.append(Charge(bucket="claude", kind=u.step, amount=u.cost_usd, estimate=u.cost_is_estimate, at=u.created_at,
                           site=site, project_id=project_of(site), label=site.domain.name if site else "",
                           ref=f"claude:{u.idempotency_key}", details={"model": u.model, "history": True}))  # fmt: skip

    for a in AuditLog.objects.filter(kind__in=list(BUCKET_OF_KIND), amount__isnull=False):
        bucket = (a.details or {}).get("bucket") or BUCKET_OF_KIND[a.kind]
        site, project = None, None
        if a.kind == "purchase":
            ref = f"domain:{a.object_id}:purchase"
            domain = Domain.objects.filter(pk=a.object_id).first() if a.object_id.isdigit() else None
            if domain is not None:
                project = domain.project_id
                site = apps.get_model("sites", "Site").objects.filter(domain=domain).first()
        elif a.kind == "server_create":
            ref = f"server:{a.object_id}:created"
        else:
            ref = f"auditlog:{a.pk}"
        kind = {"server_create": "server"}.get(a.kind, a.kind)
        rows.append(Charge(bucket=bucket, kind=kind, amount=a.amount, currency=a.currency, at=a.created_at, site=site,
                           project_id=project, label=a.object_repr[:255], ref=ref, details={"history": True}))  # fmt: skip

    for model, name, site_of in ((SiteResearch, "siteresearch", lambda r: r.spec.site),
                                 (PageSeo, "pageseo", lambda r: r.page.site)):  # fmt: skip
        for r in model.objects.filter(cost_usd__gt=0):
            site = site_of(r)
            rows.append(Charge(bucket="dataforseo", kind="research", amount=r.cost_usd, at=r.updated_at, site=site,
                               project_id=project_of(site), label=site.domain.name,
                               ref=f"dataforseo:history:{name}:{r.pk}", details={"history": True}))  # fmt: skip
    Charge.objects.bulk_create(rows, ignore_conflicts=True)


class Migration(migrations.Migration):
    dependencies = [
        ("costs", "0001_charge"),
        ("aigen", "0015_link_placement_purposes"),
        ("core", "0008_auditlog_auth"),
        ("domains", "0010_costs_sync"),
        ("linkplacement", "0004_dofollow_links"),
        ("seo", "0003_search_engine"),
    ]

    operations = [migrations.RunPython(forward, migrations.RunPython.noop)]
