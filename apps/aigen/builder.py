"""SiteBuilder facade: one normalized input (pages + revisions + tokens) → a static artifact with a manifest.

Every engine takes the same input and returns the same kind of artifact, so a preview and a release are built
the same way and can be compared file by file: the release deployed is the one approved, byte for byte.
The built-in engine renders the ai-editorial templates with the site's Look (the theme's style.css is shared
with editorial-classic). Astro and Hugo adapters are declared but not available yet.

Nothing in the input is trusted as markup: blocks are typed data and every string is escaped here.
"""

import dataclasses
import hashlib
import html
import json
import random
import shutil
from dataclasses import dataclass, field
from datetime import date
from pathlib import Path

from django.conf import settings
from jinja2 import ChoiceLoader, Environment, FileSystemLoader, select_autoescape

from apps.builder import blockstyle, icons
from apps.builder.look import DEFAULT_COLORS, DEFAULT_FONTS, Look
from apps.builder.sanitize import INLINE, clean
from apps.builder.static_builder import MANIFEST, validate_build

from .validation import COLLAPSE, FONTS, IMAGE

TEMPLATES = ("ai-editorial", "editorial-classic")
# Header buttons are newer than the Look's class pools: their names come from their own pick, so adding them
# changed no existing site's classes.
BUTTON_POOLS = (["actions", "header-actions", "cta", "auth", "user-links"], ["btn", "button", "action", "cta-btn"])
# A collapsible FAQ and tabs (the Visual Editor's interactions, CSS only) have their own pick too.
INTERACTION_POOLS = (["faq-item", "qa", "toggle", "disclosure", "fold"], ["tabs", "tabset", "switcher", "panes"])
# An icon with its words and a navigation of links: their own pick again.
ELEMENT_POOLS = (["icon-line", "feature", "with-icon", "iconed", "point"], ["page-nav", "subnav", "links", "jump"])


class BuilderUnavailable(Exception):
    pass


@dataclass
class Artifact:
    path: Path
    files: dict[str, str] = field(default_factory=dict)  # relative path → sha256
    problems: list[str] = field(default_factory=list)


def locale_prefix(locale: str, primary: str) -> str:
    return "" if locale == primary else f"/{locale.lower()}"


def page_paths(pages: list[dict], primary: str) -> dict[tuple[str, str], str]:
    """(logical_id, locale) → URL path. Articles live under their category's slug in the same locale."""
    slug = {(p["logical_id"], p["locale"]): p["slug"] for p in pages}
    cat_page = {(p["category_id"], p["locale"]): p["logical_id"] for p in pages if p["page_type"] == "category"}
    out = {}
    for p in pages:
        prefix = locale_prefix(p["locale"], primary)
        if p["page_type"] == "home":
            out[(p["logical_id"], p["locale"])] = f"{prefix}/"
            continue
        parent = cat_page.get((p["category_id"], p["locale"])) if p["page_type"] == "article" else None
        if parent:
            out[(p["logical_id"], p["locale"])] = f"{prefix}/{slug[(parent, p['locale'])]}/{p['slug']}/"
        else:
            out[(p["logical_id"], p["locale"])] = f"{prefix}/{p['slug']}/"
    return out


def _inline(markup: str | None, plain: str | None) -> str:
    """A block's text: its inline formatting (bold, italic, links; cleaned again here) or the escaped plain text."""
    return clean(markup, INLINE) if markup else html.escape(plain or "")


def _classed_tag(markup: str, cls: str) -> str:
    """The element's opening tag with one more class."""
    tag = markup[: markup.index(">")]
    if ' class="' in tag:
        return markup.replace(' class="', f' class="{cls} ', 1)
    end = len(tag) - 1 if tag.endswith("/") else len(tag)
    return markup[:end] + f' class="{cls}"' + markup[end:]


def _classed(markup: str, cls: str) -> str:
    """Every top-level element of a piece of HTML with one more class (an FAQ item is a question and its answer);
    the bytes between them as they were."""
    from apps.cms.html import spans_of

    out, pos = [], 0
    for a, b in spans_of(markup):
        out += [markup[pos:a], _classed_tag(markup[a:b], cls)]
        pos = b
    return "".join(out) + markup[pos:]


