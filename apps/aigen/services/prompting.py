"""The requests to Claude: the blueprint's and a page's, filled from the run's snapshot and its prompt versions."""

import json

from django.conf import settings

from apps.seo.models import PageSeo
from apps.seo.services import brief, fake_context, site_words, target_words

from .. import prompts
from ..models import (
    GeneratedPage,
    GenerationRun,
    PromptVersion,
)
from ..providers import Request
from ..qa import SHORT_PAGES
from ..runtime import common_values, run_prompt
from ..validation import (
    BLUEPRINT_SCHEMA,
    CONTENT_SCHEMA,
    TRANSLATION_SCHEMA,
)
from . import layout


def keywords_brief(keywords: list[dict]) -> str:
    """The blueprint's part of the SEO work: share the operator's keywords out between the pages."""
    if not keywords:
        return ""
    listed = "\n".join(f"- {k['keyword']} ({k['volume'] if k.get('volume') is not None else '?'})" for k in keywords)
    return (
        "KEYWORDS (the operator's list, monthly search volume in brackets). In each page's \"keywords\" list the "
        "ones that page should rank for, written exactly as here; the first one is the page's primary keyword "
        "(its title, H1 and URL are built on it). A primary keyword belongs to one page only: two pages for one "
        "query compete with each other. Group close variants of one query on the same page; give the broad, "
        "high-volume keywords to the home and category pages and the specific ones to articles. About, contact "
        "and legal pages get no keywords. A keyword that fits no page may stay unused.\n" + listed
    )


def blueprint_request(snap: dict, version: PromptVersion, problems: list[str] | None = None) -> Request:
    s = snap["spec"]
    values = {
        **common_values(snap),
        "mix": json.dumps(s["page_mix"]),
        "pages": s["page_target"],
        "seo": keywords_brief(s.get("keywords") or []),
    }
    if problems:
        values["operator_notes"] = (
            "Your previous plan was rejected by validation. Fix exactly these problems:\n- " + "\n- ".join(problems)
        )
    ctx = {
        "mix": s["page_mix"],
        "topic": s["topic"],
        "brand_name": s["brand_name"],
        "keywords": [k["keyword"] for k in s.get("keywords") or []],
    }
    return Request(
        kind="blueprint",
        model=snap["model"],
        system=version.system,
        prompt=prompts.fill(version.template, values),
        schema=BLUEPRINT_SCHEMA,
        effort="high",
        context=ctx,
    )


def page_words(page: GeneratedPage) -> int | None:
    """How long the page should be, from the competitors: its own research, else the site's. None for a page that
    is short by nature (about, contact, legal…) and has no keywords of its own."""
    seo = PageSeo.objects.filter(page=page).first()
    if seo is not None and seo.keywords:
        return target_words(seo)
    if page.page_type in SHORT_PAGES:
        return None
    return site_words(page.site)


def length_text(words: int | None) -> str:
    if words is None:
        return "as short as this kind of page needs"
    return f"about {words} words of body text (as long as the pages that rank for this topic)"


def output_tokens(words: int) -> int:
    """A page of this many words as JSON blocks: what an estimate or a budget check counts."""
    return max(1500, round(words * 3.3))


def page_values(snap: dict, plan: dict, locale: str, links: str = "", notes: str = "") -> dict:
    return {
        **common_values(snap),
        "locale": locale,
        "page_type": plan.get("page_type", ""),
        "title": plan.get("title", ""),
        "intent": plan.get("intent", ""),
        "brief": plan.get("brief", ""),
        "outline": "; ".join(plan.get("outline") or []),
        "links": links,
        "operator_notes": notes,
    }


def page_request(run: GenerationRun, page: GeneratedPage, *, notes: str = "") -> Request | None:

    snap = run.snapshot
    primary = snap["spec"]["primary_locale"]
    plan = next((p for p in run.blueprint().data["pages"] if p["id"] == page.logical_id), {})
    if page.locale == primary:
        version = run_prompt(run, "content")
        links = ", ".join(f"{q.title} ({q.path})" for q in run.pages.filter(locale=primary).exclude(pk=page.pk))
        values = {
            **page_values(snap, plan, page.locale, links, notes),
            "seo": brief(page),
            "length": length_text(page_words(page)),
        }
        ctx = {
            **plan,
            "locale": page.locale,
            "primary_locale": primary,
            "topic": snap["spec"]["topic"],
            "audience": snap["spec"]["audience"],
            "length": snap["spec"]["length"],
            "slug": page.slug,
            **fake_context(page),
        }
        return Request(
            kind="content",
            model=snap["model"],
            system=version.system,
            prompt=prompts.fill(version.template, values),
            schema=CONTENT_SCHEMA,
            max_tokens=settings.AIGEN_MAX_TOKENS,
            context=ctx,
        )
    source = run.pages.filter(logical_id=page.logical_id, locale=primary).select_related("current_revision").first()
    if source is None or source.current_revision is None:
        return None
    if layout.designed(source.current_revision.content):  # made in the Visual Editor: its texts, its layout kept
        return layout.request(run, page, source.current_revision)
    version = run_prompt(run, "translation")
    content = translation_source(source.current_revision.content)
    values = {
        **common_values(snap),
        "locale": page.locale,
        "source_locale": primary,
        "operator_notes": notes,
        "source": json.dumps(content, ensure_ascii=False),
        "seo": brief(page) if own_keywords(page) else "",
    }
    ctx = {
        **plan,
        "title": source.current_revision.content["title"],
        "locale": page.locale,
        "primary_locale": primary,
        "topic": snap["spec"]["topic"],
        "length": snap["spec"]["length"],
        "slug": source.slug,
        "media": content.get("media") or [],
        **fake_context(page),
    }
    return Request(
        kind="translation",
        model=snap["model"],
        system=version.system,
        prompt=prompts.fill(version.template, values),
        schema=TRANSLATION_SCHEMA,
        max_tokens=settings.AIGEN_MAX_TOKENS,
        context=ctx,
    )


def translation_source(content: dict) -> dict:
    """The source page as Claude sees it: its images are their alt texts and captions, nothing to change."""
    media = [{"alt": m.get("alt") or "", "caption": m.get("caption") or ""} for m in content.get("media") or []]
    return {**content, "media": media} if media else {k: v for k, v in content.items() if k != "media"}


def own_keywords(page: GeneratedPage) -> bool:
    """A translation follows an SEO brief only for its own keywords (the target market's): the site's terms are
    in the source language."""
    return PageSeo.objects.filter(page=page).exclude(keywords=[]).exists()


def with_source_media(source: dict, data: dict) -> dict:
    """A translation's answer with the source's images: each keeps its file and placement and takes the alt text
    and caption Claude localized (the source's own when Claude left one out)."""
    localized = data.get("media") if isinstance(data.get("media"), list) else []
    media = []
    for i, m in enumerate(source.get("media") or []):
        text = localized[i] if i < len(localized) and isinstance(localized[i], dict) else {}
        alt = str(text.get("alt") or "").strip() or m.get("alt", "")
        caption = (str(text.get("caption") or "").strip() or m["caption"]) if m.get("caption") else ""
        media.append({**m, "alt": alt, "caption": caption})
    out = {k: v for k, v in data.items() if k != "media"}
    return {**out, "media": media} if media else out


def page_key(run, page) -> str:
    return f"run{run.pk}:page{page.pk}:a{page.attempts}:r{page.revisions.count()}"
