"""Everything Claude returns is checked here before it is stored: blueprint, page content and design tokens.

The JSON schemas go to the API as structured-output formats (they carry no numeric/length constraints, which
the API does not support); the business rules - exact page counts, unique slugs, allowlisted tokens - are
enforced by the functions below.
"""

import re
import unicodedata

from apps.builder.look import SANS, SERIF
from apps.builder.sanitize import INLINE, clean
from apps.seo.keywords import MAX_SITE_KEYWORDS, normalize

from .models import MAX_PAGES, MIN_PAGES

BCP47 = re.compile(r"^[a-z]{2,3}(-[A-Z][a-z]{3})?(-(?:[A-Z]{2}|[0-9]{3}))?$")
HEX = re.compile(r"^#[0-9a-fA-F]{6}$")
ID = re.compile(r"^[a-z0-9][a-z0-9-]{0,99}$")
PAGE_TYPES = ("home", "category", "article", "about", "contact", "legal", "custom")
BLOCK_TYPES = ("heading", "paragraph", "list", "faq", "callout", "cta", "quote")
# Blocks a person builds in the Visual Editor, never in Claude's answer schema: an image of the site's library (its
# rights and alt text checked with the page's other images, apps.aigen.media.check_media), a button, a card, a
# divider (a line, or space), a table of plain text, tabs (a label and a text each, one shown at a time, no script),
# a link (inside the site or to another, its rel chosen), an icon of a fixed set with its words, a navigation (links
# to pages of the site). Each: its fields and the check of each.
IMAGE = "image"
_INTERNAL = re.compile(r"^/[a-z0-9/._-]*$")  # a page of this site, as a call to action's
_EXTERNAL = re.compile(r"^https://[a-z0-9.-]+\.[a-z]{2,}(?:[/?#][^\s\"'<>`]*)?$", re.I)  # another site, https only
RELS = ("", "nofollow", "sponsored", "ugc")


def _text(limit: int, *, required: bool = False):
    return lambda v: isinstance(v, str) and len(v) <= limit and (bool(v.strip()) or not required)


def _rows(v) -> bool:
    """A table: 1-50 rows of the same 1-12 cells, each a text."""
    if not (isinstance(v, list) and 0 < len(v) <= 50 and all(isinstance(r, list) and 0 < len(r) <= 12 for r in v)):
        return False
    return len({len(r) for r in v}) == 1 and all(isinstance(c, str) and len(c) <= 500 for r in v for c in r)


def _tabs(v) -> bool:
    """Tabs: 2-6, each a label (up to 60) and its text (paragraphs, up to 3000)."""
    return (isinstance(v, list) and 2 <= len(v) <= 6
            and all(isinstance(t, dict) and set(t) == {"label", "text"} and _text(60, required=True)(t["label"])
                    and _text(3000)(t["text"]) for t in v))  # fmt: skip


def _links(v) -> bool:
    """A navigation's links: 1-12, each a label (up to 80) and a page of this site."""
    return (isinstance(v, list) and 0 < len(v) <= 12
            and all(isinstance(x, dict) and set(x) == {"text", "href"} and _text(80, required=True)(x["text"])
                    and isinstance(x["href"], str) and bool(_INTERNAL.match(x["href"])) for x in v))  # fmt: skip


def _icon(v) -> bool:
    from apps.builder.icons import ICONS

    return v in ICONS


