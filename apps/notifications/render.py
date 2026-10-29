"""The text of a message, the same for every channel: plain text (Telegram gets no parse mode, so nothing in an
event can turn into markup) and an escaped HTML version for email."""

import html
from collections import Counter
from dataclasses import dataclass, field
from datetime import timedelta

from django.utils import timezone

from .models import RANK, Notification, NotificationDelivery, Severity
from .targets import absolute

MARK = {Severity.CRITICAL: "🔴", Severity.WARNING: "🟠", Severity.SUCCESS: "🟢", Severity.INFO: "🔵"}


@dataclass
class Message:
    subject: str
    text: str
    html: str
    # (label, action) a channel may offer under the message: Telegram's buttons (apps.notifications.buttons)
    buttons: tuple[tuple[str, str], ...] = field(default=())


ACK, READ, MUTE = "ack", "read", "mute"
MUTE_HOURS = 24


def buttons(n: Notification) -> tuple[tuple[str, str], ...]:
    """What the person can do from the message: acknowledge a critical one still waiting, mark it read, silence
    its event type for a day (the action carries the notification: whose it is is checked when pressed)."""
    out = []
    if n.awaiting_ack:
        out.append(("✅ Acknowledge", f"{ACK}:{n.pk}"))
    if n.in_app and n.read_at is None:
        out.append(("👁 Read", f"{READ}:{n.pk}"))
    out.append((f"🔕 Mute {MUTE_HOURS}h", f"{MUTE}:{n.pk}"))
    return tuple(out)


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
    return Message(subject=subject[:200], text=text.strip()[:4000], html=_html([head, *lines], link),
                   buttons=buttons(n))  # fmt: skip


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


def daily_report(user, now) -> Message:
    """The last day as the person saw it: what came by severity and module, what is still open, what recovered."""
    since = now - timedelta(days=1)
    rows = list(Notification.objects.filter(recipient=user, bumped_at__gte=since).select_related("event"))
    severities = Counter(n.event.severity for n in rows)
    modules = Counter(n.event.source_module for n in rows)
    still_open = sorted((n.event for n in Notification.objects.filter(
        recipient=user, event__is_incident=True, event__resolved_at__isnull=True).select_related("event")),
        key=lambda e: (-RANK[e.severity], e.created_at))  # fmt: skip
    recovered = sum(1 for n in rows if n.event.recovers_id)
    head = f"☀️ PBNify, the last 24 h ({timezone.localtime(now):%d.%m %H:%M})"
    lines = []
    if rows:
        by_severity = " · ".join(f"{MARK[s]} {severities[s]}" for s in sorted(severities, key=lambda s: -RANK[s]))
        lines += [f"{len(rows)} notification(s): {by_severity}",
                  "By module: " + ", ".join(f"{m} {c}" for m, c in modules.most_common(6))]  # fmt: skip
    else:
        lines.append("Nothing new: a quiet day.")
    if recovered:
        lines.append(f"Recovered: {recovered}")
    if still_open:
        lines.append(f"Still open: {len(still_open)}")
        for e in still_open[:10]:
            age = now - e.created_at
            since_text = f"{age.days}d" if age.days else f"{age.seconds // 3600}h"
            repeats = f", {e.occurrences}×" if e.occurrences > 1 else ""
            lines.append(f"  {MARK.get(e.severity, '')} {e.title} ({since_text}{repeats})")
        if len(still_open) > 10:
            lines.append(f"  … and {len(still_open) - 10} more")
    else:
        lines.append("No open incidents ✅")
    link = absolute("/notifications")
    text = "\n".join([head, "", *lines, "", link]).strip()[:4000]
    return Message(subject="[PBNify] The last 24 h", text=text, html=_html([head, *lines], link))