def render_blocks(blocks: list[dict], look: Look, *, editor: bool = False, assets: dict | None = None) -> str:
    """The page's blocks as HTML. A block with its own style (apps.builder.blockstyle) gets its class on each of its
    elements. `editor`: each block in a wrapper the Visual Editor's canvas selects by (never on a site). `assets`:
    the images the page's image blocks show (release.media_files); an image block without its asset is nothing."""
    return "\n".join(_blocks(blocks, look, editor, assets or {}))


def _blocks(blocks: list[dict], look: Look, editor: bool, assets: dict) -> list[str]:
    out: list[str] = []
    for b in blocks:
        if b.get("type") == blockstyle.CONTAINER:
            parts = [_section(b, look, editor, assets)]
        else:
            parts = render_block(b, look, assets, editor=editor)
        parts = [p for p in parts if p]
        if blockstyle.styled(b) and not editor:
            cls = blockstyle.class_of(look.seed, b["id"])
            parts = [_classed(p, cls) for p in parts]
        if editor:
            e = html.escape
            parts = [f'<div data-ve="{e(str(b.get("id", "")))}" data-ve-type="{e(str(b.get("type", "")))}">'
                     + "\n".join(parts) + "</div>"]  # fmt: skip
        out += parts
    return out


def _section(b: dict, look: Look, editor: bool, assets: dict) -> str:
    """A section: its children, each in a cell of its layout (a child may be several elements: an FAQ). Empty, it is
    nothing on a site and a place to drop blocks on the canvas."""
    cells = [f"<div>{chr(10).join(_blocks([c], look, editor, assets))}</div>" if not editor else
             "\n".join(_blocks([c], look, editor, assets)) for c in b.get("children") or []]  # fmt: skip
    if not cells:
        return '<section><p data-ve-empty="">Empty section: add blocks to it</p></section>' if editor else ""
    return "<section>" + "\n".join(cells) + "</section>"


