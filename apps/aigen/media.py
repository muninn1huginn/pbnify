"""Media for AI sites: the library (uploads), licensed stock and image generation behind one interface.

Every image is sniffed by its bytes (JPEG, PNG, WebP, GIF only: SVG and anything that is markup is refused),
its metadata is removed at the container level (EXIF/XMP/comments/text chunks: GPS, camera, author fields),
and it is stored under a content hash. The original's pixels are kept; a site shows it with narrower WebP copies
for smaller screens (variants: made once from the original, beside it, and copied with it into a release). Rights
are reviewed per asset (models.MediaAsset); a release cannot contain an asset whose rights are not shown.
"""

import hashlib
import io
import os
import struct
from dataclasses import dataclass
from pathlib import Path

from django.conf import settings
from django.core.exceptions import ValidationError
from django.utils import timezone

from apps.core.models import AuditLog

from .models import MediaAsset

MAX_BYTES = 5 * 1024 * 1024
VARIANT_WIDTHS = (480, 960, 1440, 1920)  # a site's srcset: the ones narrower than the original
VARIANT_QUALITY = 80
MAX_SIDE = 8000
EXT = {"image/jpeg": "jpg", "image/png": "png", "image/webp": "webp", "image/gif": "gif"}


def sniff(data: bytes) -> tuple[str, int, int]:
    """(mime, width, height) from the bytes themselves; anything else is refused."""
    head = data[:64].lstrip().lower()
    if head.startswith((b"<", b"<?xml", b"<svg", b"<!doctype", b"<html")):
        raise ValidationError("Markup (SVG/HTML) is not accepted as an image")
    if data[:8] == b"\x89PNG\r\n\x1a\n" and data[12:16] == b"IHDR":
        w, h = struct.unpack(">II", data[16:24])
        return "image/png", w, h
    if data[:6] in (b"GIF87a", b"GIF89a"):
        w, h = struct.unpack("<HH", data[6:10])
        return "image/gif", w, h
    if data[:4] == b"RIFF" and data[8:12] == b"WEBP":
        return "image/webp", *_webp_size(data)
    if data[:3] == b"\xff\xd8\xff":
        return "image/jpeg", *_jpeg_size(data)
    raise ValidationError("Only JPEG, PNG, WebP or GIF images")


def _jpeg_size(data: bytes) -> tuple[int, int]:
    i = 2
    while i + 9 < len(data):
        if data[i] != 0xFF:
            break
        marker = data[i + 1]
        length = struct.unpack(">H", data[i + 2 : i + 4])[0]
        if marker in (0xC0, 0xC1, 0xC2, 0xC3, 0xC5, 0xC6, 0xC7, 0xC9, 0xCA, 0xCB, 0xCD, 0xCE, 0xCF):
            h, w = struct.unpack(">HH", data[i + 5 : i + 9])
            return w, h
        i += 2 + length
    raise ValidationError("A broken JPEG")


def _webp_size(data: bytes) -> tuple[int, int]:
    chunk = data[12:16]
    if chunk == b"VP8X":
        return 1 + int.from_bytes(data[24:27], "little"), 1 + int.from_bytes(data[27:30], "little")
    if chunk == b"VP8 ":
        w, h = struct.unpack("<HH", data[26:30])
        return w & 0x3FFF, h & 0x3FFF
    if chunk == b"VP8L":
        bits = int.from_bytes(data[21:25], "little")
        return (bits & 0x3FFF) + 1, ((bits >> 14) & 0x3FFF) + 1
    raise ValidationError("A broken WebP")


