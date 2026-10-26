"""Translation of a migration (docs/MIGRATION.md, section 6): the pages' segments (apps.migration.segments)
translated by Claude in batches, into the Translation Memory, which every build reads.

Nothing is paid for twice: a segment already in the memory (the same text, languages and glossary, from this
migration or any other) is not sent; a batch is a ledger call under a key of its content (apps.aigen.runtime.call),
so a retried step reuses its answer. The monthly Claude budget is checked before each batch: when it is used up the
step stops, what was translated is kept, and the rest is translated once the budget allows.

A translation that does not keep its placeholders is not stored: asked once more, then reported untranslated (the
page keeps that text in the source language).
"""

import hashlib
import json
import re
import time
from collections import Counter
from decimal import Decimal

from django.utils.text import slugify

from apps.aigen import prompts as aigen_prompts
from apps.aigen.models import PromptPreset, PromptVersion, UsageRecord
from apps.aigen.providers import Request
from apps.aigen.runtime import call, claude_month_spend, claude_quota, cost
from apps.aigen.validation import BCP47

from .models import MigrationJob, MigrationPage, TranslationMemory
from .prompts import PURPOSE
from .segments import PLACEHOLDER, key_of, page_segments, same_placeholders
from .source import job_dir, snapshot_dir

MAX_LANGS = 10
MAX_GLOSSARY = 500
BATCH_SEGMENTS = 80
BATCH_CHARS = 12000
HTML_LANG = re.compile(r"<html\b[^>]*\blang\s*=\s*[\"']?([A-Za-z]{2,3}(?:-[A-Za-z0-9]{2,8})*)", re.I)
SCHEMA = {
    "type": "object",
    "properties": {"segments": {"type": "array", "items": {
        "type": "object", "properties": {"id": {"type": "string"}, "text": {"type": "string"}},
        "required": ["id", "text"], "additionalProperties": False}}},
    "required": ["segments"], "additionalProperties": False,
}  # fmt: skip


class BudgetExceeded(Exception):
    pass


# --- settings ----------------------------------------------------------------------------------------------
def clean_glossary(rows) -> list[dict]:
    out = {}
    for row in rows if isinstance(rows, list) else []:
        if isinstance(row, dict) and (term := str(row.get("term") or "").strip()[:200]):
            out[term] = {"term": term, "translation": str(row.get("translation") or "").strip()[:200]}
    return list(out.values())[:MAX_GLOSSARY]


def settings_problems(job: MigrationJob) -> list[str]:
    """Why the translation settings cannot be used (empty when they can)."""
    if not job.translate:
        return []
    problems = []
    langs = job.target_langs or []
    if not langs:
        problems.append("Choose the language to translate into")
    if bad := [lang for lang in langs if not BCP47.match(lang)]:
        problems.append(f"Not a BCP 47 tag like de or pt-BR: {', '.join(bad)}")
    if len(langs) > MAX_LANGS:
        problems.append(f"At most {MAX_LANGS} languages")
    if job.translate_mode == MigrationJob.TranslateMode.REPLACE and len(langs) > 1:
        problems.append("Replacing the original takes one language: add languages to have several")
    if job.source_lang and not BCP47.match(job.source_lang):
        problems.append(f"Not a BCP 47 tag: {job.source_lang}")
    source = source_lang(job)
    if source and source.split("-")[0] in {lang.split("-")[0] for lang in langs}:
        problems.append(f"The site is in {source} already")
    return problems


def glossary_hash(job: MigrationJob) -> str:
    rows = sorted((g["term"], g["translation"]) for g in clean_glossary(job.glossary))
    return hashlib.sha256(json.dumps(rows).encode()).hexdigest() if rows else ""


def _pages(job: MigrationJob) -> list[MigrationPage]:
    return list(job.pages.filter(status=MigrationPage.Status.SAVED, selected=True))


def page_html(job: MigrationJob, page: MigrationPage) -> str:
    return (snapshot_dir(job) / page.path).read_bytes().decode("utf-8", "replace")


