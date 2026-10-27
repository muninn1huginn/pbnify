"""Per-site look: everything that would otherwise be identical on every site the platform builds.

Markup class names, layout, colours and fonts (when the brand keeps the defaults), file and page paths,
favicon, date and title formats, the order of head tags, robots.txt, sitemap.xml, generated 404 and
directory pages, and the HTTP headers. One seed per site (Site.look_seed) drives every choice, so a rebuild
looks the same and a new seed gives the site a new look. `Look.neutral()` is the old fixed look.
"""

import colorsys
import hashlib
import html
import random
from dataclasses import dataclass, field
from datetime import date

from apps.sites.models import new_seed

# Several natural names per role; one is picked per site, never twice on the same site.
CLASS_POOLS = {
    "header": ["site-header", "masthead", "topbar", "page-header", "header-main", "head"],
    "brand": ["brand", "logo", "site-title", "wordmark", "site-name"],
    "nav": ["nav", "menu", "main-nav", "primary-menu", "site-nav", "navigation"],
    "main": ["content", "main", "page", "wrap", "container", "site-main"],
    "hero": ["hero", "intro", "welcome", "banner", "showcase"],
    "lead": ["lead", "lede", "intro-text", "subtitle", "standfirst", "tagline"],
    "cards": ["categories", "topics", "sections", "rubrics", "tiles", "cat-grid"],
    "card": ["card", "tile", "topic", "box", "panel", "cat"],
    "list": ["article-list", "posts", "entries", "feed", "stories", "post-list"],
    "latest": ["latest", "recent", "fresh", "new-posts", "updates"],
    "meta": ["meta", "byline", "post-meta", "info", "details"],
    "crumbs": ["crumbs", "breadcrumbs", "trail", "kicker", "section-link"],
    "body": ["body", "entry-content", "post-body", "text", "prose", "article-body"],
    "footer": ["site-footer", "footer", "colophon", "bottom", "page-footer"],
    "disclosure": ["disclosure", "note", "small-print", "legal", "fineprint"],
    "empty": ["empty", "placeholder", "none", "soon"],
}
PAGE_SLUGS = {
    "about": ["about", "about-us", "who-we-are", "our-story", "about-the-site"],
    "privacy": ["privacy", "privacy-policy", "privacy-notice", "data-policy"],
    "contacts": ["contacts", "contact", "contact-us", "get-in-touch"],
}
CSS_PATHS = ["assets/style.css", "css/main.css", "static/site.css", "styles.css", "assets/css/app.css",
             "theme/style.css", "css/style.css"]  # fmt: skip
FAVICON_PATHS = ["favicon.svg", "icon.svg", "assets/icon.svg", "img/favicon.svg", "images/logo-mark.svg"]
SITEMAP_PATHS = ["sitemap.xml"] * 4 + ["sitemap-pages.xml", "page-sitemap.xml", "sitemap1.xml"]

SERIF = ['Georgia, "Times New Roman", serif', '"Palatino Linotype", Palatino, "Book Antiqua", serif',
         'Cambria, Georgia, serif', '"Iowan Old Style", "Apple Garamond", Baskerville, serif',
         '"Hoefler Text", "Baskerville Old Face", Garamond, serif']  # fmt: skip
SANS = ['system-ui, -apple-system, "Segoe UI", Roboto, sans-serif', '"Helvetica Neue", Helvetica, Arial, sans-serif',
        'Verdana, Geneva, sans-serif', '"Trebuchet MS", Tahoma, sans-serif',
        '"Gill Sans", "Gill Sans MT", Calibri, sans-serif',
        '"Segoe UI", Candara, "Bitstream Vera Sans", sans-serif']  # fmt: skip

# BrandProfile defaults: a brand that kept them gets colours and fonts from its look instead.
DEFAULT_COLORS = ("#7a4b5c", "#f6efe9", "#c58b6b")
DEFAULT_FONTS = ("Playfair Display", "Inter")

HEAD_TAGS = ["description", "canonical", "og", "icon", "css"]


def _hex(hue: float, saturation: float, lightness: float) -> str:
    r, g, b = (round(x * 255) for x in colorsys.hls_to_rgb(hue % 1, lightness, saturation))
    return f"#{r:02x}{g:02x}{b:02x}"