def strip_metadata(data: bytes, mime: str) -> bytes:
    """Drop EXIF/XMP/ICC-free metadata segments and text chunks; the pixels are untouched."""
    if mime == "image/jpeg":
        out, i = bytearray(data[:2]), 2
        while i + 4 <= len(data) and data[i] == 0xFF:
            marker = data[i + 1]
            if marker == 0xDA:  # start of scan: the rest is image data
                out += data[i:]
                return bytes(out)
            length = struct.unpack(">H", data[i + 2 : i + 4])[0]
            segment = data[i : i + 2 + length]
            if not (0xE1 <= marker <= 0xEF or marker == 0xFE):  # APP1..APP15 (EXIF, XMP, …) and comments go
                out += segment
            i += 2 + length
        out += data[i:]
        return bytes(out)
    if mime == "image/png":
        out, i = bytearray(data[:8]), 8
        while i + 8 <= len(data):
            length = struct.unpack(">I", data[i : i + 4])[0]
            kind = data[i + 4 : i + 8]
            chunk = data[i : i + 12 + length]
            if kind not in (b"tEXt", b"iTXt", b"zTXt", b"eXIf", b"tIME"):
                out += chunk
            i += 12 + length
        return bytes(out)
    if mime == "image/webp":
        out, i = bytearray(), 12
        while i + 8 <= len(data):
            kind = data[i : i + 4]
            length = struct.unpack("<I", data[i + 4 : i + 8])[0]
            chunk = data[i : i + 8 + length + (length & 1)]
            if kind not in (b"EXIF", b"XMP "):
                out += chunk
            i += 8 + length + (length & 1)
        if out[:4] == b"VP8X":  # the extended header's EXIF/XMP flags must match what is left
            out[8] &= ~(0x08 | 0x04) & 0xFF
        return b"RIFF" + struct.pack("<I", len(out) + 4) + b"WEBP" + bytes(out)
    return data  # GIF: no metadata worth the parsing


def media_root() -> Path:
    return Path(settings.AIGEN_MEDIA_ROOT)


def site_path(asset: MediaAsset) -> str:
    """The image's file in a site that shows it ("media/<hash>.<ext>"; its copies beside it, see variants)."""
    return f"media/{asset.sha256[:16]}.{asset.path.rsplit('.', 1)[-1]}"


def variants(asset: MediaAsset) -> list[dict]:
    """The asset's narrower copies, [{width, height, path}] widest last: WebP, each made once from the original and
    kept beside it under the original's hash and its width (so a release rebuilt copies the same bytes). None for a
    GIF (it may be animated) or an image no wider than the narrowest."""
    if asset.mime == "image/gif":
        return []
    out = []
    for width in (w for w in VARIANT_WIDTHS if w < asset.width):
        height = max(1, round(asset.height * width / asset.width))
        target = Path(asset.path).with_name(f"{asset.sha256}-{width}w.webp")
        if not target.exists():  # written aside, then renamed: two builds at once never read half a file
            tmp = target.with_name(f".{target.name}.{os.getpid()}.tmp")
            tmp.write_bytes(_resized(Path(asset.path).read_bytes(), width, height))
            os.replace(tmp, target)
        out.append({"width": width, "height": height, "path": str(target)})
    return out


def _resized(data: bytes, width: int, height: int) -> bytes:
    from PIL import Image

    with Image.open(io.BytesIO(data)) as im:
        im = im.convert("RGBA" if "A" in im.mode or "transparency" in im.info else "RGB")
        buf = io.BytesIO()
        im.resize((width, height), Image.Resampling.LANCZOS).save(buf, "WEBP", quality=VARIANT_QUALITY, method=6)
        return buf.getvalue()


def ingest(site, data: bytes, filename: str, user, **fields) -> MediaAsset:
    if len(data) > MAX_BYTES:
        raise ValidationError(f"Images up to {MAX_BYTES // 1024 // 1024} MB")
    mime, width, height = sniff(data)
    if not (0 < width <= MAX_SIDE and 0 < height <= MAX_SIDE):
        raise ValidationError(f"Image sides must be 1–{MAX_SIDE} px")
    clean = strip_metadata(data, mime)
    digest = hashlib.sha256(clean).hexdigest()
    target = media_root() / digest[:2] / f"{digest}.{EXT[mime]}"
    target.parent.mkdir(parents=True, exist_ok=True)
    if not target.exists():
        target.write_bytes(clean)
    asset = MediaAsset.objects.create(
        site=site,
        filename=Path(filename).name[:200] or f"image.{EXT[mime]}",
        path=str(target),
        sha256=digest,
        mime=mime,
        width=width,
        height=height,
        size=len(clean),
        created_by=user,
        **fields,
    )
    AuditLog.record(
        AuditLog.Kind.CONFIG,
        asset,
        actor=user,
        action="aigen_media_added",
        source=asset.source_kind,
        license=asset.license,
        sha256=digest,
    )
    return asset


