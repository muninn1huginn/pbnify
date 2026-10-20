from decimal import Decimal

from django.core.management import call_command
from django.core.management.base import BaseCommand
from django.utils import timezone

from apps.core.jobs import create_job, run_job
from apps.domains.models import Domain, Registrar
from apps.pipeline.launch import approve_purchase
from apps.sites.models import BrandProfile, Site, Template


class Command(BaseCommand):
    help = "Наскрізний запуск сайту у fake-режимі: домен → BrandProfile → Site → Job → деплой"

    def add_arguments(self, parser):
        parser.add_argument("domain")
        parser.add_argument("--brand", default="Lumière Skin Notes")
        parser.add_argument("--niche", default="skincare")
        parser.add_argument("--locale", default="uk")
        parser.add_argument("--market", default="UA")

    def handle(self, *args, domain, brand, niche, locale, market, **opts):
        call_command("seed_fake", verbosity=0)
        registrar = Registrar.objects.get(api_type="fake")
        d, _ = Domain.objects.get_or_create(name=domain, defaults={"registrar": registrar})
        if d.status in (Domain.Status.CANDIDATE, Domain.Status.CHECKED):
            approve_purchase(d, None, Decimal("15"))
        site, _ = Site.objects.get_or_create(
            domain=d, defaults={"locale": locale, "template": Template.objects.first()}
        )
        BrandProfile.objects.get_or_create(
            site=site,
            defaults={
                "brand_name": brand,
                "cosmetic_niche": niche,
                "market": market,
                "locale": locale,
                "tagline": "",
                "approval_status": BrandProfile.Approval.APPROVED,
                "approved_at": timezone.now(),
            },
        )
        job = create_job("launch_site", site)
        result = run_job(job.pk)
        job.refresh_from_db()
        for step in job.steps.all():
            self.stdout.write(
                f"  {step.order}. {step.name:18} {step.status:8} {step.error.splitlines()[0] if step.error else ''}"
            )
        site.refresh_from_db()
        self.stdout.write(
            f"job #{job.pk}: {result.status}; site {site.domain} → {site.status}; path {site.remote_path}"
        )