EDITOR_BLOCKS = {
    IMAGE: {"asset": lambda v: isinstance(v, int) and not isinstance(v, bool) and v > 0, "alt": _text(500),
            "caption": _text(500)},
    "button": {"text": _text(120, required=True), "href": lambda v: isinstance(v, str) and bool(_INTERNAL.match(v)),
               "variant": lambda v: v in ("primary", "secondary")},
    "card": {"heading": _text(200), "text": _text(1000), "href": lambda v: v == "" or (isinstance(v, str) and bool(
             _INTERNAL.match(v))), "link_text": _text(80)},
    "divider": {"line": lambda v: isinstance(v, bool)},
    "table": {"text": _text(300), "rows": _rows, "header": lambda v: isinstance(v, bool)},
    "tabs": {"tabs": _tabs},
    "link": {"text": _text(200, required=True), "href": lambda v: isinstance(v, str) and len(v) <= 500 and bool(
             _INTERNAL.match(v) or _EXTERNAL.match(v)), "rel": lambda v: v in RELS},
    "icon": {"icon": _icon, "text": _text(300), "size": lambda v: v in ("sm", "md", "lg")},
    "navigation": {"text": _text(100), "links": _links},
}  # fmt: skip
REQUIRED = {IMAGE: ("asset",), "button": ("text", "href"), "table": ("rows",), "tabs": ("tabs",),
            "link": ("text", "href"), "icon": ("icon",), "navigation": ("links",)}  # fmt: skip
# An FAQ the editor made collapsible (absent: open, as Claude writes it): every question a <details> that opens on its
# own ("all"), or one open at a time ("one": <details name>). No script: what is folded is in the page, for search too.
COLLAPSE = ("all", "one")


def editor_block_problems(b: dict) -> list[str]:
    """What is wrong with a block the editor builds: an unknown field, a value its check refuses, a missing one."""
    spec = EDITOR_BLOCKS[b["type"]]
    extra = set(b) - set(spec) - {"type", "id", "style", "component", "name"}
    out = [f"a {b['type']} has no {', '.join(sorted(extra))}"] if extra else []
    out += [f"{b['type']}: {k} is not valid" for k, check in spec.items() if k in b and not check(b[k])]
    out += [f"{b['type']}: needs its {k}" for k in REQUIRED.get(b["type"], ()) if k not in b]
    if b["type"] == "card" and not (b.get("heading") or b.get("text") or "").strip():
        out.append("card: a heading or a text")
    return out


CLAIM_BASIS = ("verified_fact", "general_knowledge", "needs_source")
MAX_BLOCKS = 80
MAX_TEXT = 6000

# Paths the build or the server owns, plus every locale prefix: a page can never take them.
RESERVED_SLUGS = {
    "assets",
    "media",
    "css",
    "static",
    "theme",
    "img",
    "images",
    "api",
    "preview",
    "admin",
    "404",
    "sitemap.xml",
    "robots.txt",
    "favicon.svg",
    "icon.svg",
    "styles.css",
    "index",
    "feed",
}

# Ukrainian national transliteration (KMU 2010), Russian basic; everything else via NFKD → ASCII.
TRANSLIT = {
    "а": "a",
    "б": "b",
    "в": "v",
    "г": "h",
    "ґ": "g",
    "д": "d",
    "е": "e",
    "є": "ie",
    "ж": "zh",
    "з": "z",
    "и": "y",
    "і": "i",
    "ї": "i",
    "й": "i",
    "к": "k",
    "л": "l",
    "м": "m",
    "н": "n",
    "о": "o",
    "п": "p",
    "р": "r",
    "с": "s",
    "т": "t",
    "у": "u",
    "ф": "f",
    "х": "kh",
    "ц": "ts",
    "ч": "ch",
    "ш": "sh",
    "щ": "shch",
    "ь": "",
    "ю": "iu",
    "я": "ia",
    "ъ": "",
    "ы": "y",
    "э": "e",
    "ё": "io",
    "'": "",
    "’": "",
    "ʼ": "",
    # Latin letters NFKD does not decompose
    "ł": "l",
    "ø": "o",
    "æ": "ae",
    "œ": "oe",
    "ß": "ss",
    "đ": "d",
    "ð": "d",
    "þ": "th",
    "ı": "i",
}


def slugify(text: str, fallback: str = "page") -> str:
    """NFC → lowercase → transliterate → ASCII words joined by hyphens, at most 80 characters."""
    text = unicodedata.normalize("NFC", text or "").lower()
    text = "".join(TRANSLIT.get(ch, ch) for ch in text)
    text = unicodedata.normalize("NFKD", text).encode("ascii", "ignore").decode()
    slug = re.sub(r"[^a-z0-9]+", "-", text).strip("-")[:80].rstrip("-")
    return slug or fallback


