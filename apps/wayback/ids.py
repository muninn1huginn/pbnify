"""URL normalisation and local file ids.

Ported (with changes) from wmd-straw by StrawberryMaster & contributors, MIT licence:
https://github.com/StrawberryMaster/wayback-machine-downloader (sanitize_and_prepare_id,
local_path_for_file_id, normalize_path_for_local). Additions: www/http(s) de-duplication and
dropping of tracking/session query parameters, as required by spec 5.5.
"""

import hashlib
import re
from pathlib import PurePosixPath
from urllib.parse import parse_qsl, unquote, urlencode, urlsplit

# Query parameters that never change page content: dropped before de-duplication.
IGNORED_QUERY_PARAMS = re.compile(
    r"^(utm_\w+|fbclid|gclid|yclid|mc_\w+|_ga|ref|replytocom|phpsessid|sid|sessionid|jsessionid|PHPSESSID|s|amp)$",
    re.I,
)
SERVER_SIDE_EXTS = {
    ".php", ".php3", ".phtml", ".asp", ".aspx", ".ashx", ".asmx", ".asa",
    ".jsp", ".jspx", ".do", ".action", ".cgi", ".pl", ".py", ".cfm", ".shtml",
}  # fmt: skip
HTML_EXTS = {".html", ".htm", ".xhtml", ".shtm"} | SERVER_SIDE_EXTS
UNSAFE_SEGMENT_CHARS = re.compile(r'[:*?"<>|\\]')


def host_key(host: str) -> str:
    host = (host or "").lower().rstrip(".")
    return host[4:] if host.startswith("www.") else host


def split_url(url: str):
    if not re.match(r"^https?://", url, re.I):
        url = "http://" + url
    return urlsplit(url)


def clean_query(query: str) -> str:
    pairs = [(k, v) for k, v in parse_qsl(query, keep_blank_values=True) if not IGNORED_QUERY_PARAMS.match(k)]
    return urlencode(sorted(pairs))


def path_and_query(url: str) -> str:
    """'http://www.x.com/a/b?q=1&utm_source=z' -> 'a/b?q=1' (leading slash removed)."""
    try:
        parts = split_url(url)
    except ValueError:
        return re.sub(r"^https?://[^/]+/?", "", url, flags=re.I)
    path = parts.path or ""
    query = clean_query(parts.query)
    return (path + (f"?{query}" if query else "")).lstrip("/")


def file_id_for(url: str) -> str:
    """Stable, filesystem-safe id; '' is the site root."""
    raw = path_and_query(url)
    if not raw:
        return ""
    original = raw
    # percent-decode until stable (handles double encoding)
    for _ in range(5):
        decoded = unquote(raw)
        if decoded == raw:
            break
        raw = decoded
    raw = re.sub(r"<!--+", "", raw)
    raw = re.sub(r"[\x00-\x1f]", "", raw)
    path_part, _, query_part = raw.partition("?")
    if query_part:
        digest = hashlib.sha256(query_part.encode()).hexdigest()[:12]
        if "." in PurePosixPath(path_part).name:
            pre, _, post = path_part.rpartition(".")
            path_part = f"{pre}__q{digest}.{post}"
        else:
            path_part = f"{path_part}__q{digest}"
    raw = re.sub(r"/+", "/", path_part).lstrip("/")
    segments = []
    for seg in raw.split("/"):
        seg = UNSAFE_SEGMENT_CHARS.sub(lambda m: f"%{ord(m.group()):02X}", seg)
        if seg in ("", ".", ".."):
            seg = "_"
        segments.append(seg)
    if raw.endswith("/") and segments and segments[-1] == "_":
        segments.pop()
        # "a/b/" and "a/b" are the same page; keep the slash only when needed ("v1.2/" is a directory)
        if segments and PurePosixPath(segments[-1]).suffix:
            segments[-1] += "/"
    result = "/".join(segments)
    return result or f"file__{hashlib.sha1(original.encode()).hexdigest()[:10]}"


def local_relpath(file_id: str) -> str:
    """file id -> path inside the output dir; directories and extension-less paths get index.html."""
    if file_id == "":
        return "index.html"
    if file_id.endswith("/"):
        return file_id + "index.html"
    last = file_id.rsplit("/", 1)[-1]
    ext = PurePosixPath(last).suffix.lower()
    if not ext or ext in SERVER_SIDE_EXTS:
        # /about -> about/index.html ; /page.php -> page.php/index.html so it is served as HTML by Caddy
        return f"{file_id}/index.html"
    return file_id


def is_html_path(file_id: str, mimetype: str = "") -> bool:
    if mimetype:
        return mimetype.startswith("text/html") or mimetype == "application/xhtml+xml"
    return local_relpath(file_id).endswith((".html", ".htm"))


def same_site(url: str, host: str) -> bool:
    try:
        return host_key(split_url(url).hostname or "") == host_key(host)
    except ValueError:
        return False