def render_block(b: dict, look: Look, assets: dict | None = None, *, editor: bool = False) -> list[str]:
    """One block as its elements (a block may be several: a list's lead, the questions of an FAQ). `editor`: for the
    canvas, which takes no clicks: a collapsible FAQ is shown open (its answers seen and selected there)."""
    c, out, e = look.cls, [], html.escape
    t, text = b.get("type"), _inline(b.get("html"), b.get("text"))
    if t == "heading":
        level = b.get("level") if b.get("level") in (3, 4) else 2
        out.append(f"<h{level}>{text}</h{level}>")
    elif t == "paragraph" and b.get("html"):
        out.append(f"<p>{text}</p>")
    elif t == "paragraph":
        out += [f"<p>{e(p)}</p>" for p in (b.get("text") or "").split("\n\n") if p.strip()]
    elif t == "list":
        if b.get("text"):
            out.append(f"<p>{e(b['text'])}</p>")
        items, rich = b.get("items") or [], b.get("items_html") or []
        tag = "ol" if b.get("ordered") else "ul"
        lis = "".join(f"<li>{_inline(rich[i] if i < len(rich) else '', item)}</li>" for i, item in enumerate(items))
        out.append(f"<{tag}>{lis}</{tag}>")
    elif t == "faq":
        if b.get("text"):
            out.append(f"<h2>{e(b['text'])}</h2>")
        if b.get("collapse") in COLLAPSE:  # each question a disclosure: its heading the summary, the answer inside
            fold, _ = interaction_classes(look.seed)
            group = blockstyle.class_of(look.seed, str(b.get("id") or "faq"))
            # on the canvas every one open, so without a name (a browser keeps one of a name open)
            attrs = f' class="{fold}"' + (" open" if editor else f' name="{group}"' if b["collapse"] == "one" else "")
            out += [f'<details{attrs}><summary><h3>{e(qa.get("q", ""))}</h3></summary>'
                    f"<p>{_inline(qa.get('a_html'), qa.get('a', ''))}</p></details>"
                    for qa in b.get("qa") or []]  # fmt: skip
        else:
            out += [f"<h3>{e(qa.get('q', ''))}</h3><p>{_inline(qa.get('a_html'), qa.get('a', ''))}</p>"
                    for qa in b.get("qa") or []]  # fmt: skip
    elif t == "callout":
        out.append(f'<p class="{c["lead"]}">{text}</p>')
    elif t == "quote":
        out.append(f"<blockquote><p>{text}</p></blockquote>")
    elif t == "cta" and b.get("href"):
        out.append(f'<p><a href="{e(b["href"])}">{text}</a></p>')
    elif t == IMAGE:
        asset = (assets or {}).get(b.get("asset")) or (assets or {}).get(str(b.get("asset")))
        if asset:
            out.append(figure(asset, b.get("alt") or "", b.get("caption") or "", column=look.max_width))
    elif t == "button" and b.get("href"):  # the site's own button classes, as its header's (button_css)
        actions, button = button_classes(look.seed)
        variant = "secondary" if b.get("variant") == "secondary" else "primary"
        out.append(f'<p class="{actions}"><a class="{button} {button}-{variant}" href="{e(b["href"])}">'
                   f"{e(b.get('text') or '')}</a></p>")  # fmt: skip
    elif t == "card":  # the site's card, as on its home page: a link when it leads somewhere
        inner = (f"<h3>{e(b['heading'])}</h3>" if b.get("heading") else "") + (
            f"<p>{e(b['text'])}</p>" if b.get("text") else "")  # fmt: skip
        if b.get("href"):
            more = f"<p><span>{e(b['link_text'])}</span></p>" if b.get("link_text") else ""
            out.append(f'<a class="{c["card"]}" href="{e(b["href"])}">{inner}{more}</a>')
        else:
            out.append(f'<div class="{c["card"]}">{inner}</div>')
    elif t == "divider":
        out.append("<hr>" if b.get("line", True) else '<div aria-hidden="true"></div>')
    elif t == "table" and b.get("rows"):
        rows = b["rows"]
        head, body = (rows[0], rows[1:]) if b.get("header") else (None, rows)
        thead = "<thead><tr>" + "".join(f"<th>{e(x)}</th>" for x in head) + "</tr></thead>" if head else ""
        tbody = "".join("<tr>" + "".join(f"<td>{e(x)}</td>" for x in r) + "</tr>" for r in body)
        caption = f"<caption>{e(b['text'])}</caption>" if b.get("text") else ""
        out.append(f"<table>{caption}{thead}<tbody>{tbody}</tbody></table>")
    elif t == "tabs" and b.get("tabs"):
        out.append(tabs_html(b, look.seed))
    elif t == "link" and b.get("href"):
        rel = f' rel="{e(b["rel"])}"' if b.get("rel") in ("nofollow", "sponsored", "ugc") else ""
        out.append(f'<p><a href="{e(b["href"])}"{rel}>{e(b.get("text") or "")}</a></p>')
    elif t == "icon" and (drawn := icons.svg(b.get("icon") or "", b.get("size") or "md")):
        cls, _ = element_classes(look.seed)
        words = f"<span>{e(b['text'])}</span>" if b.get("text") else ""
        out.append(f'<p class="{cls}">{drawn}{words}</p>')
    elif t == "navigation" and b.get("links"):
        _, cls = element_classes(look.seed)
        label = f' aria-label="{e(b["text"])}"' if b.get("text") else ""
        items = "".join(f'<li><a href="{e(x.get("href") or "")}">{e(x.get("text") or "")}</a></li>' for x in b["links"])
        out.append(f'<nav class="{cls}"{label}><ul>{items}</ul></nav>')
    return out


def tabs_html(b: dict, seed: str) -> str:
    """Tabs without a script: a radio button per tab (the native keyboard: arrows move between them), its label the
    tab, the panels after them, the checked one's shown by the site's CSS (interaction_css). Every panel's text is in
    the page."""
    e = html.escape
    _, cls = interaction_classes(seed)
    group = blockstyle.class_of(seed, str(b.get("id") or "tabs"))
    heads, panels = [], []
    for i, tab in enumerate(b["tabs"], 1):
        checked = " checked" if i == 1 else ""
        heads.append(f'<input type="radio" name="{group}" id="{group}-{i}"{checked}>'
                     f'<label for="{group}-{i}">{e(tab.get("label") or "")}</label>')  # fmt: skip
        paras = "".join(f"<p>{e(p)}</p>" for p in (tab.get("text") or "").split("\n\n") if p.strip())
        panels.append(f"<div>{paras}</div>")
    return f'<div class="{cls}">' + "".join(heads) + "".join(panels) + "</div>"


