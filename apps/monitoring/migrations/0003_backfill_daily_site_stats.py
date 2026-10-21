"""Sum the uptime checks already stored into DailySiteStat, one GROUP BY per site and day."""

from django.db import migrations
from django.db.models import Count, Q, Sum
from django.db.models.functions import TruncDate


def backfill(apps, schema_editor):
    SiteCheck = apps.get_model("monitoring", "SiteCheck")
    DailySiteStat = apps.get_model("monitoring", "DailySiteStat")
    rows = (SiteCheck.objects.annotate(day=TruncDate("checked_at")).values("site_id", "day")
            .annotate(checks=Count("id"), ok=Count("id", filter=Q(ok=True)), ms_sum=Sum("response_ms"),
                      ms_count=Count("response_ms")).order_by())  # fmt: skip
    batch = []
    for r in rows.iterator(chunk_size=5000):
        batch.append(DailySiteStat(site_id=r["site_id"], day=r["day"], checks=r["checks"], ok=r["ok"],
                                   response_ms_sum=r["ms_sum"] or 0, response_ms_count=r["ms_count"]))  # fmt: skip
        if len(batch) >= 5000:
            DailySiteStat.objects.bulk_create(batch, ignore_conflicts=True)
            batch = []
    DailySiteStat.objects.bulk_create(batch, ignore_conflicts=True)


class Migration(migrations.Migration):
    dependencies = [("monitoring", "0002_daily_site_stats")]

    operations = [migrations.RunPython(backfill, migrations.RunPython.noop)]