def unique_slugs(wanted: list[tuple[str, str]], reserved: set[str]) -> dict[str, str]:
    """(key, wanted slug) in order → key: slug, unique and not reserved. Collisions get -2, -3… in order."""
    taken = set(reserved)
    out = {}
    for key, slug in wanted:
        base = slugify(slug, fallback=slugify(key))
        candidate, n = base, 2
        while candidate in taken:
            candidate, n = f"{base}-{n}", n + 1
        taken.add(candidate)
        out[key] = candidate
    return out


# --- spec ------------------------------------------------------------------------------------------------


def default_mix(pages: int, has_contacts: bool) -> dict[str, int]:
    """Home, about, privacy (and contacts when there are real ones); about one category per eight pages."""
    fixed = {"home": 1, "about": 1, "legal": 1, **({"contact": 1} if has_contacts else {})}
    rest = pages - sum(fixed.values())
    categories = max(1, round(pages / 8)) if rest >= 3 else 0
    return {**fixed, "category": categories, "article": rest - categories}


def validate_mix(mix: dict, pages: int) -> list[str]:
    errors = []
    unknown = set(mix) - set(PAGE_TYPES)
    if unknown:
        errors.append(f"Unknown page types: {', '.join(sorted(unknown))}")
    if any(not isinstance(v, int) or v < 0 for v in mix.values()):
        errors.append("Page counts must be whole numbers ≥ 0")
        return errors
    if mix.get("home", 0) != 1:
        errors.append("Exactly one home page")
    if mix.get("legal", 0) < 1:
        errors.append("At least one legal page (privacy policy)")
    if mix.get("about", 0) < 1:
        errors.append("At least one about page")
    if sum(mix.values()) != pages:
        errors.append(f"The page types add up to {sum(mix.values())}, not {pages}")
    if mix.get("category", 0) and not mix.get("article", 0):
        errors.append("Categories need articles")
    return errors


def validate_spec(spec) -> dict[str, str]:
    errors: dict[str, str] = {}
    if not (spec.topic or "").strip():
        errors["topic"] = "Enter the topic"
    if not (spec.brand_name or "").strip():
        errors["brand_name"] = "Enter the site or brand name"
    if not MIN_PAGES <= (spec.page_target or 0) <= MAX_PAGES:
        errors["page_target"] = f"Between {MIN_PAGES} and {MAX_PAGES} logical pages"
    bad = [loc for loc in [spec.primary_locale, *(spec.extra_locales or [])] if not BCP47.match(loc or "")]
    if bad:
        errors["extra_locales" if spec.primary_locale not in bad else "primary_locale"] = (
            f"Not a BCP 47 tag like uk-UA or en: {', '.join(map(str, bad))}"
        )
    if len(set(spec.extra_locales or [])) != len(spec.extra_locales or []) or spec.primary_locale in (
        spec.extra_locales or []
    ):
        errors["extra_locales"] = "A locale is listed twice"
    if len(spec.extra_locales or []) > 9:
        errors["extra_locales"] = "At most 10 locales per site"
    if spec.page_mix and "page_target" not in errors:
        problems = validate_mix(spec.page_mix, spec.page_target)
        if problems:
            errors["page_mix"] = "; ".join(problems)
    if spec.builder != "jinja":
        errors["builder"] = "Only the built-in builder is available yet (Astro/Hugo adapters: next stage)"
    for name in ("facts", "contacts"):
        value = getattr(spec, name)
        if (
            not isinstance(value, dict)
            or len(value) > 100
            or not all(
                isinstance(k, str) and isinstance(v, str) and len(k) <= 500 and len(v) <= 500 for k, v in value.items()
            )
        ):
            errors[name] = "Up to 100 lines of “label: value”"
    if len(spec.design_brief or "") > 2000:
        errors["design_brief"] = "At most 2000 characters"
    buttons = spec.header_buttons or []
    if (
        not isinstance(buttons, list)
        or len(buttons) > BUTTONS_MAX
        or not all(
            isinstance(b, dict)
            and 0 < len(str(b.get("label") or "").strip()) <= 40
            and BUTTON_HREF.match(str(b.get("href") or "").strip())
            for b in buttons
        )
    ):
        errors["header_buttons"] = f"Up to {BUTTONS_MAX} buttons, each with a text (up to 40) and a link https://…"
    if spec.keywords:
        try:
            items = spec.keywords if isinstance(spec.keywords, list) else None
            items = [{**k, "primary": False} if isinstance(k, dict) else k for k in items] if items else items
            spec.keywords = normalize(items, MAX_SITE_KEYWORDS)
            for k in spec.keywords:
                k.pop("primary")  # a site's list has no primary: each page gets its own in the plan
        except ValueError as exc:
            errors["keywords"] = str(exc).removeprefix("keywords: ")
    if spec.budget_cap_usd is not None and spec.budget_cap_usd <= 0:
        errors["budget_cap_usd"] = "The budget must be above zero"
    if not 0 <= (spec.quality_threshold or 0) <= 100:
        errors["quality_threshold"] = "0–100"
    return errors


