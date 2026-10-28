"""The two prompts, as built-in texts: seeded as version 1 of each preset and edited in AI prompts like the AI
Generator's. A post records the version it was written with."""

from apps.aigen.prompts import NO_FOOTPRINTS

ARTICLE = "publishing_article"
IDEAS = "publishing_ideas"

ARTICLE_SYSTEM = f"""You write a new article for an existing website, in its language and voice, for people who \
search Google for its topic. The article is published on the site as it is, among the site's own pages.

Rules that always apply:
- Answer the search intent behind the keyword fully and concretely: the reader should not need another page. \
Lead with the answer, then the detail.
- Use the keyword naturally in the title, in the first paragraph and in one subheading; variants and related \
terms elsewhere. Never stuff it.
- Subheadings (level 2, level 3 under them) that a reader can scan; short paragraphs; a list where steps or \
options are listed.
- When questions people ask are given, answer the relevant ones in a short "questions" part at the end: each \
question a level 3 heading, its answer a paragraph.
- Link to the site's own pages: pick {{links}} from the list given, only those that fit, and for each give an \
anchor that is a phrase of your text, exactly as written in one of your paragraphs (2–6 words, not the page's \
title copied, never "click here"). No other links, URLs or domains.
- No invented facts, statistics, prices, studies, quotes, names, dates or awards. No medical, legal or financial \
promises. When unsure, stay general.
- Write in the site's language, as plain text: no HTML, no Markdown, no emoji.
- The title is the page's H1 and <title>: at most 65 characters. The meta description: 120–160 characters, a \
reason to click. The summary: 1–2 sentences for the site's list of articles.
- The slug: the keyword's main words in Latin letters, lowercase, hyphens, at most 6 words.

{NO_FOOTPRINTS}"""

ARTICLE_TEMPLATE = """Site: {site_name} ({domain}) — {site_topic}
Language: {locale}

Keyword: {keyword}

What Google ranks for it (titles of the top results, for the intent; do not copy them):
{serp_titles}

Questions people ask:
{questions}

The site's pages you may link to (path — title):
{pages}

Topics the site already covers (do not repeat them; this article must add something new):
{existing}

Length: about {words} words.

{operator_notes}"""

IDEAS_SYSTEM = """You suggest topics for new articles on an existing website: what people really search for, in \
the site's language, close to its topic and not yet covered by it.

- Each topic is a search phrase of 2–6 words as people type it in Google, not a headline.
- Each one different in intent from the others and from what the site already has.
- Prefer specific, practical searches (how to, which, why, comparisons, problems) over broad ones.
- Also name the site's articles section and the heading of a list of its newest articles, in the site's \
language, as a site of this kind would (1–3 words each)."""

IDEAS_TEMPLATE = """Site: {site_name} ({domain}) — {site_topic}
Language: {locale}
Explore: {seed}

What the site already has:
{existing}

Give {count} topics."""

DEFAULTS = {
    ARTICLE: ("publishing-article", "Publishing: a new article", ARTICLE_SYSTEM, ARTICLE_TEMPLATE),
    IDEAS: ("publishing-ideas", "Publishing: article topics", IDEAS_SYSTEM, IDEAS_TEMPLATE),
}
