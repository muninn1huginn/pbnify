"""Topics for a site's articles, cheaply: what people search for around a seed, from one Google results page
(related searches and People also ask, DataForSEO: about $0.002, cached for days) or, without DataForSEO, from
Claude. Optionally the phrases' search volumes (one call for all of them) put the most searched first.

Each research explores the next seed (the plan's own, else the site's topic and subtopics, then phrases found
before), so the ideas widen over the months instead of circling one query.
"""

from decimal import Decimal

from django.core.exceptions import ValidationError
from django.db import IntegrityError, transaction
from django.db.models import F

from apps.costs import charges
from apps.linkplacement.donors import site_name, site_topic
from apps.linkplacement.writing import site_locale
from apps.seo import dataforseo
from apps.seo import services as seo
from apps.seo.text import lang_of, phrase_key

from .models import Post, PublishingPlan, TopicIdea

IDEAS_PER_CALL = 12
MIN_WORDS, MAX_WORDS = 2, 10


def location(plan: PublishingPlan) -> tuple[int, str]:
    """Google's location code and language for the site's results."""
    locale = site_locale(plan.site)
    spec = getattr(plan.site, "ai_spec", None)
    candidates = [plan.country, *(spec.countries if spec else []), locale.split("-")[-1] if "-" in locale else ""]
    codes = dataforseo.countries()
    country = next((c.upper() for c in candidates if c and c.upper() in codes), None)
    if country is None:
        raise ValidationError("Set the plan's country: Google's results depend on it")
    return codes[country], lang_of(locale)


def seeds(plan: PublishingPlan) -> list[str]:
    spec = getattr(plan.site, "ai_spec", None)
    own = [s for s in plan.seeds if s.strip()] or [site_topic(plan.site), *(spec.subtopics if spec else [])]
    found = list(plan.ideas.filter(source=TopicIdea.Source.RELATED, rejected="").values_list("phrase", flat=True))
    return [s for s in own if s] + found or [plan.site.domain.name.split(".")[0]]


def _covered(key: str, covered: list[set[str]]) -> bool:
    """The idea is what a page of the site is about already: all its stems in one title."""
    stems = set(key.split())
    return any(stems <= title for title in covered)


def add_ideas(plan: PublishingPlan, phrases: list[tuple[str, str]], *, seed: str, titles: list[str],
              questions: list[str] = ()) -> list[TopicIdea]:  # fmt: skip
    """New ideas from (phrase, source): not too short or long, not a repeat, not what the site covers."""
    lang = lang_of(site_locale(plan.site))
    covered = [set(phrase_key(t, lang).split()) for t in titles]
    added = []
    for phrase, source in phrases:
        phrase = " ".join(phrase.split()).strip(" ?.!")[:200]
        key = phrase_key(phrase, lang)
        if not MIN_WORDS <= len(key.split()) <= MAX_WORDS or _covered(key, covered):
            continue
        try:
            with transaction.atomic():
                added.append(TopicIdea.objects.create(plan=plan, phrase=phrase, key=key[:200], source=source,
                                                      seed=seed[:200], questions=list(questions)[:8]))  # fmt: skip
        except IntegrityError:
            continue  # the same idea, found before
    return added


def research(plan: PublishingPlan, titles: list[str], *, key: str) -> Decimal:
    """New ideas for the plan; returns what they cost. Names the articles section on the first one."""
    from .writing import ask_ideas

    all_seeds = seeds(plan)
    seed = all_seeds[plan.seed_cursor % len(all_seeds)]
    plan.seed_cursor += 1
    PublishingPlan.objects.filter(pk=plan.pk).update(seed_cursor=plan.seed_cursor)
    cost = Decimal(0)
    if plan.research == PublishingPlan.Research.NONE or not plan.hub_title:
        data, spent = ask_ideas(plan, seed, titles, key=f"{key}:ideas")
        cost += spent
        add_ideas(plan, [(t, TopicIdea.Source.CLAUDE) for t in data["topics"]], seed=seed, titles=titles)
        if not plan.hub_title:
            PublishingPlan.objects.filter(pk=plan.pk).update(
                hub_title=data["hub_title"].strip()[:80], latest_heading=data["latest_heading"].strip()[:80]
            )
            plan.refresh_from_db()
    if plan.research == PublishingPlan.Research.NONE:
        return cost
    location_code, language = location(plan)
    row, spent = seo.serp_of(seed, location_code, language, site=plan.site)
    cost += spent
    found = [(p, TopicIdea.Source.RELATED) for p in row.related]
    found += [(q, TopicIdea.Source.QUESTION) for q in row.questions]
    added = add_ideas(plan, found, seed=seed, titles=titles, questions=row.questions)
    if plan.research == PublishingPlan.Research.VOLUMES and added:
        cost += volumes(plan, added, location_code, language)
    return cost


def volumes(plan: PublishingPlan, ideas: list[TopicIdea], location_code: int, language: str) -> Decimal:
    seo.within_budget()
    found, cost = dataforseo.search_volume([i.phrase for i in ideas], location_code, language)
    charges.charge("dataforseo", "search_volume", cost, ref=charges.new_ref("dataforseo:volume"), site=plan.site,
                   keywords=len(ideas))  # fmt: skip
    for idea in ideas:
        volume = found.get(idea.phrase)
        if volume is not None:
            TopicIdea.objects.filter(pk=idea.pk).update(volume=volume)
    return cost


def next_idea(plan: PublishingPlan) -> TopicIdea | None:
    """The best idea no post has taken: the most searched (when known), else the oldest."""
    used = Post.objects.filter(plan=plan, idea__isnull=False).values("idea")
    return (plan.ideas.filter(rejected="").exclude(pk__in=used)
            .order_by(F("volume").desc(nulls_last=True), "created_at").first())  # fmt: skip


def context(plan: PublishingPlan) -> dict:
    return {"site_name": site_name(plan.site), "domain": plan.site.domain.name, "site_topic": site_topic(plan.site),
            "locale": site_locale(plan.site)}  # fmt: skip
