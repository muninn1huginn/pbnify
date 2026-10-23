"""The editor's unit of work, the same for every kind of site: {title, description, body} (+ fields of a source).

    document(data, policy, extra)   what the editor sent, checked and normalised (ValidationError otherwise)
    seo_notes(document)             what a search result would show badly (advice, never a refusal)
"""

from django.core.exceptions import ValidationError

from apps.builder.sanitize import Policy, text_of

from .html import normalize

MAX_TITLE = 300
MAX_DESCRIPTION = 1000
MAX_BODY = 2_000_000
TITLE_SHOWN = 60  # characters a search result shows of a title
DESCRIPTION_SHOWN = 160


def document(data: dict, policy: Policy, extra: tuple[str, ...] = ()) -> dict:
    if not isinstance(data, dict):
        raise ValidationError("The page is an object: {title, description, body}")
    title = " ".join(str(data.get("title") or "").split())
    description = " ".join(str(data.get("description") or "").split())
    body = str(data.get("body") or "")
    problems = []
    if not title:
        problems.append("The title is empty")
    if len(title) > MAX_TITLE:
        problems.append(f"The title is longer than {MAX_TITLE} characters")
    if len(description) > MAX_DESCRIPTION:
        problems.append(f"The description is longer than {MAX_DESCRIPTION} characters")
    if len(body) > MAX_BODY:
        problems.append("The page text is too long")
    body = normalize(body, policy)
    if not text_of(body):
        problems.append("The page has no text")
    if problems:
        raise ValidationError(problems)
    out = {"title": title, "description": description, "body": body}
    for name in extra:
        out[name] = " ".join(str(data.get(name) or "").split())
    return out


def seo_notes(doc: dict) -> list[str]:
    notes = []
    if len(doc["title"]) > TITLE_SHOWN:
        notes.append(f"Search results cut the title after about {TITLE_SHOWN} characters")
    if not doc["description"]:
        notes.append("No meta description: search engines will pick a piece of the text")
    elif len(doc["description"]) > DESCRIPTION_SHOWN:
        notes.append(f"Search results cut the description after about {DESCRIPTION_SHOWN} characters")
    return notes