def review(asset: MediaAsset, user, *, approve: bool, notes: str = "") -> MediaAsset:
    """An approver confirms (or refuses) the right to use the asset as described."""
    from .services import can_approve

    if not can_approve(user):
        raise ValidationError("Confirming image rights needs the approve permission")
    if approve:
        problems = [
            p for p in asset.rights_problems(asset.site.domain.name) if p != "rights not confirmed by an approver"
        ]
        if problems:
            raise ValidationError(problems)
        asset.status, asset.rights_confirmed_by, asset.rights_confirmed_at = (
            MediaAsset.Status.APPROVED,
            user,
            timezone.now(),
        )
    else:
        asset.status, asset.rights_confirmed_by, asset.rights_confirmed_at = MediaAsset.Status.REJECTED, None, None
    asset.notes = notes or asset.notes
    asset.save()
    AuditLog.record(
        AuditLog.Kind.APPROVAL,
        asset,
        actor=user,
        action="aigen_media_" + ("approved" if approve else "rejected"),
        license=asset.license,
    )
    return asset


def uses(asset: MediaAsset) -> list[str]:
    """Where the image is still shown: the site's pages as they are now (archived ones too: they may come back) and
    every release not superseded (a built preview, the approved one, the live one: a redeploy copies its files);
    a restored or migrated site's: the drafts and the published edits of its pages (apps.cms.images)."""
    from apps.cms import images
    from apps.cms.ai import AiSource
    from apps.cms.models import ContentPage

    from .models import GeneratedPage, PageRevision, SiteRelease

    out, pages = [], list(GeneratedPage.objects.filter(site=asset.site).select_related("current_revision", "run"))
    showing = [
        p
        for p in pages
        if p.current_revision and any(m.get("asset") == asset.pk for m in page_images(p.current_revision.content))
    ]
    if showing:  # a page's address is worked out among all of the site's (an article under its category)
        src = AiSource(asset.site)
        paths = src._paths(src._all())
        out += [f"page {paths.get(p.pk) or p.path}" for p in showing]
    edited = ContentPage.objects.filter(site=asset.site).select_related("current_revision", "published_revision")
    for page in edited:
        revisions = {r for r in (page.current_revision, page.published_revision) if r is not None}
        if any(asset.pk in images.ids(r.document.get("body") or "") for r in revisions):
            out.append(f"page {page.path}")
    releases = SiteRelease.objects.filter(run__site=asset.site).exclude(status=SiteRelease.Status.SUPERSEDED)
    for release in releases:
        ids = [p.get("revision") for p in release.manifest.get("pages") or []]
        revisions = PageRevision.objects.filter(pk__in=[i for i in ids if isinstance(i, int)])
        if any(m.get("asset") == asset.pk for r in revisions for m in page_images(r.content)):
            out.append(f"release {release.number} ({release.get_status_display().lower()})")
    return out


def delete(asset: MediaAsset, user) -> None:
    """The image out of the library: only one no page and no release in use shows. Its file goes when no other
    entry (another site's upload of the same bytes) shares it. An old revision that showed it, restored, says the
    image is missing (QA), as for any image gone."""
    if where := uses(asset):
        raise ValidationError(f"Still shown: {', '.join(where[:10])}. Take it off those pages first")
    path, digest = asset.path, asset.sha256
    AuditLog.record(AuditLog.Kind.CONFIG, asset, actor=user, action="aigen_media_deleted", sha256=digest,
                    filename=asset.filename, license=asset.license)  # fmt: skip
    asset.delete()
    if not MediaAsset.objects.filter(path=path).exists():
        Path(path).unlink(missing_ok=True)
        for copy in Path(path).parent.glob(f"{digest}-*w.webp"):
            copy.unlink(missing_ok=True)