# --- design tokens --------------------------------------------------------------------------------------

FONTS = {**{f"serif-{i + 1}": s for i, s in enumerate(SERIF)}, **{f"sans-{i + 1}": s for i, s in enumerate(SANS)}}
TOKENS = {
    "primary_color": ("color", None),
    "background_color": ("color", None),
    "accent_color": ("color", None),
    "font_heading": ("choice", sorted(FONTS)),
    "font_body": ("choice", sorted(FONTS)),
    "header": ("choice", ["split", "center", "stacked"]),
    "home_order": ("choice", ["cards-first", "latest-first"]),
    "hero_align": ("choice", ["center", "left"]),
    "card_style": ("choice", ["top", "left", "shadow", "outline", "flat"]),
    "footer": ("choice", ["center", "split"]),
    "footer_tone": ("choice", ["primary", "dark", "light"]),
    "radius": ("choice", [0, 2, 4, 6, 8, 10, 14]),
    "max_width": ("choice", list(range(820, 1201, 20))),
    "font_size": ("choice", [15, 16, 17, 18]),
    "line_height": ("choice", [1.5, 1.55, 1.6, 1.65, 1.7, 1.8]),
    "heading_weight": ("choice", [400, 600, 700]),
    # what a block's style in the Visual Editor refers to (apps.builder.blockstyle): its spacing scale's unit in px
    # (a step s1 … s8 is so many of it) and its shadows' depth
    "spacing": ("choice", [4, 6, 8]),
    "shadow": ("choice", ["soft", "medium", "strong"]),
}
MIN_CONTRAST = 4.5  # WCAG AA for body text


def _luminance(hex_color: str) -> float:
    def channel(c: int) -> float:
        c = c / 255
        return c / 12.92 if c <= 0.03928 else ((c + 0.055) / 1.055) ** 2.4

    r, g, b = (int(hex_color[i : i + 2], 16) for i in (1, 3, 5))
    return 0.2126 * channel(r) + 0.7152 * channel(g) + 0.0722 * channel(b)


def contrast(a: str, b: str) -> float:
    la, lb = sorted((_luminance(a), _luminance(b)), reverse=True)
    return (la + 0.05) / (lb + 0.05)


def validate_tokens(tokens: dict) -> list[str]:
    """Only allowlisted names and values. Anything else - CSS, JS, URLs, unknown keys - is refused."""
    if not isinstance(tokens, dict):
        return ["Design tokens must be an object"]
    errors = []
    for name, value in tokens.items():
        if name not in TOKENS:
            errors.append(f"{name}: not an allowed design token")
            continue
        kind, allowed = TOKENS[name]
        if kind == "color" and not (isinstance(value, str) and HEX.match(value)):
            errors.append(f"{name}: a colour #rrggbb")
        elif kind == "choice" and value not in allowed:
            errors.append(f"{name}: one of {', '.join(map(str, allowed))}")
    if not errors and "background_color" in tokens:
        for fg in ("primary_color",):
            if fg in tokens and contrast(tokens[fg], tokens["background_color"]) < MIN_CONTRAST:
                errors.append(f"{fg} on background_color: contrast below {MIN_CONTRAST}:1")
    return errors


