from django.db import models

from apps.core.models import TimeStamped


class EditorialDestination(TimeStamped):
    """A vetted external source/partner or brand material that articles may link to."""

    class Relationship(models.TextChoices):
        SOURCE = "source", "Source (citation)"
        PARTNER = "partner", "Partner"
        SPONSORED = "sponsored", "Paid placement"
        AFFILIATE = "affiliate", "Affiliate programme"
        INTERNAL = "internal", "Same-brand material"

    url = models.URLField(max_length=1000, unique=True)
    description = models.TextField()
    relationship = models.CharField(max_length=16, choices=Relationship.choices)
    attribution = models.CharField(max_length=255, blank=True, help_text="How to credit the source/partner")
    is_active = models.BooleanField(default=True)

    def __str__(self):
        return self.url

    @property
    def required_rel(self) -> str:
        """rel required by the nature of the link (paid/affiliate links must be marked sponsored)."""
        return {"sponsored": "sponsored", "affiliate": "sponsored"}.get(self.relationship, "")


class EditorialLink(TimeStamped):
    class Rel(models.TextChoices):
        NONE = "", "plain"
        NOFOLLOW = "nofollow", "nofollow"
        SPONSORED = "sponsored", "sponsored"
        UGC = "ugc", "ugc"

    site = models.ForeignKey("sites.Site", related_name="editorial_links", on_delete=models.CASCADE)
    article = models.ForeignKey("sites.Article", related_name="editorial_links", on_delete=models.CASCADE)
    destination = models.ForeignKey(EditorialDestination, related_name="links", on_delete=models.PROTECT)
    anchor_text = models.CharField(max_length=255)
    rel = models.CharField(max_length=16, choices=Rel.choices, blank=True)
    disclosure = models.CharField(max_length=255, blank=True, help_text='Reader-facing label, e.g. "Advertisement"')
    last_status = models.PositiveSmallIntegerField(null=True, blank=True)
    last_checked_at = models.DateTimeField(null=True, blank=True)
    check_result = models.JSONField(default=dict, blank=True)

    def __str__(self):
        return f"{self.article} → {self.destination}"
