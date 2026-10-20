from django.core.management.base import BaseCommand

from apps.dns.models import DnsProvider
from apps.domains.models import Registrar
from apps.infra.models import HostingProvider
from apps.sites.models import Template


class Command(BaseCommand):
    help = "Creates fake providers and the starter template for local development (no paid calls)"

    def handle(self, *args, **opts):
        Registrar.objects.get_or_create(name="Fake registrar", defaults={"api_type": "fake"})
        DnsProvider.objects.get_or_create(name="Fake DNS", defaults={"api_type": "fake"})
        HostingProvider.objects.get_or_create(
            name="Fake hosting",
            defaults={"api_type": "fake", "regions": ["local"], "default_capacity": 6, "auto_provision": True},
        )
        Template.objects.get_or_create(name="Editorial classic", defaults={"path": "editorial-classic"})
        self.stdout.write(self.style.SUCCESS("fake providers and template are ready"))