def tokens_schema() -> dict:
    props = {}
    for name, (kind, allowed) in TOKENS.items():
        if kind == "color":
            props[name] = {"type": "string", "description": "#rrggbb"}
        else:
            props[name] = {"enum": allowed}
    return {"type": "object", "properties": props, "required": list(TOKENS), "additionalProperties": False}


# --- the design: tokens + Claude's own CSS + header buttons -------------------------------------------------

CSS_MAX = 20000
# CSS that could load or run anything: imports, url() (the only way CSS fetches), IE expressions, markup.
CSS_FORBIDDEN = re.compile(r"@import|@charset|url\s*\(|expression\s*\(|javascript:|behaviou?r\s*:|-moz-binding|<", re.I)
BUTTONS_MAX = 3
BUTTON_VARIANTS = ("primary", "secondary")
BUTTON_HREF = re.compile(r"^(#|/[A-Za-z0-9/._~%-]*|https?://[^\s\"'<>`]+)$")
DESIGN_EXTRAS = ("custom_css", "header_buttons")


# the Visual Editor's tokens: what its blocks' styles refer to, set in its design (by hand or by its assistant); the
# AI Generator's design is never asked for them, a new site starts with its Look's own
EDITOR_TOKENS = ("spacing", "shadow")


def design_schema() -> dict:
    schema = tokens_schema()
    schema["required"] = [k for k in schema["required"] if k not in EDITOR_TOKENS]
    schema["properties"] = {
        **{k: v for k, v in schema["properties"].items() if k not in EDITOR_TOKENS},
        "custom_css": {"type": "string", "description": "CSS appended after the theme; empty when not needed"},
        "header_buttons": {
            "type": "array",
            "items": {
                "type": "object",
                "properties": {
                    "label": {"type": "string"},
                    "href": {"type": "string", "description": "https://… the operator gave, a /path/, or #"},
                    "variant": {"enum": list(BUTTON_VARIANTS)},
                },
                "required": ["label", "href", "variant"],
                "additionalProperties": False,
            },
        },
        "not_done": {"type": "array", "items": {"type": "string"}},
    }
    schema["required"] = [*schema["required"], *DESIGN_EXTRAS, "not_done"]
    return schema


def validate_design(data: dict) -> tuple[dict, list[str], list[str]]:
    """(design, problems, not_done): each part that fails its check is dropped and the rest is kept, so a bad
    colour does not cost the buttons."""
    if not isinstance(data, dict):
        return {}, ["The design must be an object"], []
    tokens = {k: v for k, v in data.items() if k in TOKENS}
    problems = validate_tokens(tokens)
    design = {} if problems else tokens
    css = data.get("custom_css") or ""
    if not isinstance(css, str):
        problems.append("custom_css: text")
    elif len(css) > CSS_MAX:
        problems.append(f"custom_css: over {CSS_MAX} characters")
    elif CSS_FORBIDDEN.search(css):
        problems.append(f"custom_css: {CSS_FORBIDDEN.search(css).group(0)} is not allowed")
    elif css.count("{") != css.count("}"):
        problems.append("custom_css: unbalanced braces")
    elif css.strip():
        design["custom_css"] = css.strip()
    buttons = []
    for b in (data.get("header_buttons") or [])[:BUTTONS_MAX]:
        label, href = str(b.get("label") or "").strip(), str(b.get("href") or "").strip()
        if not label or len(label) > 40 or not BUTTON_HREF.match(href):
            problems.append(f"header button {label[:40]!r}: a label up to 40 characters, a link https://, /path/ or #")
            continue
        variant = b.get("variant") if b.get("variant") in BUTTON_VARIANTS else "primary"
        buttons.append({"label": label, "href": href, "variant": variant})
    if buttons:
        design["header_buttons"] = buttons
    not_done = [str(x)[:300] for x in data.get("not_done") or [] if str(x).strip()][:10]
    return design, problems, not_done


