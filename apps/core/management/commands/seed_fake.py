from django.core.management.base import BaseCommand

from apps.dns.models import DnsProvider
from apps.domains.models import Registrar
from apps.infra.models import HostingProvider
from apps.sites.models import Template


class Command(BaseCommand):
    help = "Створює fake-провайдерів і стартовий шаблон для локальної розробки (без платних викликів)"

    def handle(self, *args, **opts):
        Registrar.objects.get_or_create(name="Fake registrar", defaults={"api_type": "fake"})
        DnsProvider.objects.get_or_create(name="Fake DNS", defaults={"api_type": "fake"})
        HostingProvider.objects.get_or_create(
            name="Fake hosting",
            defaults={"api_type": "fake", "regions": ["local"], "default_capacity": 6, "auto_provision": True},
        )
        Template.objects.get_or_create(name="Editorial classic", defaults={"path": "editorial-classic"})
        self.stdout.write(self.style.SUCCESS("fake-провайдери та шаблон готові"))
