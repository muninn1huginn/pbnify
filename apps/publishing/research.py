"""Topics for a site's articles, cheaply: what people search for around a seed, from one Google results page
(related searches and People also ask, DataForSEO: about $0.002, cached for days) or, without DataForSEO, from
Claude. Optionally the phrases' search volumes (one call for all of them) put the most searched first.

Each research explores the next seed, so the ideas widen over the months instead of circling one query, without
drifting off the site's topic:
- the seeds are the plan's own (else the site's topic and subtopics), then the related searches found for them,
  one step out and no further (MAX_DEPTH): never a phrase found for a phrase found;
- a suggestion from Google is kept only when it shares a word with its cluster (the plan's seed it grew from) or
  the site's topic, and only when it is not what a page of the site or another idea is about already
  (SIMILAR: most of their words the same), so two posts never compete for one search.
Every idea keeps its cluster: the posts of one cluster link each other (pipeline, render.related).
"""

from decimal import Decimal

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
MAX_DEPTH = 1  # a found phrase is explored once; what is found for it is not
SIMILAR = 0.6  # shared words over all their words: at or above it, two phrases are about one thing


class NotConfigured(ValueError):
    """The plan cannot be carried out as it is set: an admin has to change it (not a failure of a post)."""


# A locale with no region ("en"): the country most of its searchers are in
LANGUAGE_COUNTRY = {"en": "US", "uk": "UA", "pl": "PL", "de": "DE", "fr": "FR", "es": "ES", "it": "IT", "pt": "BR",
                    "nl": "NL", "cs": "CZ", "sk": "SK", "ro": "RO", "hu": "HU", "tr": "TR", "sv": "SE", "da": "DK",
                    "fi": "FI", "no": "NO", "nb": "NO", "el": "GR", "bg": "BG", "hr": "HR", "lt": "LT", "lv": "LV",
                    "et": "EE", "ja": "JP", "ko": "KR"}  # fmt: skip


def location(plan: PublishingPlan, country: str | None = None) -> tuple[int, str]:
    """Google's location code and language for the site's results: the plan's country, the AI site's, the
    locale's region, else the country of the locale's language. NotConfigured when none is one Google has."""
    locale = site_locale(plan.site)
    lang = lang_of(locale)
    spec = getattr(plan.site, "ai_spec", None)
    candidates = [plan.country if country is None else country, *(spec.countries if spec else []),
                  locale.split("-")[-1] if "-" in locale else "", LANGUAGE_COUNTRY.get(lang, "")]  # fmt: skip
    codes = dataforseo.countries()
    found = next((c.upper() for c in candidates if c and c.upper() in codes), None)
    if found is None:
        raise NotConfigured(f"Set the plan's country (the site's language “{lang}” names none): Google's results "
                            "depend on it")  # fmt: skip
    return codes[found], lang


def own_seeds(plan: PublishingPlan) -> list[str]:
    spec = getattr(plan.site, "ai_spec", None)
    own = [s for s in plan.seeds if s.strip()] or [site_topic(plan.site), *(spec.subtopics if spec else [])]
    return [s for s in own if s] or [plan.site.domain.name.split(".")[0]]


def seeds(plan: PublishingPlan) -> list[tuple[str, str, int]]:
    """(seed, its cluster, its depth): the plan's own, then the related searches found for them."""
    own = [(s, s, 0) for s in own_seeds(plan)]
    found = plan.ideas.filter(source=TopicIdea.Source.RELATED, rejected="", depth__lt=MAX_DEPTH).order_by("created_at")
    return own + [(i.phrase, i.cluster or i.seed, i.depth + 1) for i in found]


def similar(a: set[str], b: set[str]) -> bool:
    return bool(a and b) and len(a & b) / len(a | b) >= SIMILAR


def _covered(key: set[str], covered: list[set[str]]) -> bool:
    """The idea is what a title or another idea is about already: all its stems in one, or most of them shared."""
    return any(key <= other or similar(key, other) for other in covered)


def _on_topic(key: set[str], topic: set[str]) -> bool:
    return bool(key & topic)


def add_ideas(plan: PublishingPlan, phrases: list[tuple[str, str]], *, seed: str, titles: list[str],
              cluster: str = "", depth: int = 0, questions: list[str] = ()) -> list[TopicIdea]:  # fmt: skip
    """New ideas from (phrase, source): not too short or long, on topic (a related search), not what the site or
    another idea covers."""
    lang = lang_of(site_locale(plan.site))

    def stems(text: str) -> set[str]:
        return {w for w in phrase_key(text, lang).split() if len(w) > 2}

    covered = [stems(t) for t in titles] + [set(k.split()) for k in plan.ideas.values_list("key", flat=True)]
    topic = stems(cluster or seed) | stems(site_topic(plan.site))
    added = []
    for phrase, source in phrases:
        phrase = " ".join(phrase.split()).strip(" ?.!")[:200]
        key = phrase_key(phrase, lang)
        words = {w for w in key.split() if len(w) > 2}
        if not MIN_WORDS <= len(key.split()) <= MAX_WORDS or _covered(words, covered):
            continue
        if source == TopicIdea.Source.RELATED and not _on_topic(words, topic):
            continue  # a related search can wander off; Google's questions answer the seed itself
        try:
            with transaction.atomic():
                added.append(TopicIdea.objects.create(
                    plan=plan, phrase=phrase, key=key[:200], source=source, seed=seed[:200],
                    cluster=(cluster or seed)[:200], depth=depth, questions=list(questions)[:8]))  # fmt: skip
        except IntegrityError:
            continue  # the same idea, found before
        covered.append(words)
    return added


def research(plan: PublishingPlan, titles: list[str], *, key: str) -> Decimal:
    """New ideas for the plan; returns what they cost. Names the articles section on the first one."""
    from .writing import ask_ideas

    all_seeds = seeds(plan)
    seed, cluster, depth = all_seeds[plan.seed_cursor % len(all_seeds)]
    plan.seed_cursor += 1
    PublishingPlan.objects.filter(pk=plan.pk).update(seed_cursor=plan.seed_cursor)
    cost = Decimal(0)
    if plan.research == PublishingPlan.Research.NONE or not plan.hub_title:
        data, spent = ask_ideas(plan, seed, titles, key=f"{key}:ideas")
        cost += spent
        add_ideas(plan, [(t, TopicIdea.Source.CLAUDE) for t in data["topics"]], seed=seed, titles=titles,
                  cluster=cluster, depth=MAX_DEPTH)  # fmt: skip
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
    added = add_ideas(plan, found, seed=seed, titles=titles, cluster=cluster, depth=depth, questions=row.questions)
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
