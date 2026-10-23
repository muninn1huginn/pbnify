"""What leaves the platform in a message: no keys, tokens, passwords or people's addresses.

Every title, message and metadata value goes through here before it is stored, so neither the bell, nor Telegram,
nor an email can carry a secret that slipped into an exception text.
"""

import re

MASK = "***"
SECRET_KEYS = re.compile(r"(pass(word|wd)?|secret|token|api[_-]?key|credential|authorization|cookie|private)", re.I)
_PATTERNS = [
    (re.compile(r"\bsk-ant-[A-Za-z0-9_\-]{8,}"), MASK),  # Claude API keys
    (re.compile(r"\b\d{6,12}:[A-Za-z0-9_\-]{30,}\b"), MASK),  # Telegram bot tokens
    (re.compile(r"\b(bearer|basic)\s+[A-Za-z0-9._~+/=\-]{8,}", re.I), r"\1 " + MASK),
    (re.compile(r"(://)[^/\s:@]+:[^/\s@]+@"), r"\1" + MASK + "@"),  # credentials in URLs
    (
        re.compile(
            r"\b([\w-]*(?:pass(?:word|wd)?|secret|token|api[_-]?key))(\s*[=:]\s*)(\"[^\"]*\"|'[^']*'|[^\s,;&]+)", re.I
        ),
        r"\1\2" + MASK,
    ),  # fmt: skip
    (re.compile(r"-----BEGIN [A-Z ]*PRIVATE KEY-----.*?-----END [A-Z ]*PRIVATE KEY-----", re.S), MASK),
    (re.compile(r"\b([A-Za-z0-9._%+\-])[A-Za-z0-9._%+\-]*@([A-Za-z0-9.\-]+\.[A-Za-z]{2,})\b"), r"\1***@\2"),
]


def text(value: str, limit: int = 4000) -> str:
    out = str(value or "")
    for pattern, repl in _PATTERNS:
        out = pattern.sub(repl, out)
    return out[:limit]


def data(value, depth: int = 0):
    """Metadata: secret-looking keys dropped to MASK, strings redacted, nesting and size bounded."""
    if depth > 4:
        return MASK
    if isinstance(value, dict):
        return {str(k)[:64]: (MASK if SECRET_KEYS.search(str(k)) else data(v, depth + 1))
                for k, v in list(value.items())[:50]}  # fmt: skip
    if isinstance(value, list | tuple):
        return [data(v, depth + 1) for v in list(value)[:50]]
    if isinstance(value, str):
        return text(value, 1000)
    if value is None or isinstance(value, bool | int | float):
        return value
    return text(str(value), 1000)