def source_lang(job: MigrationJob) -> str:
    """The language given, else the one most pages declare (<html lang>), else "" (Claude detects it)."""
    if job.source_lang:
        return job.source_lang
    if detected := (job.translation or {}).get("detected"):
        return detected
    found = Counter()
    for page in _pages(job)[:50]:
        if m := HTML_LANG.search(page_html(job, page)[:5000]):
            found[m.group(1).lower()] += 1
    return found.most_common(1)[0][0] if found else ""


# --- segments ----------------------------------------------------------------------------------------------
def segments_of(job: MigrationJob, page: MigrationPage) -> list[str]:
    """The page's segments, cached by its hash (the snapshot never changes)."""
    meta = int(job.translate_metadata)
    cached = job_dir(job) / "objects" / "segments" / f"{page.sha256}-{meta}.json"
    if cached.exists():
        return json.loads(cached.read_text())
    texts = page_segments(page_html(job, page), metadata=bool(meta))
    cached.parent.mkdir(parents=True, exist_ok=True)
    cached.write_text(json.dumps(texts, ensure_ascii=False))
    return texts


def slug_parts(page: MigrationPage) -> list[str]:
    """The words of the page's address (its folder names), for translated slugs."""
    from urllib.parse import unquote, urlsplit

    return [p for p in unquote(urlsplit(page.url).path).split("/") if p and not re.search(r"\.\w{2,5}$", p)]


def wanted(job: MigrationJob) -> dict[str, list[str]]:
    """Every distinct text the job translates: {"text": [...], "slug": [...]}."""
    texts = {}
    slugs = {}
    for page in _pages(job):
        texts.update(dict.fromkeys(segments_of(job, page)))
        if job.translate_slugs:
            slugs.update(dict.fromkeys(slug_parts(page)))
    return {"text": list(texts), "slug": list(slugs)}


def memory(texts: list[str], source: str, target: str, ghash: str, kind: str = "text") -> dict[str, str]:
    """What the memory has for these texts: {source text: translation}."""
    out = {}
    hashes = {key_of(t): t for t in texts}
    keys = list(hashes)
    for i in range(0, len(keys), 500):
        rows = TranslationMemory.objects.filter(source_hash__in=keys[i : i + 500], source_lang=source or "auto",
                                                target_lang=target, glossary_hash=ghash,
                                                kind=kind).values_list("source_hash", "target")  # fmt: skip
        out.update({hashes[h]: t for h, t in rows})
    return out


def translations_for(job: MigrationJob, page: MigrationPage, lang: str) -> dict[str, str]:
    return memory(segments_of(job, page), source_lang(job), lang, glossary_hash(job))


def slug_map(job: MigrationJob, lang: str) -> dict[str, str]:
    if not job.translate_slugs:
        return {}
    parts = list({p for page in _pages(job) for p in slug_parts(page)})
    return memory(parts, source_lang(job), lang, glossary_hash(job), kind="slug")


# --- estimate ----------------------------------------------------------------------------------------------
def _model() -> str:
    from apps.ai.models import ClaudeAccount

    return ClaudeAccount.current().model