# --- blueprint ------------------------------------------------------------------------------------------

BLUEPRINT_SCHEMA = {
    "type": "object",
    "properties": {
        "tagline": {"type": "string"},
        "description": {"type": "string"},
        "categories": {
            "type": "array",
            "items": {
                "type": "object",
                "properties": {
                    "id": {"type": "string"},
                    "title": {"type": "string"},
                    "slug": {"type": "string"},
                    "description": {"type": "string"},
                },
                "required": ["id", "title", "slug", "description"],
                "additionalProperties": False,
            },
        },
        "pages": {
            "type": "array",
            "items": {
                "type": "object",
                "properties": {
                    "id": {"type": "string"},
                    "page_type": {"enum": list(PAGE_TYPES)},
                    "category_id": {
                        "type": "string",
                        "description": "Category id for articles and category pages, else empty",
                    },
                    "title": {"type": "string"},
                    "slug": {"type": "string"},
                    "intent": {"type": "string"},
                    "brief": {"type": "string"},
                    "outline": {"type": "array", "items": {"type": "string"}},
                    "meta_description": {"type": "string"},
                    "keywords": {
                        "type": "array",
                        "items": {"type": "string"},
                        "description": "Keywords from the operator's list this page targets; the first is primary",
                    },
                },
                "required": [
                    "id",
                    "page_type",
                    "category_id",
                    "title",
                    "slug",
                    "intent",
                    "brief",
                    "outline",
                    "meta_description",
                    "keywords",
                ],
                "additionalProperties": False,
            },
        },
        "navigation": {"type": "array", "items": {"type": "string"}, "description": "Page ids for the main menu"},
    },
    "required": ["tagline", "description", "categories", "pages", "navigation"],
    "additionalProperties": False,
}


class BlueprintInvalid(Exception):
    def __init__(self, problems: list[str]):
        super().__init__("; ".join(problems))
        self.problems = problems


def assign_keywords(items: list[dict], pool: list[dict]) -> list[str]:
    """Each page's keywords as the operator wrote them (unknown ones dropped); a primary keyword (the first) on
    one page only, since two pages for one query compete with each other. → problems."""
    known = {k["keyword"].lower(): k["keyword"] for k in pool}
    owner, problems = {}, []
    for p in items:
        wanted = p.get("keywords") if isinstance(p.get("keywords"), list) else []
        found = [known[str(k).strip().lower()] for k in wanted if str(k).strip().lower() in known]
        p["keywords"] = list(dict.fromkeys(found))
        if p["keywords"]:
            primary = p["keywords"][0].lower()
            if primary in owner:
                problems.append(
                    f"Pages {owner[primary]} and {p.get('id')} both target “{p['keywords'][0]}”: "
                    "one page per primary keyword"
                )
            owner.setdefault(primary, p.get("id"))
    return problems


