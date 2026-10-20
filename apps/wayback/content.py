"""What a restored site needs: pages and the things pages are made of. Nothing else is downloaded.

Kinds are decided from the CDX mimetype and the URL extension (archive mimetypes are often wrong or
"unk", so the extension wins when it is known). Documents (PDF, office files) are opt-in per plan;
media, archives and executables are never downloaded: they are not part of a page and are what makes
a naive mirror slow and huge.
"""

from pathlib import PurePosixPath
from urllib.parse import urlsplit

PAGE, STYLE, SCRIPT, IMAGE, FONT, DOCUMENT, OTHER = "page", "style", "script", "image", "font", "document", "other"

SITE_KINDS = {PAGE, STYLE, SCRIPT, IMAGE, FONT}

_EXTENSIONS = {
    PAGE: ".html .htm .xhtml .shtml .shtm .php .php3 .php4 .php5 .phtml .asp .aspx .jsp .jspx .cfm .cgi .pl "
    ".do .action",
    STYLE: ".css",
    SCRIPT: ".js .mjs",
    IMAGE: ".png .jpg .jpeg .gif .webp .svg .ico .bmp .avif",
    FONT: ".woff .woff2 .ttf .otf .eot",
    DOCUMENT: ".pdf .doc .docx .xls .xlsx .ppt .pptx .odt .rtf .txt",
    # media, archives, executables, feeds/data: never part of a page
    OTHER: ".mp4 .m4v .mov .avi .wmv .flv .webm .mkv .mpg .mpeg .mp3 .wav .ogg .m4a .wma .zip .rar .7z .gz "
    ".tgz .tar .bz2 .exe .msi .dmg .iso .bin .apk .swf .jar .xml .rss .atom .json .csv",
}
EXT_KIND = {ext: kind for kind, exts in _EXTENSIONS.items() for ext in exts.split()}


def kind_of(url: str, mimetype: str = "") -> str:
    try:
        ext = PurePosixPath(urlsplit(url if "://" in url else "http://" + url).path).suffix.lower()
    except ValueError:
        ext = ""
    if ext in EXT_KIND:
        return EXT_KIND[ext]
    mime = (mimetype or "").split(";")[0].strip().lower()
    if mime in ("text/html", "application/xhtml+xml"):
        return PAGE
    if mime == "text/css":
        return STYLE
    if "javascript" in mime or mime == "application/ecmascript":
        return SCRIPT
    if mime.startswith("image/"):
        return IMAGE
    if mime.startswith("font/") or mime in (
        "application/font-woff",
        "application/x-font-ttf",
        "application/vnd.ms-fontobject",
    ):
        return FONT
    if mime in ("application/pdf", "application/msword", "text/plain") or "officedocument" in mime:
        return DOCUMENT
    if not ext and mime in ("", "unk", "warc/revisit"):
        return PAGE  # extension-less path with unknown type: almost always a page (/about/)
    return OTHER


def allowed_kinds(include_documents: bool) -> set[str]:
    return SITE_KINDS | ({DOCUMENT} if include_documents else set())


def is_wanted_content(url: str, mimetype: str, length: int | None, *, include_documents: bool, max_bytes: int) -> bool:
    if kind_of(url, mimetype) not in allowed_kinds(include_documents):
        return False
    # CDX "length" is the compressed WARC record size: a lower bound of the payload, good enough to skip giants.
    return not (length and length > max_bytes)
