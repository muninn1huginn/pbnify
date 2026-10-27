"""Images of the site's library (apps.aigen.MediaAsset) in the pages of a restored or migrated site.

In a page's saved text a library image is the console's address of it (/api/ai-generator/media/<id>/file/), which
the editor shows as it is. A build (apps.cms.overlay) and the Content preview show the site's own copy instead,
media/<hash>.<ext> (aigen.media.site_path), by an address relative to the page as every address of a restored page
is, and a build gets the file. The rest of the image (its size, alt text, class) is the page's.

An image is published only when it is the site's and its rights are shown (MediaAsset.rights_problems): publishing
a draft that shows another is refused, a build that would show one fails (rights can expire).
"""

import posixpath
import re
from pathlib import Path

from django.core.exceptions import ValidationError

from apps.builder.files import OutsideSite, inside

EDITOR_SRC = re.compile(r"""(<img\b[^>]*?\ssrc\s*=\s*["'])/api/ai-generator/media/(\d+)/file/(["'])""", re.I)


def ids(text: str) -> set[int]:
    return {int(m.group(2)) for m in EDITOR_SRC.finditer(text or "")}


def assets(site, text: str) -> dict:
    """The site's library images the text shows, by id (an id of no image of the site is not among them)."""
    from apps.aigen.models import MediaAsset

    wanted = ids(text)
    return {a.pk: a for a in MediaAsset.objects.filter(site=site, pk__in=wanted)} if wanted else {}


def problems(site, text: str, found: dict | None = None) -> list[str]:
    """Why the text's library images may not be published (empty: they may); `found`: assets(site, text) already."""
    found = assets(site, text) if found is None else found
    out = [f"Image {i}: not in this site's library" for i in sorted(ids(text) - found.keys())]
    for a in found.values():
        out += [f"Image {a.filename}: {p}" for p in a.rights_problems(site.domain.name)]
    return out


def foreign(site, text: str) -> None:
    """A saved text may show only images of the site's own library."""
    if missing := sorted(ids(text) - assets(site, text).keys()):
        raise ValidationError(f"Image {missing[0]} is not in this site's library")


def localized(site, rel: str, text: str) -> tuple[str, list, list[str]]:
    """The page (`rel` in the site) with its library images at the site's copies: (text, the assets, problems)."""
    from apps.aigen.media import site_path

    if not ids(text):
        return text, [], []
    found = assets(site, text)
    folder = posixpath.dirname(rel) or "."

    def local(m):
        asset = found.get(int(m.group(2)))
        if asset is None:
            return m.group(0)
        return m.group(1) + posixpath.relpath(site_path(asset), folder) + m.group(3)

    return EDITOR_SRC.sub(local, text), list(found.values()), problems(site, text, found)


def file_for(site, rel: str) -> Path | None:
    """The library file a page of the Content preview asks for at `rel` ("media/<hash>.<ext>"), if it is the site's."""
    from apps.aigen.media import site_path
    from apps.aigen.models import MediaAsset

    m = re.fullmatch(r"media/([0-9a-f]{16})\.[a-z]+", rel)
    if m is None:
        return None
    for asset in MediaAsset.objects.filter(site=site, sha256__startswith=m.group(1)):
        if site_path(asset) == rel:
            return Path(asset.path)
    return None


def copy(root: Path, shown: list) -> tuple[list[str], list[str]]:
    """The images' files into a build: (written, problems). A file the site has already at that name is kept when it
    is the same image, and is a problem when it is not (it is never overwritten)."""
    from apps.aigen.media import site_path

    written, out = [], []
    for asset in {a.pk: a for a in shown}.values():
        rel = site_path(asset)
        try:
            target = inside(root, rel)
        except OutsideSite:  # a media/ link to elsewhere in the archive
            out.append(f"image {asset.filename}: {rel} is not a file of the site")
            continue
        blob = Path(asset.path).read_bytes()
        if target.exists():
            if not target.is_file() or target.read_bytes() != blob:
                out.append(f"image {asset.filename}: the site has another file at {rel}")
            continue
        target.parent.mkdir(parents=True, exist_ok=True)
        target.write_bytes(blob)
        written.append(rel)
    return written, out
