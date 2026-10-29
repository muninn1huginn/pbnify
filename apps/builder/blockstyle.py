"""A block's own style on an AI site (the Visual Editor): a few CSS
properties per breakpoint, each value checked against its own pattern, written as rules of the site's stylesheet.

    block = {..., "id": "b3f9a1c2", "style": {"base": {"margin_top": "32px"}, "mobile_p": {"text_align": "center"}}}

The responsive model (desktop first, as the site's own CSS):

    base       every width
    tablet     ≤ 991px, over base
    mobile_l   ≤ 767px, over tablet and base
    mobile_p   ≤ 479px, over all of them

A property set on a breakpoint applies there and on every narrower one until one of them sets it again; setting it on
a wider breakpoint never touches the narrower ones' own values. effective() says what a breakpoint shows and where it
comes from. Nothing else reaches the CSS: an unknown property or a value outside its pattern is refused (check), and
css() writes only checked values.

One more key is a state, not a width: hover, what the block shows under the pointer and when it (or a link in it) has
the keyboard's focus, on every width. It takes a few properties of its own (HOVER_PROPERTIES: colours, shadow,
opacity, decoration) and a transition preset, which a visitor who asks for reduced motion never gets. CSS only.

The rules are the site's (its stylesheet, under its strict CSP): no inline style, no attribute that tells the
platform apart. A styled block's elements get one class, named from the site's look seed and the block's id.
"""

import hashlib
import random
import re
import string

BREAKPOINTS = (
    # key, the media query's max-width (None: every width), label, the editor canvas's width
    ("base", None, "Desktop", 1280),
    ("tablet", 991, "Tablet", 768),
    ("mobile_l", 767, "Mobile landscape", 568),
    ("mobile_p", 479, "Mobile portrait", 375),
)
KEYS = tuple(b[0] for b in BREAKPOINTS)
HOVER = "hover"
STYLE_KEYS = (*KEYS, HOVER)  # what a block's style may have: the breakpoints and the hover state

_LENGTH = r"(?:0|-?\d{1,4}(?:\.\d{1,2})?(?:px|rem|em|%|vw|vh))"
_PX_EM = r"(?:0|-?\d{1,3}(?:\.\d{1,2})?(?:px|rem|em))"
# a colour, or one of the site's colour tokens every site defines (site_templates/*/style.css beside this module: the
# background's variable is named differently from site to site, so it is not offered)
_COLOR = r"(?:#[0-9a-fA-F]{3}|#[0-9a-fA-F]{6}|var\(--(?:primary|accent)\))"
# a step of the site's spacing scale (its design token "spacing", SPACE_STEPS), written as the length it is there
_STEP = r"s[1-8]"
_SPACING = rf"(?:{_LENGTH}|{_STEP})"
# two colours at an angle (0-360deg): nothing but that reaches background-image (no url(), no other function)
_GRADIENT = rf"linear-gradient\((?:[12]?\d?\d|3[0-5]\d|360)deg, ?{_COLOR}, ?{_COLOR}\)"


def _re(pattern: str):
    rx = re.compile(rf"\A{pattern}\Z")
    return lambda v: isinstance(v, str) and bool(rx.match(v))


def _one_of(*values):
    return lambda v: v in values