def check_blueprint(data: dict, *, pages: int, mix: dict[str, int], keywords: list[dict] | None = None) -> dict:
    """Business rules on top of the schema. Returns the blueprint with normalised, unique slugs (from the primary
    keyword when a page has one)."""
    problems = []
    items = data.get("pages") or []
    cats = data.get("categories") or []
    if len(items) != pages:
        problems.append(f"Expected exactly {pages} pages, got {len(items)}")
    ids = [p.get("id", "") for p in items]
    if len(set(ids)) != len(ids):
        problems.append("Page ids repeat")
    for pid in ids:
        if not ID.match(pid or ""):
            problems.append(f"Page id {pid!r}: lowercase letters, digits and hyphens")
    counts = {t: sum(1 for p in items if p.get("page_type") == t) for t in PAGE_TYPES}
    for page_type, wanted in mix.items():
        if counts.get(page_type, 0) != wanted:
            problems.append(f"Expected {wanted} {page_type} page(s), got {counts.get(page_type, 0)}")
    cat_ids = [c.get("id", "") for c in cats]
    if len(set(cat_ids)) != len(cat_ids):
        problems.append("Category ids repeat")
    category_pages = [p for p in items if p.get("page_type") == "category"]
    if sorted(p.get("category_id") for p in category_pages) != sorted(cat_ids):
        problems.append("Every category needs exactly one category page, and every category page a category")
    for p in items:
        if p.get("page_type") == "article" and cat_ids and p.get("category_id") not in cat_ids:
            problems.append(f"Article {p.get('id')}: unknown category {p.get('category_id')!r}")
        if not (p.get("title") or "").strip():
            problems.append(f"Page {p.get('id')}: empty title")
    for nav_id in data.get("navigation") or []:
        if nav_id not in ids:
            problems.append(f"Navigation names an unknown page {nav_id!r}")
    problems += assign_keywords(items, keywords or [])
    if problems:
        raise BlueprintInvalid(problems)
    slugs = unique_slugs(
        [(p["id"], (p["keywords"] or [None])[0] or p["slug"] or p["title"]) for p in items if p["page_type"] != "home"],
        RESERVED_SLUGS,
    )
    for p in items:
        p["slug"] = "" if p["page_type"] == "home" else slugs[p["id"]]
    return data


# --- page content ---------------------------------------------------------------------------------------

CONTENT_SCHEMA = {
    "type": "object",
    "properties": {
        "title": {"type": "string"},
        "summary": {"type": "string"},
        "meta_description": {"type": "string"},
        "slug": {"type": "string", "description": "URL slug in this page's language (Latin letters)"},
        "blocks": {
            "type": "array",
            "items": {
                "type": "object",
                "properties": {
                    "type": {"enum": list(BLOCK_TYPES)},
                    "text": {"type": "string"},
                    "level": {"type": "integer", "description": "Heading level 2, 3 or 4; 0 for other blocks"},
                    "items": {"type": "array", "items": {"type": "string"}},
                    "qa": {
                        "type": "array",
                        "items": {
                            "type": "object",
                            "properties": {"q": {"type": "string"}, "a": {"type": "string"}},
                            "required": ["q", "a"],
                            "additionalProperties": False,
                        },
                    },
                    "href": {"type": "string", "description": "cta only: an internal path like /about/, else empty"},
                },
                "required": ["type", "text", "level", "items", "qa", "href"],
                "additionalProperties": False,
            },
        },
        "claims": {
            "type": "array",
            "description": "Every factual statement about the brand, a product, health or numbers",
            "items": {
                "type": "object",
                "properties": {"claim": {"type": "string"}, "basis": {"enum": list(CLAIM_BASIS)}},
                "required": ["claim", "basis"],
                "additionalProperties": False,
            },
        },
    },
    "required": ["title", "summary", "meta_description", "slug", "blocks", "claims"],
    "additionalProperties": False,
}


# A translation also localizes the page's images: their alt texts and captions, in the source's order (the images
# themselves are the source's, copied over by the pipeline).
TRANSLATION_SCHEMA = {
    **CONTENT_SCHEMA,
    "properties": {
        **CONTENT_SCHEMA["properties"],
        "media": {
            "type": "array",
            "description": "One item per image of the source, in its order",
            "items": {
                "type": "object",
                "properties": {"alt": {"type": "string"}, "caption": {"type": "string"}},
                "required": ["alt", "caption"],
                "additionalProperties": False,
            },
        },
    },
    "required": [*CONTENT_SCHEMA["required"], "media"],
}