def figure(asset: dict, alt: str, caption: str, *, eager: bool = False, column: int = 0) -> str:
    """An image as the site shows one: alt and caption escaped, the credit when its licence asks for it. With its
    narrower copies (release.media_files) a srcset, the browser choosing by the width the page's column (`column`,
    px) gives it at most; the original is the widest."""
    e = html.escape
    caption = " ".join(x for x in (caption, asset["attribution"]) if x)
    srcset = ""
    if asset.get("variants") and column:
        widths = [f"{v['src']} {v['width']}w" for v in asset["variants"]] + [f"{asset['src']} {asset['width']}w"]
        srcset = f' srcset="{e(", ".join(widths))}" sizes="(max-width: {column}px) 100vw, {column}px"'
    return (f'<figure><img src="{e(asset["src"])}"{srcset} alt="{e(alt)}" width="{asset["width"]}" '
            f'height="{asset["height"]}" loading="{"eager" if eager else "lazy"}">'
            + (f"<figcaption>{e(caption)}</figcaption>" if caption else "") + "</figure>")  # fmt: skip


def render_media(content: dict, assets: dict, placement: str, column: int = 0) -> str:
    """Figures for the page's images in this placement (hero: before its text; inline: after it)."""
    out = []
    for m in content.get("media") or []:
        asset = assets.get(m.get("asset")) or assets.get(str(m.get("asset")))
        if asset and m.get("placement") == placement:
            out.append(figure(asset, m.get("alt") or "", m.get("caption") or "", eager=placement == "hero",
                              column=column))  # fmt: skip
    return "\n".join(out)


def json_ld(p: dict, view: dict, base_url: str, brand_name: str, home, category, paths) -> str:
    """Schema.org from what the page itself says - its title, its place in the site, its FAQ - nothing invented:
    no ratings, authors, dates or contacts. Escaped for a <script> element."""
    url = base_url + view["path"]
    org = {"@type": "Organization", "@id": f"{base_url}/#organization", "name": brand_name, "url": f"{base_url}/"}
    graph = [org]
    if p["page_type"] == "home":
        graph.append(
            {
                "@type": "WebSite",
                "name": brand_name,
                "url": url,
                "inLanguage": p["locale"],
                "publisher": {"@id": org["@id"]},
            }
        )
    elif p["page_type"] == "article":
        graph.append(
            {
                "@type": "Article",
                "headline": view["title"][:110],
                "description": view["meta_description"],
                "inLanguage": p["locale"],
                "mainEntityOfPage": url,
                "publisher": {"@id": org["@id"]},
            }
        )
    if home is not None and p["page_type"] != "home":
        trail = [(home["content"]["title"], paths[(home["logical_id"], home["locale"])])]
        if category is not None:
            trail.append((category["content"]["title"], paths[(category["logical_id"], category["locale"])]))
        trail.append((view["title"], view["path"]))
        graph.append(
            {
                "@type": "BreadcrumbList",
                "itemListElement": [
                    {"@type": "ListItem", "position": i + 1, "name": name, "item": base_url + path}
                    for i, (name, path) in enumerate(trail)
                ],
            }
        )
    questions = [
        qa
        for b in blockstyle.flat(p["content"].get("blocks") or [])
        if b.get("type") == "faq"
        for qa in b.get("qa") or []
        if qa.get("q")
    ]
    if questions:
        graph.append(
            {
                "@type": "FAQPage",
                "mainEntity": [
                    {
                        "@type": "Question",
                        "name": qa["q"],
                        "acceptedAnswer": {"@type": "Answer", "text": qa.get("a", "")},
                    }
                    for qa in questions
                ],
            }
        )
    text = json.dumps({"@context": "https://schema.org", "@graph": graph}, ensure_ascii=False, separators=(",", ":"))
    return text.replace("<", "\\u003c").replace(">", "\\u003e").replace("&", "\\u0026")


def button_classes(seed: str) -> tuple[str, str]:
    """(wrapper, button) class names of the header buttons on this site."""
    rnd = random.Random(f"{seed}:buttons")
    return rnd.choice(BUTTON_POOLS[0]), rnd.choice(BUTTON_POOLS[1])