# name → (CSS property, its check, a short label for the editor)
PROPERTIES = {
    "margin_top": ("margin-top", _re(_SPACING), "Margin top"),
    "margin_bottom": ("margin-bottom", _re(_SPACING), "Margin bottom"),
    "padding_top": ("padding-top", _re(_SPACING), "Padding top"),
    "padding_bottom": ("padding-bottom", _re(_SPACING), "Padding bottom"),
    "padding_left": ("padding-left", _re(_SPACING), "Padding left"),
    "padding_right": ("padding-right", _re(_SPACING), "Padding right"),
    "max_width": ("max-width", _re(_LENGTH), "Max width"),
    "text_align": ("text-align", _one_of("left", "center", "right", "justify"), "Align"),
    "font_size": ("font-size", _re(_PX_EM), "Font size"),
    "font_weight": ("font-weight", _one_of(*(str(w) for w in range(300, 901, 100))), "Weight"),
    "line_height": ("line-height", _re(r"(?:[0-2](?:\.\d{1,2})?|3(?:\.0{1,2})?)"), "Line height"),
    "letter_spacing": ("letter-spacing", _re(r"(?:0|-?\d(?:\.\d{1,3})?(?:px|em))"), "Letter spacing"),
    "text_transform": ("text-transform", _one_of("none", "uppercase", "lowercase", "capitalize"), "Case"),
    "color": ("color", _re(_COLOR), "Text colour"),
    "background_color": ("background-color", _re(_COLOR), "Background"),
    "border_radius": ("border-radius", _re(_PX_EM), "Radius"),
    "border_width": ("border-width", _re(r"(?:0|(?:1?\d|20)px)"), "Border width"),
    "border_style": ("border-style", _one_of("none", "solid", "dashed", "dotted"), "Border style"),
    "border_color": ("border-color", _re(_COLOR), "Border colour"),
    "box_shadow": ("box-shadow", _one_of("none", "sm", "md", "lg"), "Shadow"),
    "background_gradient": ("background-image", _re(_GRADIENT), "Gradient"),
    "opacity": ("opacity", _re(r"(?:0(?:\.\d{1,2})?|1(?:\.0{1,2})?)"), "Opacity"),
    "min_height": ("min-height", _re(_LENGTH), "Min height"),
    "height": ("height", _re(_LENGTH), "Height"),
    "overflow": ("overflow", _one_of("visible", "hidden", "auto"), "Overflow"),
    # in the page's flow always: relative (a layer of its own) or sticky (it stays at `top` while its section scrolls);
    # never fixed or absolute, which could lay a block over the page's text
    "position": ("position", _one_of("static", "relative", "sticky"), "Position"),
    "top": ("top", _re(_LENGTH), "Top (sticky)"),
    "z_index": ("z-index", _re(r"(?:0|[1-9]\d?|100)"), "Layer (z-index)"),
    "font_family": ("font-family", _one_of("heading", "body"), "Font"),
    "text_decoration": ("text-decoration", _one_of("none", "underline", "line-through"), "Decoration"),
    "text_wrap": ("text-wrap", _one_of("wrap", "balance", "pretty", "nowrap"), "Wrapping"),
    "hidden": ("display", lambda v: isinstance(v, bool), "Hidden"),
    "transition": ("transition", _one_of("none", "fast", "slow"), "Transition"),  # the hover state's only
    # a section's layout (a container: its children side by side)
    "columns": ("grid-template-columns", _one_of("1", "2", "3", "4"), "Columns"),
    "gap": ("gap", _re(_SPACING), "Gap"),
    "align_items": ("align-items", _one_of("start", "center", "end", "stretch"), "Align items"),
    "justify_content": ("justify-content", _one_of("start", "center", "end", "space-between"), "Justify"),
    # or a row / a column of blocks each as wide as it needs (flex), instead of equal columns
    "direction": ("flex-direction", _one_of("row", "column", "row-reverse", "column-reverse"), "Direction"),
    "wrap": ("flex-wrap", _one_of("wrap", "nowrap"), "Wrap"),
}
# a choice that is a name, written as the CSS it stands for: the site's own fonts; a shadow's three depths are the
# site's (SHADOWS, by its design token "shadow")
PRESETS = {
    "font_family": {"heading": "var(--font-heading)", "body": "var(--font-body)"},
}  # fmt: skip
# the site's design tokens a block's style refers to (apps.aigen.validation.TOKENS): its spacing scale, a step's
# length (s1 … s8) as so many of its unit (4, 6 or 8 px), and how deep its shadows are; "medium" is how they were
# before the token, and a site without it keeps them
SPACE_UNITS = (4, 6, 8)
SPACE_STEPS = (1, 2, 3, 4, 6, 8, 12, 16)
SHADOWS = {
    "soft": {"none": "none", "sm": "0 1px 2px rgba(0,0,0,.08)", "md": "0 2px 8px rgba(0,0,0,.1)",
             "lg": "0 8px 24px rgba(0,0,0,.12)"},
    "medium": {"none": "none", "sm": "0 1px 3px rgba(0,0,0,.12)", "md": "0 4px 14px rgba(0,0,0,.14)",
               "lg": "0 14px 36px rgba(0,0,0,.18)"},
    "strong": {"none": "none", "sm": "0 2px 5px rgba(0,0,0,.18)", "md": "0 8px 22px rgba(0,0,0,.22)",
               "lg": "0 22px 56px rgba(0,0,0,.28)"},
}  # fmt: skip
DEFAULT_SPACE, DEFAULT_SHADOW = 8, "medium"


def space(step: str, unit: int = DEFAULT_SPACE) -> str:
    """A step of the spacing scale as a length: s3 on a 6 px unit is 18px."""
    return f"{SPACE_STEPS[int(step[1:]) - 1] * unit}px"


LAYOUT = ("columns", "gap", "align_items", "justify_content", "direction", "wrap")  # a section's only
# what the hover state may change: what a pointer or the focus may light up, never the layout (nothing moves)
HOVER_PROPERTIES = ("color", "background_color", "border_color", "box_shadow", "opacity", "text_decoration",
                    "transition")  # fmt: skip
