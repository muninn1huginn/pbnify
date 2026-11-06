from django.db import models

from apps.core.models import TimeStamped


class Release(TimeStamped):
    """One build uploaded to the site's server. Kept after the node prunes it, for the history."""

    site = models.ForeignKey("sites.Site", related_name="releases", on_delete=models.CASCADE)
    name = models.CharField(max_length=32, help_text="Directory name under releases/ (build timestamp)")
    files = models.PositiveIntegerField(default=0)
    size_bytes = models.BigIntegerField(default=0)
    activated_at = models.DateTimeField(null=True, blank=True, help_text="Last time it became current")
    pruned = models.BooleanField(default=False, help_text="Removed from the server (DEPLOY_KEEP_RELEASES)")
    source = models.CharField(
        max_length=32, blank=True, help_text="An hreflang copy's release: the main site's release it copies"
    )

    class Meta:
        ordering = ["-name"]
        constraints = [models.UniqueConstraint(fields=["site", "name"], name="uniq_site_release")]

    def __str__(self):
        return f"{self.site} {self.name}"