def button_css(actions: str, button: str) -> str:
    """A plain look for the header buttons; Claude's CSS, which comes after it, restyles them."""
    return (
        f".{actions}{{display:flex;gap:.5rem;align-items:center;flex-wrap:wrap}}\n"
        f".{button}{{display:inline-block;padding:.5rem 1.1rem;border-radius:var(--radius,6px);font-weight:600;"
        f"text-decoration:none;border:2px solid currentColor;line-height:1.2}}\n"
        f".{button}-primary{{background:var(--accent,#c0392b);border-color:var(--accent,#c0392b);color:#fff}}\n"
        f".{button}-secondary{{background:transparent}}\n"
    )


def interaction_classes(seed: str) -> tuple[str, str]:
    """(collapsible FAQ item, tabs) class names on this site."""
    rnd = random.Random(f"{seed}:interactions")
    return rnd.choice(INTERACTION_POOLS[0]), rnd.choice(INTERACTION_POOLS[1])


def interaction_css(fold: str, tabs: str) -> str:
    """A plain look for a collapsible FAQ and for tabs (up to 6: the checked one's panel shown); Claude's CSS, which
    comes after it, may restyle them. The focus is always seen."""
    shown = ",".join(f".{tabs}>input:nth-of-type({i}):checked~div:nth-of-type({i})" for i in range(1, 7))
    return (
        f".{fold}>summary{{cursor:pointer}}\n.{fold}>summary>h3{{display:inline}}\n"
        f".{tabs}{{display:flex;flex-wrap:wrap;gap:0 .25rem}}\n"
        f".{tabs}>input{{position:absolute;opacity:0;width:1px;height:1px;margin:0}}\n"
        f".{tabs}>label{{padding:.5rem 1rem;cursor:pointer;border-bottom:2px solid transparent}}\n"
        f".{tabs}>input:checked+label{{border-bottom-color:var(--accent,currentColor);font-weight:600}}\n"
        f".{tabs}>input:focus-visible+label{{outline:2px solid var(--accent,currentColor);outline-offset:2px}}\n"
        f".{tabs}>div{{display:none;flex-basis:100%;padding-top:1rem}}\n"
        f"{shown}{{display:block}}\n"
    )


def element_classes(seed: str) -> tuple[str, str]:
    """(an icon with its words, a navigation) class names on this site."""
    rnd = random.Random(f"{seed}:elements")
    return rnd.choice(ELEMENT_POOLS[0]), rnd.choice(ELEMENT_POOLS[1])


def element_css(icon: str, nav: str) -> str:
    """A plain look for an icon beside its words and for a row of links; Claude's CSS, after it, may restyle them."""
    return (
        f".{icon}{{display:flex;align-items:center;gap:.6rem}}\n.{icon}>svg{{flex-shrink:0;color:var(--accent,currentColor)}}\n"
        f".{nav}>ul{{display:flex;flex-wrap:wrap;gap:.4rem 1.25rem;list-style:none;margin:0;padding:0}}\n"
    )


def styled_look(seed: str, tokens: dict) -> Look:
    """The site's Look with the allowlisted tokens applied on top; the Look itself is never stored changed."""
    look = Look.from_seed(seed) if seed else Look.neutral()
    changes = {
        k: tokens[k]
        for k in (
            "header",
            "home_order",
            "hero_align",
            "card_style",
            "footer",
            "footer_tone",
            "radius",
            "max_width",
            "font_size",
            "line_height",
            "heading_weight",
            "spacing",
            "shadow",
        )
        if k in tokens
    }
    colors = list(look.colors)
    for i, name in enumerate(("primary_color", "background_color", "accent_color")):
        if name in tokens:
            colors[i] = tokens[name]
    changes["colors"] = tuple(colors)
    for name in ("font_heading", "font_body"):
        if name in tokens:
            changes[name] = FONTS[tokens[name]]
    return dataclasses.replace(look, **changes)