_TRANSITION = {"fast": ".15s", "slow": ".35s"}
_TRANSITIONED = ("color", "background-color", "border-color", "box-shadow", "opacity")
CONTAINER = "section"  # the block type whose children are blocks (one level: a section holds no section)
MAX_STYLED_BLOCKS_CSS = 200_000
ID = re.compile(r"\Ab[0-9a-z]{6,12}\Z")
COMPONENT = re.compile(r"\Ac[0-9a-z]{8}\Z")  # a reusable component's key (apps.visualeditor.models.Component)


VARIANT = re.compile(r"\A[a-z0-9][a-z0-9-]{0,23}\Z")
NAME_MAX = 60  # a block's own name in the Navigator (the editor's only: never on a page)


def check_name(name) -> list[str]:
    ok = isinstance(name, str) and 0 < len(name.strip()) and len(name) <= NAME_MAX and "\n" not in name
    return [] if ok else [f"name: a line of up to {NAME_MAX} characters"]


def check_instance(marker) -> list[str]:
    """An instance's mark: {ref, version} of the component it is a copy of, and its variant (none: the default)."""
    ok = (isinstance(marker, dict) and set(marker) in ({"ref", "version"}, {"ref", "version", "variant"})
          and isinstance(marker["ref"], str) and bool(COMPONENT.match(marker["ref"]))
          and isinstance(marker["version"], int) and not isinstance(marker["version"], bool)
          and marker["version"] >= 1
          and ("variant" not in marker or (isinstance(marker["variant"], str)
                                           and bool(VARIANT.match(marker["variant"]))
                                           and marker["variant"] != "default")))  # fmt: skip
    return [] if ok else ["component: {ref: c followed by 8 letters or digits, version: 1 or more, variant: "
                          "up to 24 lowercase letters, digits and hyphens}"]  # fmt: skip


def check(style, *, layout: bool = False) -> list[str]:
    """What is wrong with a block's style (empty: it may be built). `layout`: the block is a section."""
    if style is None:
        return []
    if not isinstance(style, dict) or not set(style) <= set(STYLE_KEYS):
        return [f"style: an object of breakpoints ({', '.join(KEYS)}) and the {HOVER} state"]
    out = []
    for bp, props in style.items():
        if not isinstance(props, dict):
            out.append(f"style.{bp}: an object of properties")
            continue
        for name, value in props.items():
            if name not in PROPERTIES:
                out.append(f"style.{bp}.{name}: not a property the editor sets")
            elif not PROPERTIES[name][1](value):
                out.append(f"style.{bp}.{name}: {str(value)[:40]!r} is not a value it takes")
            elif name in LAYOUT and not layout:
                out.append(f"style.{bp}.{name}: a section's layout, not this block's")
            elif bp == HOVER and name not in HOVER_PROPERTIES:
                out.append(f"style.{bp}.{name}: not what a hover changes ({', '.join(HOVER_PROPERTIES)})")
            elif bp != HOVER and name == "transition":
                out.append(f"style.{bp}.{name}: the {HOVER} state's only")
    return out


def effective(style: dict | None, breakpoint: str) -> dict[str, tuple[object, str]]:
    """What a breakpoint shows: {property: (value, the breakpoint it comes from)}, the narrowest one winning."""
    out: dict[str, tuple[object, str]] = {}
    for key in KEYS[: KEYS.index(breakpoint) + 1]:
        for name, value in ((style or {}).get(key) or {}).items():
            out[name] = (value, key)
    return out


def class_of(seed: str, block_id: str) -> str:
    """The class a styled block's elements carry: letters only, the same for the block on every build."""
    rnd = random.Random(f"{seed}:blockstyle")
    prefix = "".join(rnd.choice(string.ascii_lowercase) for _ in range(rnd.randint(2, 3)))
    return prefix + hashlib.sha256(f"{seed}:{block_id}".encode()).hexdigest()[:6]


def _declarations(props: dict, *, editor: bool = False, unit: int = DEFAULT_SPACE, shadow: str = DEFAULT_SHADOW) -> str:
    out = []
    for name, value in sorted(props.items()):
        if name not in PROPERTIES or not PROPERTIES[name][1](value):
            continue  # never written unchecked, whatever the caller passed
        prop = PROPERTIES[name][0]
        if name == "hidden":
            if value:  # the editor's canvas keeps a hidden block there to select, faded
                out.append("opacity:.35;outline:1px dashed #999" if editor else "display:none")
            continue
        if name == "transition":  # written apart (_hover): it goes on the block itself, under a media query
            continue
        if name == "columns":  # n equal columns; one is a plain stack
            out.append(f"display:grid;grid-template-columns:repeat({value},minmax(0,1fr))")
            continue
        if name == "direction":  # a row or a column (flex): after columns (sorted), so it is what the section is
            out.append(f"display:flex;flex-direction:{value}")
            continue
        if name == "box_shadow":
            value = SHADOWS.get(shadow, SHADOWS[DEFAULT_SHADOW])[value]
        elif isinstance(value, str) and re.fullmatch(_STEP, value):
            value = space(value, unit)
        out.append(f"{prop}:{PRESETS[name][value] if name in PRESETS else value}")
    return ";".join(out)


