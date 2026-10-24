"""Response templates: what a page an answering action responds with looks like, and how it gets into Caddy.

A template's versions are immutable; configs are generated from the current one, so editing a template or
rolling it back makes the sites that use it pending, and servers get it through an apply like any policy
change. The body is inlined into the site's own snippet (a Caddyfile heredoc inside the action's `handle`),
so `caddy validate`, the batch write, the health check and the rollback all cover it with no extra files.

Caddy would otherwise read parts of a body: `{name}` placeholders ({env.*}, {http.request.*}: a page could leak
the server's environment or reflect the request). Snippets are always imported (the node's Caddyfile:
`import /etc/caddy/sites/*.caddy`); the import consumes one backslash before a brace and the response's
placeholder replacer another, so every brace goes in as `\\\\{` and reaches the client as `{`. `{$VAR}` is
refused: the Caddyfile parser substitutes environment variables before anything else.
"""

import hashlib
import re
from dataclasses import dataclass, field

from django.db import transaction
from django.db.models import F

from .models import ACTION_STATUS, ResponseTemplate, ResponseTemplateVersion

MAX_BODY_BYTES = 64 * 1024
MAX_HEADERS = 20
HEADER_NAME = re.compile(r"^[A-Za-z0-9][A-Za-z0-9-]{0,63}$")
# The site's security headers (apps.deploy.caddy.security_headers) are set after the template's and would win;
# the rest are the server's to set. Retry-After comes from the rule (429/503).
RESERVED_HEADERS = {
    "content-length", "transfer-encoding", "connection", "keep-alive", "upgrade", "te", "trailer", "date",
    "server", "set-cookie", "location", "strict-transport-security", "x-frame-options", "x-content-type-options",
    "referrer-policy", "permissions-policy", "cross-origin-opener-policy", "retry-after", "content-encoding",
}  # fmt: skip
# The template answers with its own CSP: its inline CSS must render, nothing else may load or run.
TEMPLATE_CSP = "default-src 'none'; style-src 'unsafe-inline'; img-src data:; base-uri 'none'; form-action 'none'; frame-ancestors 'none'"  # noqa: E501
DEFAULT_HEADERS = {"Content-Type": "text/html; charset=utf-8", "Content-Security-Policy": TEMPLATE_CSP,
                   "Cache-Control": "no-store"}  # fmt: skip


class InvalidTemplate(ValueError):
    pass


@dataclass(frozen=True)
class TemplateRef:
    """The current version of a template, as the policy renders and checks it."""

    template_id: int
    version_id: int
    number: int
    name: str
    status: int
    body: str
    headers: dict = field(default_factory=dict, hash=False, compare=False)

    @property
    def key(self) -> str:
        return f"{self.template_id}v{self.number}"

    @property
    def body_sha256(self) -> str:
        return hashlib.sha256(self.body.encode()).hexdigest()

    @property
    def response_headers(self) -> dict:
        """What the response carries besides the site's own security headers: defaults, then the template's."""
        lowered = {k.lower() for k in self.headers}
        return {**{k: v for k, v in DEFAULT_HEADERS.items() if k.lower() not in lowered}, **self.headers}


def compose(html: str, css: str = "") -> str:
    """The body as served: line breaks normalized, the CSS in a <style> in the head (or first, without one)."""
    html = html.replace("\r\n", "\n").replace("\r", "\n").rstrip("\n")
    css = css.replace("\r\n", "\n").replace("\r", "\n").strip("\n")
    if not css:
        return html
    style = f"<style>\n{css}\n</style>"
    head_end = re.search(r"</head\s*>", html, re.IGNORECASE)
    if head_end:
        return f"{html[: head_end.start()]}{style}\n{html[head_end.start() :]}"
    return f"{style}\n{html}"


def validate_content(html: str, css: str, headers: dict) -> dict:
    """Refuse what Caddy would read instead of serving, what would not fit in a config, and headers the server
    owns. Returns the headers cleaned (names as given, values stripped)."""
    if not html.strip():
        raise InvalidTemplate("The template has no HTML")
    body = compose(html, css)
    if len(body.encode()) > MAX_BODY_BYTES:
        raise InvalidTemplate(f"The page is over {MAX_BODY_BYTES // 1024} KiB: it is inlined in every site's config")
    if "{$" in body:
        raise InvalidTemplate("“{$” is read by Caddy as an environment variable: write it another way")
    if "\x00" in body:
        raise InvalidTemplate("The page contains a NUL character")
    if not isinstance(headers, dict):
        raise InvalidTemplate("Headers are a name → value map")
    if len(headers) > MAX_HEADERS:
        raise InvalidTemplate(f"At most {MAX_HEADERS} headers")
    clean, seen = {}, set()
    for name, value in headers.items():
        name, value = str(name).strip(), str(value).strip()
        if not HEADER_NAME.match(name):
            raise InvalidTemplate(f"“{name}” is not a header name (letters, digits and dashes)")
        if name.lower() in RESERVED_HEADERS:
            raise InvalidTemplate(f"{name} is set by the server or the site, not by a template")
        if name.lower() in seen:
            raise InvalidTemplate(f"{name} is given twice")
        if not value or len(value) > 512 or not value.isprintable() or any(c in value for c in '"`{}\\'):
            raise InvalidTemplate(f"{name}: a printable value up to 512 characters, without quotes, braces "
                                  "or backslashes")  # fmt: skip
        seen.add(name.lower())
        clean[name] = value
    return clean