def check_content(data: dict) -> list[str]:
    """Shape errors that make content unusable (QA judges the rest)."""
    problems = []
    media = data.get("media", [])
    if (
        not isinstance(media, list)
        or len(media) > 20
        or not all(
            isinstance(m, dict)
            and isinstance(m.get("asset"), int)
            and set(m) <= {"asset", "placement", "alt", "caption"}
            for m in media
        )
    ):
        problems.append("media: up to 20 items of {asset, placement, alt, caption}")
    if not (data.get("title") or "").strip():
        problems.append("Empty title")
    from apps.builder.blockstyle import CONTAINER, walk

    blocks = data.get("blocks") or []
    if not blocks:
        problems.append("No content blocks")
    every = list(walk(blocks))
    if len(every) > MAX_BLOCKS:
        problems.append(f"More than {MAX_BLOCKS} blocks")
    for i, b in enumerate(blocks):  # a section (the Visual Editor's container) holds blocks, never a section
        if b.get("type") == CONTAINER:
            children = b.get("children")
            if not isinstance(children, list) or not all(isinstance(c, dict) for c in children):
                problems.append(f"Block {i + 1}: a section's children are blocks")
            elif any(c.get("type") == CONTAINER for c in children):
                problems.append(f"Block {i + 1}: a section inside a section")
            if set(b) - {"type", "id", "style", "children", "component", "name"}:
                problems.append(f"Block {i + 1}: a section has only its children, id, style and component")
            elif "component" in b and any("component" in c for c in children):
                problems.append(f"Block {i + 1}: a component's section holds no other component")
    for i, b in enumerate(every):
        if b.get("type") == CONTAINER:
            problems += [f"Block {i + 1}: {p}" for p in _visual_problems(b)]
            continue
        if b.get("type") in EDITOR_BLOCKS:
            problems += [f"Block {i + 1}: {p}" for p in editor_block_problems(b) + _visual_problems(b)]
            continue
        if b.get("type") not in BLOCK_TYPES:
            problems.append(f"Block {i + 1}: unknown type {b.get('type')!r}")
        if len(b.get("text") or "") > MAX_TEXT:
            problems.append(f"Block {i + 1}: text longer than {MAX_TEXT}")
        if b.get("type") == "heading" and b.get("level") not in (2, 3, 4):
            b["level"] = 2
        if b.get("type") == "cta" and not re.match(r"^/[a-z0-9/._-]*$", b.get("href") or ""):
            problems.append(f"Block {i + 1}: a call to action may only link inside the site")
        if "collapse" in b and (b.get("type") != "faq" or b["collapse"] not in COLLAPSE):
            problems.append(f"Block {i + 1}: collapse is an FAQ's, {' or '.join(COLLAPSE)}")
        problems += [f"Block {i + 1}: {p}" for p in _formatting_problems(b)]
        problems += [f"Block {i + 1}: {p}" for p in _visual_problems(b)]
    ids = [b["id"] for b in every if isinstance(b.get("id"), str)]
    if len(ids) != len(set(ids)):
        problems.append("Two blocks have the same id")
    return problems


def _visual_problems(b: dict) -> list[str]:
    """What the Visual Editor keeps on a block: its id, its style and the component it is an instance of, checked as
    the builder will write them."""
    from apps.builder import blockstyle

    out = []
    if "id" in b and not (isinstance(b["id"], str) and blockstyle.ID.match(b["id"])):
        out.append("id: b followed by 6 to 12 lowercase letters or digits")
    if "style" in b:
        if "id" not in b:
            out.append("a styled block needs its id")
        out += blockstyle.check(b["style"], layout=b.get("type") == blockstyle.CONTAINER)
    if "component" in b:
        out += blockstyle.check_instance(b["component"])
    if "name" in b:
        out += blockstyle.check_name(b["name"])
    return out


def _formatting_problems(b: dict) -> list[str]:
    """Inline formatting an editor saved next to the plain text: bold, italic and links only, as cleaned."""
    rich = [b.get("html")] + list(b.get("items_html") or []) + [qa.get("a_html") for qa in b.get("qa") or []]
    if b.get("items_html") is not None and len(b["items_html"]) != len(b.get("items") or []):
        return ["formatting for a different number of list items"]
    if "ordered" in b and not isinstance(b["ordered"], bool):
        return ["ordered is true or false"]
    for value in rich:
        if value is None or value == "":
            continue
        if not isinstance(value, str) or len(value) > 2 * MAX_TEXT:
            return ["formatting is text, at most twice the text's length"]
        if clean(value, INLINE) != value:
            return ["formatting other than bold, italic and links"]
    return []