def css(blocks: list[dict], seed: str, *, editor: bool = False, unit: int = DEFAULT_SPACE,
        shadow: str = DEFAULT_SHADOW) -> str:  # fmt: skip
    """The rules of every styled block, base first, then each breakpoint in its media query (narrower last).
    `editor`: for the Visual Editor's canvas, where a block is a wrapper of its elements (builder editor mode).
    `unit` and `shadow`: the site's spacing unit and shadow depth (its design tokens)."""
    tokens = {"unit": unit if unit in SPACE_UNITS else DEFAULT_SPACE, "shadow": shadow}
    by_bp: dict[str, list[str]] = {k: [] for k in KEYS}
    hover: list[str] = []
    motion: list[str] = []
    for b in walk(blocks):
        style, block_id = b.get("style"), b.get("id")
        if not style or not isinstance(block_id, str) or not ID.match(block_id):
            continue
        if check(style, layout=b.get("type") == CONTAINER):
            continue
        selector = f'[data-ve="{block_id}"]>*' if editor else f".{class_of(seed, block_id)}"
        for key in KEYS:
            decl = _declarations(style.get(key) or {}, editor=editor, **tokens)
            if decl:
                by_bp[key].append(f"{selector}{{{decl}}}")
        hover += _hover(style.get(HOVER) or {}, block_id, selector, editor=editor, **tokens)
        motion += _motion(style.get(HOVER) or {}, selector) if not editor else []
    out = list(by_bp["base"])
    for key, width, _, _ in BREAKPOINTS[1:]:
        if by_bp[key]:
            out.append(f"@media (max-width:{width}px){{{''.join(by_bp[key])}}}")
    out += hover  # after every width: a hover state is over what the width shows
    if motion:
        out.append(f"@media (prefers-reduced-motion:no-preference){{{''.join(motion)}}}")
    return "\n".join(out)


def _hover(props: dict, block_id: str, selector: str, *, editor: bool, **tokens) -> list[str]:
    """The hover state's rule: under the pointer, and with the keyboard's focus on the block or a link in it. On the
    canvas (which gets no pointer) it shows when the editor asks for the state (data-ve-state on the block)."""
    decl = _declarations(props, editor=editor, **tokens)
    if not decl:
        return []
    if editor:
        return [f'[data-ve="{block_id}"][data-ve-state="hover"]>*{{{decl}}}']
    return [f"{selector}:hover,{selector}:focus-visible,{selector}:has(:focus-visible){{{decl}}}"]


def _motion(props: dict, selector: str) -> list[str]:
    duration = _TRANSITION.get(props.get("transition"))
    if not duration or len(props) < 2:  # a transition with nothing to change is nothing
        return []
    return [f"{selector}{{transition:{','.join(f'{p} {duration} ease' for p in _TRANSITIONED)}}}"]


def walk(blocks: list[dict]):
    """Every block, a section before its children, in the page's order."""
    for b in blocks or []:
        yield b
        if b.get("type") == CONTAINER:
            yield from b.get("children") or []


def flat(blocks: list[dict]) -> list[dict]:
    """The page's blocks of content, in reading order: a section's children in its place (what QA, search and the
    structured data read)."""
    return [b for b in walk(blocks) if b.get("type") != CONTAINER]


def styled(block: dict) -> bool:
    return bool(block.get("style")) and isinstance(block.get("id"), str) and bool(ID.match(block["id"]))


def with_ids(blocks: list[dict], revision: int | None, *, _seen: set | None = None, _at: str = "") -> list[dict]:
    """Every block with an id (a section's children too): its own, or one derived from the revision and its place
    (stable until saved). Ids are unique over the whole page."""
    seen = _seen if _seen is not None else {b["id"] for b in walk(blocks) if isinstance(b.get("id"), str)}
    own: set[str] = set()
    out = []
    for i, b in enumerate(blocks):
        b = dict(b)
        bid = b.get("id")
        if not (isinstance(bid, str) and ID.match(bid)) or bid in own:
            n, bid = 0, "b" + hashlib.sha256(f"{revision}:{_at}{i}".encode()).hexdigest()[:8]
            while bid in seen:
                n += 1
                bid = "b" + hashlib.sha256(f"{revision}:{_at}{i}:{n}".encode()).hexdigest()[:8]
            b["id"] = bid
        seen.add(bid)
        own.add(bid)
        if b.get("type") == CONTAINER:
            b["children"] = with_ids(b.get("children") or [], revision, _seen=seen, _at=f"{_at}{i}.")
        out.append(b)
    return out
