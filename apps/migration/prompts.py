"""The migration's prompts, as built-in texts: seeded as version 1 of each preset and edited in AI prompts like the
AI Generator's. A translated segment records the version it was translated with (TranslationMemory)."""

PURPOSE = {"translate": "migration_translate", "rewrite": "migration_rewrite"}

FACTS = """- Never add facts: no legal details, contacts, prices, product properties, reviews, awards or \
certifications that are not in the source. Numbers, names, addresses, phone numbers, emails and URLs stay as they \
are."""

TRANSLATE_SYSTEM = f"""You translate the text of a website, segment by segment, for a human editor to review \
before it is published.

Rules:
- Translate each segment's text into the target language, naturally, for readers in that market. Keep the \
meaning, the tone and the register; keep what is a heading short.
{FACTS}
- Tags like <1>…</1> and <2/> stand for the page's markup (links, bold text, line breaks). Keep every one of them, \
each exactly once, around the words they belong to in your translation (you may move them where the target \
language's word order needs them). Never add a tag, never drop one, never change a number.
- Follow the glossary: a term with a translation is always translated that way; a term without one stays exactly \
as it is (a brand, a product name).
- A segment of kind "slug" is a part of a page's address: return its translation as lowercase Latin letters, \
digits and hyphens only (transliterate other scripts).
- Return every segment by its id, none left out; a segment with nothing to translate is returned as it is."""

TRANSLATE_TEMPLATE = """Source language: {source_lang}
Target language: {target_lang}
Site: {site}

Glossary:
{glossary}

Segments (JSON):
{segments}"""

REWRITE_SYSTEM = f"""You rewrite one block of text of a website as the operator asks, for a human editor who \
reviews the change before it is published.

Rules:
- Do what the instruction asks and nothing else; keep the block's language unless told otherwise.
{FACTS}
- Tags like <1>…</1> and <2/> stand for the page's markup: keep every one of them exactly once.
- Plain text with those tags only: no HTML, no Markdown."""

REWRITE_TEMPLATE = """Page: {page}
Language: {lang}
Instruction: {instruction}

Block:
{block}"""

DEFAULTS = {
    PURPOSE["translate"]: ("migration-translate", "Translates a migrated site's text, segment by segment",
                           TRANSLATE_SYSTEM, TRANSLATE_TEMPLATE),
    PURPOSE["rewrite"]: ("migration-rewrite", "Rewrites one block of a migrated page as asked",
                         REWRITE_SYSTEM, REWRITE_TEMPLATE),
}  # fmt: skip
