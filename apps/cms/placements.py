"""The link placements a page carries. They are not part of its content: Link Placement adds them to every build,
on top of the content (apps.linkplacement.overlay), so taking one out (Unpublish) never needs the content edited.
The editor therefore shows them as a note, and its preview adds them where the site will have them."""

from apps.linkplacement import markup
from apps.linkplacement.models import Placement

from . import restored


def live(site):
    return (Placement.objects.filter(donor_site=site, in_site=True, published_revision__isnull=False)
            .select_related("published_revision", "acceptor").order_by("published_at", "pk"))  # fmt: skip


def _file(change: dict) -> str:
    return change["file"] if change["kind"] == "insert" else restored.file_of(change["path"])


def on_page(site, path: str) -> list[dict]:
    rel = restored.file_of(path)
    return [{"id": p.pk, "anchor": p.anchor_text, "url": p.acceptor.target_url,
             "kind": p.published_revision.change["kind"]}
            for p in live(site) if _file(p.published_revision.change) == rel]  # fmt: skip


def with_placements(site, rel: str, text: str) -> str:
    """A restored page as the site will serve it: its links inserted (new pages of placements are not previewed)."""
    for p in live(site):
        change = p.published_revision.change
        if change["kind"] == "insert" and change["file"] == rel:
            try:
                text, _ = markup.insert_block(text, change)
            except ValueError:
                continue
    return text
