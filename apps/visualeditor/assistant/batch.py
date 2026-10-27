"""The Visual Editor's part in a request for several pages (apps.aieditor.batch, engine "visual"): an AI site's
pages, each asked about as the assistant's run on the page as saved, its scope the whole page; a proposal saved
through the editor's own save (its lock, checks, QA)."""

import json
from decimal import Decimal

from django.core.exceptions import ValidationError
from django.db import transaction
from django.utils import timezone

from apps.aieditor import batch
from apps.aieditor import services as runs
from apps.aieditor.models import EditRun
from apps.aieditor.planner import MAX_PAGE_CHARS, MAX_TOKENS, model
from apps.aigen.runtime import cost

from .. import services
from .services import ENGINE

PROMPT_TOKENS = 3000  # the instructions and the request, around a page


def check(site, path: str) -> None:
    if services.source(site)._find(path).archived_at:
        raise ValidationError({"paths": f"{path} is archived"})


def page_cost(site, path: str) -> tuple[Decimal, bool]:
    """A page's document in and a plan out."""
    doc = services.open_page(site, path)
    chars = len(json.dumps(doc["blocks"], ensure_ascii=False)) + len(doc["title"]) + len(doc["description"])
    return cost(model(), chars // 3 + PROMPT_TOKENS, min(chars // 6 + 500, MAX_TOKENS)), chars > MAX_PAGE_CHARS


def create(site, path: str, prompt: str, user, b) -> EditRun:
    page = services.open_page(site, path)
    base = {k: page[k] for k in ("schema_version", "title", "description", "summary", "blocks")}
    return runs.create_run(site, path, prompt, user, key="", base=base, base_revision=page["revision"],
                           source_kind="ai", engine=ENGINE, scope={"level": "page"}, batch=b)  # fmt: skip


def save(run: EditRun, user) -> int:
    try:
        with transaction.atomic():
            locked = EditRun.objects.select_for_update().get(pk=run.pk)
            if locked.status != EditRun.Status.PROPOSED:
                raise ValidationError("applied or discarded meanwhile")
            page = services.save(run.site, run.path, run.proposed, user, base=run.base_revision)
            locked.status, locked.applied_by, locked.applied_at = EditRun.Status.APPLIED, user, timezone.now()
            locked.applied_revision = page["revision"]
            locked.save(update_fields=["status", "applied_by", "applied_at", "applied_revision", "updated_at"])
    except ValidationError as exc:
        if "changed since" in " ".join(exc.messages):
            raise batch.Stale from exc
        raise
    return page["revision"]


batch.register(ENGINE, batch.Engine(check=check, cost=page_cost, create=create, save=save))
