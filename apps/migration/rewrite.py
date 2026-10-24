"""AI Rewrite of chosen blocks (docs/MIGRATION.md, section 5): one block of one page rewritten as the operator asks,
proposed with its diff, applied by the build only once accepted.

A block is the one the build has (after the translation, before the rules: apps.migration.segments), with its
markup as placeholders; a rewrite that does not keep them is not proposed. An accepted rewrite is keyed by the
block's text: if the block changed since (a new translation, a corrected one), it is no longer applied and shows as
stale. The call is a job on Claude's worker, under the budget, like the translation's.
"""

import hashlib

from apps.aigen import prompts as aigen_prompts
from apps.aigen.providers import Request
from apps.aigen.runtime import call, claude_month_spend, claude_quota
from apps.builder.dom import parse

from .models import BlockRewrite, MigrationJob, MigrationPage
from .prompts import PURPOSE
from .segments import apply_translations, blocks, same_placeholders
from .translate import BudgetExceeded, _model, page_html, prompt_version, translations_for

SCHEMA = {"type": "object", "properties": {"text": {"type": "string"}}, "required": ["text"],
          "additionalProperties": False}  # fmt: skip


def version_html(job: MigrationJob, page: MigrationPage, lang: str) -> str:
    """The page as the build has it before the rules: the original, or its translation into `lang`."""
    html = page_html(job, page)
    if lang:
        html = apply_translations(html, translations_for(job, page, lang), metadata=job.translate_metadata)[0]
    return html


def page_blocks(job: MigrationJob, page: MigrationPage, lang: str) -> list[str]:
    html = version_html(job, page, lang)
    return [b.text for b in blocks(html, parse(html))[0]]


def accepted(job: MigrationJob, page: MigrationPage, lang: str) -> dict[str, str]:
    """{block text: its accepted rewrite} for the build."""
    rows = BlockRewrite.objects.filter(job=job, page=page, lang=lang, status=BlockRewrite.Status.ACCEPTED)
    return {r.source: r.target for r in rows.order_by("created_at")}


def write(rewrite: BlockRewrite) -> BlockRewrite:
    """Claude's rewrite of the block, checked: proposed, or failed with the reason."""
    quota = claude_quota()
    if quota is not None and claude_month_spend() >= quota:
        raise BudgetExceeded(f"The monthly Claude budget (${quota}) is used up: raise it in Costs")
    version = prompt_version(PURPOSE["rewrite"])
    job = rewrite.job
    note = ""
    for attempt in (1, 2):
        vals = {"page": rewrite.page.url, "lang": rewrite.lang or "the block's own", "block": rewrite.source,
                "instruction": rewrite.instruction + note}  # fmt: skip
        content = hashlib.sha256(f"{version.pk}\x00{rewrite.source}\x00{vals['instruction']}".encode()).hexdigest()
        req = Request(kind=PURPOSE["rewrite"], model=_model(), system=aigen_prompts.fill(version.system, vals),
                      prompt=aigen_prompts.fill(version.template, vals), schema=SCHEMA, max_tokens=4000,
                      context={"text": rewrite.source, "instruction": rewrite.instruction})  # fmt: skip
        data = call(None, req, key=f"mig{job.pk}:rw{rewrite.pk}:{content[:32]}:a{attempt}", step="migration_rewrite",
                    site=job.site)  # fmt: skip
        text = str((data or {}).get("text") or "").strip()
        if text and same_placeholders(rewrite.source, text):
            rewrite.target, rewrite.status, rewrite.error = text, BlockRewrite.Status.PROPOSED, ""
            break
        note = "\nYour previous answer lost or added a <n> tag: keep every tag of the block exactly once."
    else:
        rewrite.status, rewrite.error = BlockRewrite.Status.FAILED, "The rewrite did not keep the block's markup"
    rewrite.save(update_fields=["target", "status", "error"])
    return rewrite


def fake_answer(ctx: dict) -> dict:
    return {"text": f"{ctx.get('text', '')} (rewritten)"}
