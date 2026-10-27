"""AI Site Editor: one request to change one page, the plan Claude made
for it and the proposal it gives, until it is applied (saved as the page's next revision through its content
source, apps.cms.sources), discarded, or found stale.

The page's revisions, history and publishing stay the Content editor's: a run only remembers which revision it was
made on (base) and which one applying it saved (applied_revision).

Two engines plan runs (planner.PLANNERS): "content" (the Content editor's, on the page's HTML blocks) and "visual"
(the Visual Editor's assistant, apps.visualeditor.assistant, on its document, within a scope). Requests, budget,
usage, idempotency, the job and the audit are the same for both.
"""

from django.conf import settings
from django.db import models

from apps.core.models import TimeStamped


class EditBatch(TimeStamped):
    """One request for several pages, named one by one (a run each, planned and checked on its own); nothing of it
    is applied until the operator applies a page's proposal or all of them. The runs are the batch's results."""

    site = models.ForeignKey("sites.Site", related_name="ai_edit_batches", on_delete=models.CASCADE)
    prompt = models.TextField()
    paths = models.JSONField(help_text="The pages asked about, as the operator chose them")
    key = models.CharField(max_length=64, blank=True, help_text="The client's idempotency key: a repeat is this batch")
    engine = models.CharField(max_length=8, default="visual")
    estimate_usd = models.DecimalField(max_digits=10, decimal_places=4, default=0)
    created_by = models.ForeignKey(settings.AUTH_USER_MODEL, null=True, related_name="+", on_delete=models.SET_NULL)

    class Meta:
        ordering = ["-created_at"]
        constraints = [
            models.UniqueConstraint(fields=["site", "created_by", "key"], condition=~models.Q(key=""),
                                    name="aieditor_batch_key"),
        ]  # fmt: skip

    def __str__(self):
        return f"AI batch #{self.pk} ({len(self.paths)} pages)"


class EditRun(TimeStamped):
    class Status(models.TextChoices):
        QUEUED = "queued", "Queued"
        PLANNING = "planning", "Writing the plan"
        PROPOSED = "proposed", "Proposed"
        CLARIFY = "clarify", "Needs a clearer request"
        FAILED = "failed", "Failed"
        APPLIED = "applied", "Applied"
        DISCARDED = "discarded", "Discarded"
        STALE = "stale", "Stale: the page changed"
        CANCELLED = "cancelled", "Cancelled"

    ACTIVE = (Status.QUEUED, Status.PLANNING)
    OPEN = (Status.PROPOSED, Status.CLARIFY, Status.FAILED, Status.STALE)  # waiting for the operator

    site = models.ForeignKey("sites.Site", related_name="ai_edits", on_delete=models.CASCADE)
    path = models.CharField(max_length=500, help_text='The page\'s URL path: "/", "/about/"')
    prompt = models.TextField()
    key = models.CharField(max_length=64, blank=True, help_text="The client's idempotency key: a repeat is this run")
    status = models.CharField(max_length=10, choices=Status.choices, default=Status.QUEUED)
    engine = models.CharField(max_length=8, default="content", help_text="Who plans it: content | visual")
    scope = models.JSONField(default=dict, blank=True, help_text="visual: {level: block|section|page, target}")
    # a run of a request for several pages: applied as the page's next revision, not in an editor's draft
    batch = models.ForeignKey(EditBatch, null=True, blank=True, related_name="runs", on_delete=models.CASCADE)
    source_kind = models.CharField(max_length=16)
    # what the plan was made on: the page's revision then (None: the page as made) and its document's hash
    base_revision = models.PositiveBigIntegerField(null=True, blank=True)
    base_hash = models.CharField(max_length=64)
    base = models.JSONField(default=dict, help_text="The page's document the plan was made on")
    plan = models.JSONField(default=dict, blank=True, help_text="{summary, operations, warnings, clarification}")
    proposed = models.JSONField(default=dict, blank=True, help_text="The page's document with the plan applied")
    changes = models.JSONField(default=list, blank=True, help_text="What changed: fields and blocks")
    checks = models.JSONField(default=list, blank=True, help_text="[{level: blocker|warning|info, message}]")
    model = models.CharField(max_length=64, blank=True)
    prompt_version = models.ForeignKey("aigen.PromptVersion", null=True, blank=True, related_name="+",
                                       on_delete=models.SET_NULL)  # fmt: skip
    usd = models.DecimalField(max_digits=10, decimal_places=4, default=0)
    error = models.TextField(blank=True)
    regenerated_from = models.ForeignKey("self", null=True, blank=True, related_name="+", on_delete=models.SET_NULL)
    task = models.ForeignKey("core.Job", null=True, blank=True, related_name="+", on_delete=models.SET_NULL)
    created_by = models.ForeignKey(settings.AUTH_USER_MODEL, null=True, related_name="+", on_delete=models.SET_NULL)
    applied_by = models.ForeignKey(settings.AUTH_USER_MODEL, null=True, blank=True, related_name="+",
                                   on_delete=models.SET_NULL)  # fmt: skip
    applied_at = models.DateTimeField(null=True, blank=True)
    applied_revision = models.PositiveBigIntegerField(null=True, blank=True)

    class Meta:
        ordering = ["-created_at"]
        indexes = [models.Index(fields=["site", "path", "-created_at"])]
        constraints = [
            models.UniqueConstraint(fields=["site", "created_by", "key"], condition=~models.Q(key=""),
                                    name="aieditor_run_key"),
        ]  # fmt: skip

    def __str__(self):
        return f"AI edit #{self.pk} of {self.path}"

    @property
    def blockers(self) -> list[str]:
        return [c["message"] for c in self.checks if c.get("level") == "blocker"]