class JinjaBuilder:
    engine = "jinja"

    def build(self, data: dict, out: Path) -> Artifact:
        if out.exists():
            shutil.rmtree(out)
        out.mkdir(parents=True)
        root = settings.SITE_TEMPLATES_DIR
        env = Environment(
            loader=ChoiceLoader([FileSystemLoader(root / t) for t in TEMPLATES]), autoescape=select_autoescape(["html"])
        )
        look = styled_look(data["look_seed"], data["tokens"])
        actions, button = button_classes(data["look_seed"])
        buttons = data["tokens"].get("header_buttons") or []
        brand = dict(
            data["brand"],
            primary_color=DEFAULT_COLORS[0],
            secondary_color=DEFAULT_COLORS[1],
            accent_color=DEFAULT_COLORS[2],
            font_heading=DEFAULT_FONTS[0],
            font_body=DEFAULT_FONTS[1],
        )
        brand_ns = type("Brand", (), brand)
        style = look.brand_style(brand_ns)
        css = env.get_template("style.css").render(brand=brand_ns, look=look, s=style)
        editor = bool(data.get("editor"))  # the Visual Editor's canvas: its own styles come live, not from here
        # the buttons' look: for the header's, a page's button blocks, and always on the canvas (one may be added)
        used = buttons or editor or any(b.get("type") == "button" for p in data["pages"]
                                        for b in blockstyle.walk(p["content"].get("blocks") or []))  # fmt: skip
        every = [b for p in data["pages"] for b in blockstyle.walk(p["content"].get("blocks") or [])]
        interactive = editor or any(b.get("type") == "tabs" or b.get("collapse") for b in every)
        elements = editor or any(b.get("type") in ("icon", "navigation") for b in every)
        extra = (button_css(actions, button) if used else "") + (
            interaction_css(*interaction_classes(data["look_seed"])) if interactive else "") + (
            element_css(*element_classes(data["look_seed"])) if elements else "")  # fmt: skip
        extra += data["tokens"].get("custom_css") or ""
        if not editor:
            styled = [b for p in data["pages"] for b in blockstyle.walk(p["content"].get("blocks") or [])
                      if blockstyle.styled(b)]  # fmt: skip
            if styled:  # only pages styled in the Visual Editor add rules
                extra += ("\n" if extra else "") + blockstyle.css(
                    styled, look.seed, unit=look.spacing, shadow=look.shadow
                )
        if extra:  # only a site designed this way: every other site's CSS stays byte for byte as approved
            css += "\n" + extra + "\n"
        if data.get("css_hash"):  # a new design is a new URL: Cloudflare and browsers never serve the old one
            look = dataclasses.replace(look, css_version=hashlib.sha256(css.encode()).hexdigest()[:8])
        primary, base_url, built_on = data["primary_locale"], data["base_url"], date.fromisoformat(data["built_on"])
        pages = data["pages"]
        paths = page_paths(pages, primary)
        by_key = {(p["logical_id"], p["locale"]): p for p in pages}
        files: dict[str, str] = {}

        for p in pages:
            locale = p["locale"]
            here = [q for q in pages if q["locale"] == locale]
            path = paths[(p["logical_id"], locale)]
            content = p["content"]
            view = {
                "title": content["title"],
                "summary": content.get("summary", ""),
                "path": path,
                "meta_description": content.get("meta_description", ""),
                "page_type": p["page_type"],
            }
            counterparts = [q for q in pages if q["logical_id"] == p["logical_id"]]
            alternates = (
                [{"hreflang": q["locale"], "path": paths[(q["logical_id"], q["locale"])]} for q in counterparts]
                if len(counterparts) > 1
                else []
            )
            if alternates and data["x_default"] and (p["logical_id"], primary) in paths:
                alternates.append({"hreflang": "x-default", "path": paths[(p["logical_id"], primary)]})
            languages = [
                {
                    "code": q["locale"],
                    "label": q["locale"].split("-")[0].upper(),
                    "path": paths[(q["logical_id"], q["locale"])],
                }
                for q in counterparts
            ]

            def item(q):
                return {
                    "title": q["content"]["title"],
                    "summary": q["content"].get("summary", ""),
                    "path": paths[(q["logical_id"], q["locale"])],
                }

            nav = [
                {"label": by_key[(i, locale)]["content"]["title"], "href": paths[(i, locale)]}
                for i in data["navigation"]
                if (i, locale) in by_key
            ]
            footer = [
                {"label": q["content"]["title"], "href": paths[(q["logical_id"], locale)]}
                for q in here
                if q["page_type"] in ("about", "contact", "legal")
            ]
            home = next((q for q in here if q["page_type"] == "home"), None)
            cat_page = next(
                (
                    q
                    for q in here
                    if p["page_type"] == "article"
                    and q["page_type"] == "category"
                    and q["category_id"] == p["category_id"]
                ),
                None,
            )
            ctx = {
                "brand": brand_ns,
                "look": look,
                "lang": locale,
                "og_locale": locale.replace("-", "_"),
                "page": view,
                "base_url": base_url,
                "alternates": alternates,
                "languages": languages,
                "nav": nav,
                "footer_links": footer,
                "home_path": paths[(home["logical_id"], locale)] if home else "/",
                "header_buttons": buttons,
                "buttons_cls": {"actions": actions, "button": button},
                "copyright": look.copyright_line(brand["brand_name"], built_on.year, data["since"]),
                "json_ld": json_ld(p, view, base_url, brand["brand_name"], home, cat_page, paths)
                if data.get("schema")
                else "",
                "body_html": render_media(content, data.get("media") or {}, "hero", look.max_width)
                + render_blocks(content.get("blocks") or [], look, editor=editor, assets=data.get("media") or {})
                + render_media(content, data.get("media") or {}, "inline", look.max_width),
            }
            if p["page_type"] == "home":
                ctx["categories"] = [item(q) for q in here if q["page_type"] == "category"]
                ctx["articles"] = [item(q) for q in here if q["page_type"] == "article"]
                tpl = "home.html"
            elif p["page_type"] == "category":
                ctx["items"] = [
                    item(q) for q in here if q["page_type"] == "article" and q["category_id"] == p["category_id"]
                ]
                tpl = "category.html"
            else:
                cat = next(
                    (
                        q
                        for q in here
                        if q["page_type"] == "category"
                        and q["category_id"] == p["category_id"]
                        and p["page_type"] == "article"
                    ),
                    None,
                )
                ctx["category"] = item(cat) if cat else None
                tpl = "page.html"
            files[path.lstrip("/") + "index.html"] = env.get_template(tpl).render(**ctx)

        files[look.css_path] = css
        files[look.favicon_path] = look.favicon_svg(
            (brand["brand_name"] or "?")[0].upper(), style["primary"], style["background"]
        )
        files["404.html"] = look.plain_page("404", look.not_found_body())
        files["robots.txt"] = look.robots_txt(base_url, varied_comment=bool(data.get("robots_comment")))
        urls = sorted(paths.values())
        files[look.sitemap_path] = look.sitemap_xml(base_url, [(u.lstrip("/"), data["built_on"]) for u in urls])

        for rel, text in files.items():
            target = out / rel
            target.parent.mkdir(parents=True, exist_ok=True)
            target.write_text(text, encoding="utf-8")
        hashes = {rel: hashlib.sha256(text.encode()).hexdigest() for rel, text in files.items()}
        for asset in (data.get("media") or {}).values():  # only the images the pages use, with their copies
            for f in (asset, *asset.get("variants", ())):
                blob = Path(f["path"]).read_bytes()
                target = out / f["src"].lstrip("/")
                target.parent.mkdir(parents=True, exist_ok=True)
                target.write_bytes(blob)
                hashes[f["src"].lstrip("/")] = hashlib.sha256(blob).hexdigest()
        hashes = dict(sorted(hashes.items()))
        (out / MANIFEST).write_text(json.dumps(hashes, indent=1))
        required = ("index.html", "robots.txt", look.sitemap_path, "404.html")
        return Artifact(path=out, files=hashes, problems=validate_build(out, required))


class UnavailableBuilder:
    def __init__(self, engine: str):
        self.engine = engine

    def build(self, data: dict, out: Path) -> Artifact:
        raise BuilderUnavailable(f"The {self.engine} builder is not available yet: use the built-in one")


BUILDERS = {"jinja": JinjaBuilder(), "astro": UnavailableBuilder("astro"), "hugo": UnavailableBuilder("hugo")}


def get_builder(engine: str):
    return BUILDERS[engine]