@dataclass
class Look:
    seed: str
    cls: dict[str, str]
    slugs: dict[str, str]
    css_path: str
    css_version: str  # "" = plain link, else ?v=…
    favicon_path: str
    sitemap_path: str
    colors: tuple[str, str, str]  # primary, background, accent
    font_heading: str
    font_body: str
    header: str  # split | center | stacked
    home_order: str  # cards-first | latest-first
    hero_align: str  # center | left
    card_style: str  # top | left | shadow | outline | flat
    footer: str  # center | split
    footer_tone: str  # primary | dark | light
    radius: int
    max_width: int
    font_size: int
    line_height: float
    heading_weight: int
    favicon_shape: str  # rounded | circle | square
    date_format: str
    title_sep: str
    meta_sep: str
    copyright: str  # symbol-first | name-first | range
    # the Visual Editor's design tokens (apps.builder.blockstyle: SPACE_UNITS, SHADOWS): not from the seed, so a
    # site's look is what it was; they reach only blocks styled with them
    spacing: int = 8
    shadow: str = "medium"
    head_order: list[str] = field(default_factory=lambda: list(HEAD_TAGS))
    robots: dict = field(default_factory=dict)
    sitemap: dict = field(default_factory=dict)
    headers: dict = field(default_factory=dict)

    # ------------------------------------------------------------------ construction
    @classmethod
    def for_site(cls, site) -> "Look":
        if not site.look_seed:
            site.look_seed = new_seed()
            site.save(update_fields=["look_seed"])
        return cls.from_seed(site.look_seed)

    @classmethod
    def from_seed(cls, seed: str) -> "Look":
        rnd = random.Random(seed)
        used: set[str] = set()
        names = {}
        for role, pool in CLASS_POOLS.items():
            name = rnd.choice([n for n in pool if n not in used])
            used.add(name)
            names[role] = name
        hue = rnd.random()
        primary = _hex(hue, rnd.uniform(0.3, 0.65), rnd.uniform(0.22, 0.38))
        background = rnd.choice(["#ffffff", _hex(hue + rnd.uniform(-0.05, 0.05), rnd.uniform(0.15, 0.45),
                                                 rnd.uniform(0.94, 0.975))])  # fmt: skip
        accent = _hex(hue + rnd.choice([0.08, 0.15, 0.5, -0.12, 0.33]), rnd.uniform(0.4, 0.7), rnd.uniform(0.45, 0.6))
        head_order = list(HEAD_TAGS)
        rnd.shuffle(head_order)
        csp_order = list(range(16))
        rnd.shuffle(csp_order)
        header_order = list(range(8))
        rnd.shuffle(header_order)
        # camera, microphone and geolocation are always off; which other features are listed varies
        permissions = ["camera=()", "microphone=()", "geolocation=()"] + rnd.sample(
            ["payment=()", "usb=()", "interest-cohort=()", "browsing-topics=()", "magnetometer=()", "gyroscope=()"],
            rnd.randint(1, 4),
        )
        rnd.shuffle(permissions)
        return cls(
            seed=seed,
            cls=names,
            slugs={k: rnd.choice(v) for k, v in PAGE_SLUGS.items()},
            css_path=rnd.choice(CSS_PATHS),
            css_version=rnd.choice(["", "", f"{rnd.randint(1, 9)}.{rnd.randint(0, 9)}", secrets_hex(rnd, 8)]),
            favicon_path=rnd.choice(FAVICON_PATHS),
            sitemap_path=rnd.choice(SITEMAP_PATHS),
            colors=(primary, background, accent),
            font_heading=rnd.choice(SERIF + SANS[:2]),
            font_body=rnd.choice(SANS + SERIF[:1]),
            header=rnd.choice(["split", "center", "stacked"]),
            home_order=rnd.choice(["cards-first", "latest-first"]),
            hero_align=rnd.choice(["center", "left"]),
            card_style=rnd.choice(["top", "left", "shadow", "outline", "flat"]),
            footer=rnd.choice(["center", "split"]),
            footer_tone=rnd.choice(["primary", "dark", "light"]),
            radius=rnd.choice([0, 2, 4, 6, 8, 10, 14]),
            max_width=rnd.randrange(820, 1200, 20),
            font_size=rnd.choice([15, 16, 16, 17, 18]),
            line_height=rnd.choice([1.5, 1.55, 1.6, 1.65, 1.7, 1.8]),
            heading_weight=rnd.choice([400, 600, 700]),
            favicon_shape=rnd.choice(["rounded", "circle", "square"]),
            date_format=rnd.choice(["%Y-%m-%d", "%d.%m.%Y", "%d/%m/%Y", "%d.%m.%y"]),
            title_sep=rnd.choice([" — ", " | ", " · ", " - ", " – "]),
            meta_sep=rnd.choice([" · ", " — ", " | ", " / ", ", "]),
            copyright=rnd.choice(["symbol-first", "name-first", "range"]),
            head_order=head_order,
            robots={
                "style": rnd.choice(["allow", "empty-disallow", "allow-and-disallow"]),
                "comment": rnd.random() < 0.3,
                "sitemap_first": rnd.random() < 0.25,
                "blank_line": rnd.random() < 0.7,
                "extra": rnd.choice([[], [], ["/404.html"], ["/search/"], ["/*?*"], ["/tmp/", "/cgi-bin/"]]),
            },
            sitemap={
                "indent": rnd.choice(["", " ", "  ", "\t", "    "]),
                "lastmod": rnd.random() < 0.6,
                "changefreq": rnd.choice([None, None, "weekly", "monthly"]),
                "priority": rnd.random() < 0.3,
                "quote": rnd.choice(['"', "'"]),
            },
            headers={
                "hsts": rnd.choice(
                    [
                        "max-age=31536000",
                        "max-age=63072000",
                        "max-age=31536000; includeSubDomains",
                        "max-age=15552000",
                        "max-age=63072000; includeSubDomains",
                    ]
                ),  # fmt: skip
                "referrer": rnd.choice(
                    ["strict-origin-when-cross-origin", "same-origin", "strict-origin", "no-referrer"]
                ),  # fmt: skip
                "permissions": permissions,
                "frame": rnd.choice(["SAMEORIGIN", "DENY"]),
                "csp_order": csp_order,
                "order": header_order,
            },
        )

    @classmethod
    def neutral(cls) -> "Look":
        """The fixed look every site had before looks: used where no site is at hand (tests, tools)."""
        return cls(
            seed="", cls={k: v[0] for k, v in CLASS_POOLS.items()}, slugs={k: v[0] for k, v in PAGE_SLUGS.items()},
            css_path="assets/style.css", css_version="", favicon_path="favicon.svg", sitemap_path="sitemap.xml",
            colors=DEFAULT_COLORS, font_heading="Georgia, serif", font_body="system-ui, sans-serif",
            header="split", home_order="cards-first", hero_align="center", card_style="top", footer="center",
            footer_tone="primary", radius=10, max_width=960, font_size=16, line_height=1.6, heading_weight=700,
            favicon_shape="rounded", date_format="%Y-%m-%d", title_sep=" — ", meta_sep=" · ",
            copyright="symbol-first",
        )  # fmt: skip

    # ------------------------------------------------------------------ brand
    def brand_style(self, brand) -> dict:
        """Colours and font stacks for the CSS: the brand's own when it set them, the look's otherwise."""
        own = (brand.primary_color, brand.secondary_color, brand.accent_color)
        colors = self.colors if tuple(c.lower() for c in own) == DEFAULT_COLORS else own
        heading = self.font_heading if brand.font_heading in DEFAULT_FONTS or not brand.font_heading else (
            f'"{brand.font_heading}", {self.font_heading}')  # fmt: skip
        body = self.font_body if brand.font_body in DEFAULT_FONTS or not brand.font_body else (
            f'"{brand.font_body}", {self.font_body}')  # fmt: skip
        return {"primary": colors[0], "background": colors[1], "accent": colors[2],
                "font_heading": heading, "font_body": body}  # fmt: skip

    def css_href(self) -> str:
        return f"/{self.css_path}" + (f"?v={self.css_version}" if self.css_version else "")

    def date(self, iso: str) -> str:
        return date.fromisoformat(iso).strftime(self.date_format) if iso else ""

    def copyright_line(self, name: str, year: int, since: int) -> str:
        if self.copyright == "name-first":
            return f"{name} © {year}"
        if self.copyright == "range" and since < year:
            return f"© {since}–{year} {name}"
        return f"© {year} {name}"

    def favicon_svg(self, letter: str, fill: str, color: str) -> str:
        rnd = random.Random(self.seed + ":favicon")
        shape = {
            "rounded": f'<rect width="64" height="64" rx="{rnd.choice([8, 12, 14, 18])}" fill="{fill}"/>',
            "circle": f'<circle cx="32" cy="32" r="32" fill="{fill}"/>',
            "square": f'<rect width="64" height="64" fill="{fill}"/>',
        }[self.favicon_shape]
        family = rnd.choice(["Georgia,serif", "Arial,sans-serif", "Verdana,sans-serif", "'Times New Roman',serif"])
        size = rnd.choice([32, 34, 36, 38, 40])
        return (
            '<svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 64 64">'
            f'{shape}<text x="32" y="{32 + size * 0.36:.0f}" font-size="{size}" text-anchor="middle" '
            f'fill="{color}" font-family="{family}" font-weight="{rnd.choice([400, 700])}">'
            f"{html.escape(letter)}</text></svg>"
        )

    # ------------------------------------------------------------------ service files
    # The comment a robots.txt may open with: one form on every site would be a search away from all of them.
    ROBOTS_COMMENTS = (
        "# robots.txt for {host}",
        "# {host}",
        "# robots.txt",
        "# Robots exclusion file for {host}",
        "# All crawlers welcome",
        "# See https://www.robotstxt.org/robotstxt.html",
        "# {host} robots",
    )

    def robots_txt(self, base_url: str, *, varied_comment: bool = True) -> str:
        """varied_comment=False: the one form every site had before (AI releases approved with it)."""
        r = self.robots or {"style": "allow", "blank_line": True}
        host = base_url.split("://", 1)[-1]
        lines = []
        if r.get("comment"):
            forms = self.ROBOTS_COMMENTS if varied_comment else self.ROBOTS_COMMENTS[:1]
            pick = int(hashlib.sha256(f"{self.seed}:{host}".encode()).hexdigest()[:8], 16) % len(forms)
            lines += [forms[pick].format(host=host), ""]
        sitemap = f"Sitemap: {base_url}/{self.sitemap_path}"
        if r.get("sitemap_first"):
            lines += [sitemap, ""]
        lines.append("User-agent: *")
        if r["style"] == "empty-disallow":
            lines.append("Disallow:")
        else:
            lines.append("Allow: /")
        if r["style"] != "empty-disallow":
            lines += [f"Disallow: {p}" for p in r.get("extra", [])]
        if not r.get("sitemap_first"):
            if r.get("blank_line"):
                lines.append("")
            lines.append(sitemap)
        return "\n".join(lines) + "\n"

    def sitemap_xml(self, base_url: str, urls: list[tuple[str, str]]) -> str:
        """urls: (path relative to the root, lastmod ISO date or "")."""
        s = self.sitemap or {"indent": "  ", "quote": '"'}
        q, ind = s["quote"], s["indent"]
        out = [f"<?xml version={q}1.0{q} encoding={q}UTF-8{q}?>",
               f"<urlset xmlns={q}http://www.sitemaps.org/schemas/sitemap/0.9{q}>"]  # fmt: skip
        for path, lastmod in urls:
            parts = [f"<loc>{html.escape(f'{base_url}/{path}')}</loc>"]
            if s.get("lastmod") and lastmod:
                parts.append(f"<lastmod>{lastmod}</lastmod>")
            if s.get("changefreq"):
                parts.append(f"<changefreq>{s['changefreq']}</changefreq>")
            if s.get("priority"):
                priority = "1.0" if path == "" else "0.8" if path.count("/") <= 1 else "0.6"
                parts.append(f"<priority>{priority}</priority>")
            out.append(f"{ind}<url>{''.join(parts)}</url>")
        out.append("</urlset>")
        return "\n".join(out) + "\n"

    def plain_page(self, title: str, body_html: str) -> str:
        """A bare page (404, directory index of a restored site) that still differs from site to site."""
        rnd = random.Random(self.seed + ":plain")
        doctype = rnd.choice(["<!doctype html>", "<!DOCTYPE html>", "<!DOCTYPE html>\n"])
        viewport = rnd.choice(["", '<meta name="viewport" content="width=device-width, initial-scale=1">'])
        robots = '<meta name="robots" content="noindex">' if title == "404" and rnd.random() < 0.5 else ""
        nl = rnd.choice(["", "\n"])
        return (
            f'{doctype}<html>{nl}<head><meta charset="utf-8">{viewport}{robots}'
            f"<title>{html.escape(title)}</title></head>{nl}<body>{nl}{body_html}{nl}</body></html>\n"
        )

    def not_found_body(self) -> str:
        rnd = random.Random(self.seed + ":404")
        heading = rnd.choice(["404", "Page not found", "Not found", "404 — not found", "Oops, nothing here"])
        link = rnd.choice(["↩", "Home", "Back to the home page", "Go to the main page", "← Home"])
        return f'<h1>{heading}</h1><p><a href="/">{link}</a></p>'

    def index_body(self, title: str, items: list[tuple[str, str]]) -> str:
        rnd = random.Random(self.seed + ":dirindex")
        tag = rnd.choice(["ul", "ol", "ul"])
        heading = rnd.choice(["h1", "h1", "h2"])
        lis = "".join(f'<li><a href="{html.escape(href)}">{html.escape(text)}</a></li>' for href, text in items)
        return f"<{heading}>{html.escape(title)}</{heading}><{tag}>{lis}</{tag}>"

    # ------------------------------------------------------------------ HTTP
    @property
    def header_profile(self) -> dict | None:
        """Which of the optional security headers and CSP directives this site sends, and in what form: one fixed
        set on every site is itself a fingerprint. Drawn from its own stream of the seed, so the rest of a live
        site's look does not move. None for the neutral look (everything, as before). What every site keeps
        whatever the draw is decided in apps.deploy.caddy (the protection itself)."""
        if not self.seed:
            return None
        rnd = random.Random(f"{self.seed}:headers-v2")
        frame_ancestors = rnd.choice([None, "'self'", "'none'"])
        csp = {
            "object-src": "'none'" if rnd.random() < 0.7 else None,
            "base-uri": rnd.choice(["'self'", "'self'", "'none'"]) if rnd.random() < 0.6 else None,
            "form-action": rnd.choice(["'none'", "'self'"]) if rnd.random() < 0.5 else None,
            "frame-ancestors": frame_ancestors,
            "connect-src": "'self'" if rnd.random() < 0.3 else None,
            "media-src": "'self'" if rnd.random() < 0.2 else None,
            "frame-src": "'self'" if rnd.random() < 0.25 else None,
            "upgrade-insecure-requests": "" if rnd.random() < 0.45 else None,
        }
        frame = {"'self'": "SAMEORIGIN", "'none'": "DENY"}.get(frame_ancestors)
        return {
            "csp": {k: v for k, v in csp.items() if v is not None},
            # without frame-ancestors the old header is what stops framing: then it is always sent
            "x_frame": (frame if rnd.random() < 0.4 else None) if frame else rnd.choice(["SAMEORIGIN", "DENY"]),
            "nosniff": rnd.random() < 0.8,
            "referrer": rnd.random() < 0.75,
            "permissions": rnd.random() < 0.5,
            "coop": rnd.random() < 0.3,
            "corp": "same-origin" if rnd.random() < 0.15 else None,
            "x_xss": rnd.random() < 0.2,
            "x_permitted": rnd.random() < 0.1,
        }

    def order_headers(self, headers: list[str]) -> list[str]:
        order = self.headers.get("order")
        if not order:
            return headers
        rank = {i: order.index(i) if i < len(order) else i for i in range(len(headers))}
        return [h for _, h in sorted(enumerate(headers), key=lambda x: rank[x[0]])]

    def order_csp(self, csp: str) -> str:
        """Same policy, directives in this site's order."""
        order = self.headers.get("csp_order")
        if not order:
            return csp
        parts = [p.strip() for p in csp.split(";") if p.strip()]
        rank = [order.index(i) if i < len(order) else i for i in range(len(parts))]
        return "; ".join(p for _, p in sorted(zip(rank, parts, strict=True), key=lambda x: x[0]))


def secrets_hex(rnd: random.Random, n: int) -> str:
    return "".join(rnd.choice("0123456789abcdef") for _ in range(n))