def ref(version: ResponseTemplateVersion) -> TemplateRef:
    t = version.template
    return TemplateRef(t.pk, version.pk, version.number, t.name, t.status, compose(version.html, version.css),
                       dict(version.headers or {}))  # fmt: skip


# --- Caddy ----------------------------------------------------------------------------------------------
def heredoc(body: str, status: int, indent: str) -> str:
    """`respond <<MARK … MARK status` with every line at `indent` (Caddy strips the marker's indentation), for a
    snippet that is imported (see the module docstring)."""
    escaped = body.replace("{", "\\\\{").replace("}", "\\\\}")
    mark = "PBNIFY_" + hashlib.sha256(body.encode()).hexdigest()[:10].upper()
    while mark in body:  # a body that quotes its own marker: take a longer one
        mark += "_"
    lines = "".join(f"{indent}{line}\n" for line in escaped.split("\n"))
    return f"{indent}respond <<{mark}\n{lines}{indent}{mark} {status}\n"


def header_lines(template: TemplateRef, indent: str) -> str:
    return "".join(f'{indent}header {name} "{value}"\n' for name, value in template.response_headers.items())


# --- versions -------------------------------------------------------------------------------------------
@transaction.atomic
def save_version(template: ResponseTemplate, *, html: str, css: str = "", headers: dict | None = None,
                 note: str = "", actor=None) -> ResponseTemplateVersion:  # fmt: skip
    """A new version from this content, made current. Same content as the current one: nothing changes."""
    headers = validate_content(html, css, headers or {})
    template = ResponseTemplate.objects.select_for_update().get(pk=template.pk)
    current = template.current
    if current and (current.html, current.css, current.headers) == (html, css, headers):
        return current
    last = template.versions.order_by("-number").values_list("number", flat=True).first() or 0
    version = ResponseTemplateVersion.objects.create(template=template, number=last + 1, html=html, css=css,
                                                     headers=headers, note=note[:200], created_by=actor)  # fmt: skip
    template.current = version
    template.save(update_fields=["current", "updated_at"])
    return version


def rollback(template: ResponseTemplate, number: int, actor=None) -> ResponseTemplateVersion:
    """Make an earlier version's content current again, as a new version: history only ever grows."""
    old = template.versions.get(number=number)
    return save_version(template, html=old.html, css=old.css, headers=old.headers, note=f"rollback to v{number}",
                        actor=actor)  # fmt: skip


@transaction.atomic
def make_default(template: ResponseTemplate, is_default: bool) -> None:
    # two admins making two pages the default at once: the second waits, then replaces the first (no
    # IntegrityError from the one-default-per-status constraint)
    list(ResponseTemplate.objects.select_for_update().filter(status=template.status))
    if is_default:
        ResponseTemplate.objects.filter(status=template.status, is_default=True).exclude(pk=template.pk).update(
            is_default=False
        )
    ResponseTemplate.objects.filter(pk=template.pk).update(is_default=is_default)
    template.is_default = is_default


def defaults() -> dict[int, TemplateRef]:
    """{status: the default template's current version} in one query."""
    rows = ResponseTemplateVersion.objects.filter(template__is_default=True, template__current_id=F("id"))
    return {v.template.status: ref(v) for v in rows.select_related("template")}


def current_refs(template_ids) -> dict[int, TemplateRef]:
    """{template id: its current version} for these templates, in one query."""
    rows = ResponseTemplateVersion.objects.filter(template_id__in=set(template_ids), template__current_id=F("id"))
    return {v.template_id: ref(v) for v in rows.select_related("template")}


def template_statuses() -> list[dict]:
    """The statuses templates exist for, and the action that answers each."""
    by_status = {code: action for action, code in ACTION_STATUS.items()}
    return [{"value": v, "label": label, "action": by_status.get(v)} for v, label in ResponseTemplate.Status.choices]