def _usd(chars: int, segments: int) -> Decimal:
    batches = max(1, -(-segments // BATCH_SEGMENTS)) if segments else 0
    tokens_in = chars // 3 + batches * 1500  # the text, the ids and the instructions
    tokens_out = int(chars / 3 * 1.3) + segments * 8
    return cost(_model(), tokens_in, tokens_out) if segments else Decimal(0)


def estimate(job: MigrationJob) -> dict:
    """What translating would send and cost, per language, before anything is paid for (the memory's segments are
    free), and why it cannot run (problems)."""
    problems = settings_problems(job)
    if not job.translate or problems:
        return {"langs": {}, "usd": "0.00", "problems": problems}
    todo = wanted(job)
    source, ghash = source_lang(job), glossary_hash(job)
    langs, total = {}, Decimal(0)
    for lang in job.target_langs:
        rest = {kind: [t for t in texts if t not in memory(texts, source, lang, ghash, kind)]
                for kind, texts in todo.items()}  # fmt: skip
        n = sum(len(v) for v in rest.values())
        chars = sum(len(t) for v in rest.values() for t in v)
        usd = _usd(chars, n)
        total += usd
        langs[lang] = {"segments": sum(len(v) for v in todo.values()), "to_translate": n, "chars": chars,
                       "usd": str(usd.quantize(Decimal("0.01")))}  # fmt: skip
    quota, spent = claude_quota(), claude_month_spend()
    if quota is not None and spent + total > quota:
        problems.append(f"The monthly Claude budget (${quota}) would be exceeded: ${spent:.2f} spent, "
                        f"${total:.2f} estimated")  # fmt: skip
    return {"source_lang": source or "detected by Claude", "langs": langs,
            "usd": str(total.quantize(Decimal("0.01"))), "problems": problems}  # fmt: skip


def spent(job: MigrationJob) -> Decimal:
    from django.db.models import Sum

    return UsageRecord.objects.filter(idempotency_key__startswith=f"mig{job.pk}:").aggregate(
        s=Sum("cost_usd"))["s"] or Decimal(0)  # fmt: skip


# --- translating -------------------------------------------------------------------------------------------
def prompt_version(purpose: str) -> PromptVersion:
    preset = PromptPreset.objects.filter(purpose=purpose, is_active=True).first()
    version = preset.published() if preset else None
    if version is None:
        raise ValueError(f"No published prompt for {purpose}: AI prompts")
    return version


def batches(items: list[tuple[str, str]]):
    """(kind, text) pairs in batches of at most BATCH_SEGMENTS segments and BATCH_CHARS characters."""
    batch, size = [], 0
    for item in items:
        if batch and (len(batch) >= BATCH_SEGMENTS or size + len(item[1]) > BATCH_CHARS):
            yield batch
            batch, size = [], 0
        batch.append(item)
        size += len(item[1])
    if batch:
        yield batch


def _glossary_text(job: MigrationJob) -> str:
    rows = clean_glossary(job.glossary)
    return "\n".join(f"- {g['term']} → {g['translation']}" if g["translation"] else f"- {g['term']} (keep as it is)"
                     for g in rows) or "—"  # fmt: skip


def clean_slug(text: str) -> str:
    return slugify(text)[:80].strip("-")


def checked(kind: str, source: str, target) -> str | None:
    """The translation if it may be used, else None."""
    if not isinstance(target, str) or not target.strip():
        return None
    target = target.strip()
    if kind == "slug":
        return clean_slug(target) or None
    if PLACEHOLDER.search(source) or PLACEHOLDER.search(target):
        return target if same_placeholders(source, target) else None
    return target


def translate_batch(job: MigrationJob, lang: str, batch: list[tuple[str, str]], version: PromptVersion) -> list[str]:
    """One batch into the memory; asked once more for the segments that came back wrong. -> those still wrong."""
    source, ghash = source_lang(job), glossary_hash(job)
    todo = list(batch)
    for attempt in (1, 2):
        items = [{"id": f"s{i}", "kind": kind, "text": text} for i, (kind, text) in enumerate(todo)]
        vals = {"source_lang": source or "detect it from the text", "target_lang": lang,
                "site": job.site.domain.name, "glossary": _glossary_text(job),
                "segments": json.dumps(items, ensure_ascii=False)}  # fmt: skip
        if attempt == 2:
            vals["segments"] += "\nKeep every <n>…</n> and <n/> tag of each segment exactly once."
        content = hashlib.sha256(json.dumps([lang, source, ghash, version.pk, items]).encode()).hexdigest()
        req = Request(kind=PURPOSE["translate"], model=_model(), system=aigen_prompts.fill(version.system, vals),
                      prompt=aigen_prompts.fill(version.template, vals), schema=SCHEMA, max_tokens=16000,
                      context={"lang": lang, "items": items})  # fmt: skip
        data = call(None, req, key=f"mig{job.pk}:{content[:40]}:a{attempt}", step="migration_translate", site=job.site)
        rows_in = (data or {}).get("segments") or []
        answers = {row.get("id"): row.get("text") for row in rows_in if isinstance(row, dict)}
        wrong, rows = [], []
        for item, (kind, text) in zip(items, todo, strict=True):
            target = checked(kind, text, answers.get(item["id"]))
            if target is None:
                wrong.append((kind, text))
            else:
                rows.append(TranslationMemory(source_hash=key_of(text), source_lang=source or "auto", target_lang=lang,
                                              glossary_hash=ghash, kind=kind, source=text, target=target,
                                              prompt_version=version, model=req.model))  # fmt: skip
        TranslationMemory.objects.bulk_create(rows, ignore_conflicts=True)
        todo = wrong
        if not todo:
            break
    return [text for _, text in todo]


def run(job: MigrationJob, log=lambda msg: None) -> dict:
    """Every language's missing segments translated into the memory. -> the progress kept on the job."""
    if problems := settings_problems(job):
        raise ValueError("; ".join(problems))
    version = prompt_version(PURPOSE["translate"])
    source = source_lang(job)
    todo = wanted(job)
    ghash = glossary_hash(job)
    progress = {"source_lang": source, "langs": {}, "failed": []}
    for lang in job.target_langs:
        rest = [(kind, t) for kind, texts in todo.items() for t in texts
                if t not in memory(texts, source, lang, ghash, kind)]  # fmt: skip
        failed = []
        total = sum(len(v) for v in todo.values())
        parts = list(batches(rest))
        log(f"{lang}: {total} segments, {total - len(rest)} in the memory already, {len(rest)} to translate in "
            f"{len(parts)} batch(es)")  # fmt: skip
        for n, batch in enumerate(parts, 1):
            quota = claude_quota()
            if quota is not None and claude_month_spend() >= quota:
                raise BudgetExceeded(f"The monthly Claude budget (${quota}) is used up: raise it in Costs; what is "
                                     "translated is kept")  # fmt: skip
            started = time.monotonic()
            wrong = translate_batch(job, lang, batch, version)
            failed += wrong
            log(f"{lang}: batch {n}/{len(parts)}: {len(batch) - len(wrong)} of {len(batch)} segments translated "
                f"in {time.monotonic() - started:.0f} s")  # fmt: skip
            # the tab shows how far it is while it runs
            sent = sum(map(len, parts[:n]))
            progress["langs"][lang] = {"segments": total, "translated": total - len(rest) + sent - len(failed),
                                       "failed": len(failed), "batch": n, "batches": len(parts)}  # fmt: skip
            MigrationJob.objects.filter(pk=job.pk).update(translation=progress)
        progress["langs"][lang] = {"segments": total, "translated": total - len(failed), "failed": len(failed)}
        progress["failed"] += [{"lang": lang, "text": t[:300]} for t in failed[:50]]
        log(f"{lang}: {total - len(failed)} of {total} segments translated ({len(rest)} sent)")
    progress["usd"] = str(spent(job).quantize(Decimal("0.01")))
    MigrationJob.objects.filter(pk=job.pk).update(translation=progress)
    return progress


def missing_any(job: MigrationJob) -> bool:
    """Has a segment of some language no translation yet (a build would leave it in the source language)."""
    if not job.translate or settings_problems(job):
        return False
    source, ghash = source_lang(job), glossary_hash(job)
    todo = wanted(job)
    return any(len(memory(texts, source, lang, ghash, kind)) < len(texts)
               for lang in job.target_langs for kind, texts in todo.items() if texts)  # fmt: skip


def fake_answer(ctx: dict) -> dict:
    """The fake provider's translation (tests, the test stand): the text marked with the language."""
    lang = ctx.get("lang", "xx")
    out = []
    for item in ctx.get("items") or []:
        text = clean_slug(f"{lang}-{item['text']}") if item["kind"] == "slug" else f"[{lang}] {item['text']}"
        out.append({"id": item["id"], "text": text})
    return {"segments": out}