def page_images(content: dict) -> list[dict]:
    """Every image a page shows: its media (hero, inline: {asset, placement, alt, caption}) and its image blocks
    in the flow of its text (a section's too), as {asset, alt, caption, placement: "block"}."""
    from apps.builder.blockstyle import walk

    from .validation import IMAGE

    items = [m for m in content.get("media") or [] if isinstance(m, dict)]
    blocks = [{"asset": b.get("asset"), "alt": b.get("alt") or "", "caption": b.get("caption") or "",
               "placement": "block"} for b in walk(content.get("blocks") or []) if b.get("type") == IMAGE]  # fmt: skip
    return items + blocks


def check_media(content: dict, site, locale: str) -> list[tuple[str, str]]:
    """(severity, message) for the images of one page revision (its media and its image blocks)."""
    issues = []
    if not isinstance(content.get("media") or [], list):
        return [("blocker", "media must be a list")]
    items = page_images(content)
    assets = {a.pk: a for a in MediaAsset.objects.filter(pk__in=[m.get("asset") for m in items
                                                                 if isinstance(m.get("asset"), int)])}  # fmt: skip
    for m in items:
        asset = assets.get(m.get("asset")) if isinstance(m, dict) else None
        if asset is None or asset.site_id != site.pk:
            issues.append(
                ("blocker", f"Image {m.get('asset') if isinstance(m, dict) else m}: not in this site's library")
            )
            continue
        if not (m.get("alt") or "").strip():
            issues.append(("blocker", f"Image {asset.filename}: alt text is required ({locale})"))
        for problem in asset.rights_problems(site.domain.name):
            issues.append(("blocker", f"Image {asset.filename}: {problem}"))
        if m.get("placement") not in ("hero", "inline", "block"):
            issues.append(("blocker", f"Image {asset.filename}: placement is hero or inline"))
    return issues


# --- stock and generation adapters ---------------------------------------------------------------------


@dataclass
class Candidate:
    id: str
    preview_url: str
    license: str
    attribution: str
    proof_url: str
    width: int
    height: int


class StockAdapter:
    name = "base"

    def search(self, query: str) -> list[Candidate]:
        raise NotImplementedError

    def fetch(self, candidate_id: str) -> tuple[bytes, Candidate]:
        raise NotImplementedError


class ImageGenerator:
    name = "base"

    def generate(self, prompt: str) -> bytes:
        raise NotImplementedError


def _png(width: int, height: int, rgb: tuple[int, int, int]) -> bytes:
    import zlib

    raw = b"".join(b"\x00" + bytes(rgb) * width for _ in range(height))

    def chunk(kind, body):
        return struct.pack(">I", len(body)) + kind + body + struct.pack(">I", zlib.crc32(kind + body) & 0xFFFFFFFF)

    ihdr = struct.pack(">IIBBBBB", width, height, 8, 2, 0, 0, 0)
    return b"\x89PNG\r\n\x1a\n" + chunk(b"IHDR", ihdr) + chunk(b"IDAT", zlib.compress(raw)) + chunk(b"IEND", b"")


class FakeStock(StockAdapter):
    """For tests and stands: solid-colour images with a stock licence and a proof URL."""

    name = "fake-stock"

    def search(self, query: str) -> list[Candidate]:
        return [
            Candidate(
                id=f"{query}-{i}",
                preview_url=f"https://stock.example/{query}-{i}.png",
                license="stock",
                attribution=f"Photo {i} / Example Stock",
                proof_url=f"https://stock.example/licence/{query}-{i}",
                width=64,
                height=48,
            )
            for i in range(1, 4)
        ]

    def fetch(self, candidate_id: str) -> tuple[bytes, Candidate]:
        query, _, i = candidate_id.rpartition("-")
        cand = next(c for c in self.search(query) if c.id == candidate_id)
        return _png(64, 48, (40 * int(i) % 255, 120, 160)), cand


class FakeGenerator(ImageGenerator):
    name = "fake-generator"

    def generate(self, prompt: str) -> bytes:
        seed = hashlib.sha256(prompt.encode()).digest()
        return _png(64, 64, (seed[0], seed[1], seed[2]))


def stock_adapter() -> StockAdapter | None:
    return FakeStock() if settings.AIGEN_STOCK_PROVIDER == "fake" else None


def image_generator() -> ImageGenerator | None:
    return FakeGenerator() if settings.AIGEN_IMAGE_PROVIDER == "fake" else None
