"""The text of a message, the same for every channel: plain text (Telegram gets no parse mode, so nothing in an
event can turn into markup) and an escaped HTML version for email."""

import html
from dataclasses import dataclass

from django.utils import timezone

from .models import Notification, NotificationDelivery, Severity
from .targets import absolute

MARK = {Severity.CRITICAL: "🔴", Severity.WARNING: "🟠", Severity.SUCCESS: "🟢", Severity.INFO: "🔵"}


@dataclass
class Message:
    subject: str
    text: str
    html: str


def _when(value) -> str:
    return f"{timezone.localtime(value):%Y-%m-%d %H:%M %Z}"


def _html(lines: list[str], link: str) -> str:
    body = "".join(f"<p>{html.escape(line)}</p>" for line in lines if line)
    if link:
        body += f'<p><a href="{html.escape(link, quote=True)}">Open in PBNify</a></p>'
    return f'<div style="font-family:sans-serif;font-size:14px">{body}</div>'


def notification(n: Notification, purpose: str = NotificationDelivery.Purpose.NOTIFY) -> Message:
    e = n.event
    head = f"{MARK.get(e.severity, '')} [{e.severity.upper()}] {e.title}".strip()
    lines = []
    if purpose == NotificationDelivery.Purpose.ESCALATION:
        lines.append("Escalation: this critical incident is still open and nobody has acknowledged it.")
    if e.message:
        lines.append(e.message[:1500])
    if e.occurrences > 1:
        lines.append(f"Repeated {e.occurrences}×, last at {_when(e.last_seen_at)}.")
    lines.append(f"{e.source_module} · {e.event_type} · {_when(e.created_at)}")
    link = absolute(n.target_url or e.target_url)
    text = "\n\n".join([head, *lines, link])
    subject = f"[PBNify] {'ESCALATION: ' if purpose == NotificationDelivery.Purpose.ESCALATION else ''}{e.title}"
    return Message(subject=subject[:200], text=text.strip()[:4000], html=_html([head, *lines], link))


def digest(notifications: list[Notification]) -> Message:
    count = len(notifications)
    lines = []
    for n in notifications[:50]:
        repeats = f" ({n.event.occurrences}×)" if n.event.occurrences > 1 else ""
        lines.append(f"{MARK.get(n.event.severity, '')} {n.event.title}{repeats}")
    if count > 50:
        lines.append(f"… and {count - 50} more")
    link = absolute("/notifications")
    head = f"PBNify daily digest: {count} notification(s)"
    return Message(subject=f"[PBNify] Daily digest: {count} notification(s)", text="\n".join([head, "", *lines, "",
                   link]).strip()[:4000], html=_html([head, *lines], link))  # fmt: skip
