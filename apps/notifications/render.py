"""The text of a message, one source for every channel: Telegram's HTML (the few tags its parse mode takes: <b>,
<i>, <a>, <blockquote>), and from it the email's HTML and the plain text. Everything that comes from an event is
escaped, so nothing in an event can turn into markup."""

import html
import re
from collections import Counter
from dataclasses import dataclass, field
from datetime import timedelta

from django.utils import timezone

from . import catalog
from .models import RANK, Notification, NotificationDelivery, Severity
from .targets import absolute

MARK = {Severity.CRITICAL: "🔴", Severity.WARNING: "🟠", Severity.SUCCESS: "🟢", Severity.INFO: "🔵"}
LABEL = {Severity.CRITICAL: "CRITICAL", Severity.WARNING: "WARNING", Severity.SUCCESS: "RESOLVED",
         Severity.INFO: "INFO"}  # fmt: skip
# what the event is about, by object_type (targets.object_type)
OBJECT = {"sites.site": "🌐", "infra.server": "🖥", "domains.domain": "🔗", "cms.contentpage": "📄",
          "core.job": "⚙️", "projects.project": "📁"}  # fmt: skip
COLOR = {Severity.CRITICAL: "#d64545", Severity.WARNING: "#e08a1e", Severity.SUCCESS: "#2f9b68",
         Severity.INFO: "#3b7dd8"}  # fmt: skip


@dataclass
class Message:
    subject: str
    text: str
    html: str
    # (label, action) a channel may offer under the message: Telegram's buttons (apps.notifications.buttons)
    buttons: tuple[tuple[str, str], ...] = field(default=())
    telegram: str = ""  # the same message in Telegram's HTML
    link: str = ""  # the console page it leads to, for an "Open" button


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


def esc(value) -> str:
    return html.escape(str(value), quote=False)


def _when(value) -> str:
    return f"{timezone.localtime(value):%d %b %H:%M}"


def span(delta: timedelta) -> str:
    """2 d 3 h, 2 h 13 min, 4 min."""
    minutes = max(int(delta.total_seconds() // 60), 0)
    days, hours, mins = minutes // 1440, minutes // 60 % 24, minutes % 60
    if days:
        return f"{days} d {hours} h" if hours else f"{days} d"
    if hours:
        return f"{hours} h {mins} min" if mins else f"{hours} h"
    return f"{mins} min" if mins else "under a minute"


def _tags(event_type: str) -> str:
    module, _, name = event_type.partition(".")
    return f"#{module} #{name}"


def _link(url: str, label: str = "Open in PBNify →") -> str:
    return f'<a href="{html.escape(url, quote=True)}">{label}</a>' if url else ""


def message(subject: str, telegram: str, link: str = "", severity: str = "", buttons=()) -> Message:
    """The Telegram HTML is the source: the email gets it as HTML, the plain text has its tags taken out."""
    plain = re.sub(r'<a href="([^"]*)">([^<]*)</a>', lambda m: f"{m[2]} {html.unescape(m[1])}", telegram)
    plain = html.unescape(re.sub(r"<[^>]+>", "", plain))
    body = re.sub(r"<blockquote>", '<blockquote style="margin:8px 0;padding:6px 12px;border-left:3px solid '
                  f'{COLOR.get(severity, "#999")};background:#f6f7f6">', telegram).replace("\n", "<br>")  # fmt: skip
    page = (f'<div style="font-family:-apple-system,Segoe UI,sans-serif;font-size:14px;line-height:1.5;'
            f'border-top:4px solid {COLOR.get(severity, "#2f9b68")};padding:12px 4px">{body}</div>')  # fmt: skip
    return Message(subject=subject[:200], text=plain.strip()[:4000], html=page, buttons=tuple(buttons),
                   telegram=telegram.strip()[:4000], link=link)  # fmt: skip


def notification(n: Notification, purpose: str = NotificationDelivery.Purpose.NOTIFY) -> Message:
    e = n.event
    escalation = purpose == NotificationDelivery.Purpose.ESCALATION
    module = catalog.MODULES.get(e.source_module, e.source_module)
    lines = []
    if escalation:
        waited = span(timezone.now() - e.created_at)
        lines += [f"🚨 <b>ESCALATION</b> · open for {waited}, nobody has acknowledged it", ""]
    lines += [f"{MARK.get(e.severity, '')} <b>{LABEL.get(e.severity, e.severity.upper())}</b> · {esc(module)}",
              f"<b>{esc(e.title)}</b>"]  # fmt: skip
    if e.object_repr and e.object_repr not in e.title:
        lines.append(f"{OBJECT.get(e.object_type, '📌')} {esc(e.object_repr)}")
    if e.message:
        lines += ["", f"<blockquote>{esc(e.message[:1500])}</blockquote>"]
    facts = []
    if e.occurrences > 1:
        facts.append(f"🔁 <b>{e.occurrences}×</b> since {_when(e.created_at)}, last {_when(e.last_seen_at)}")
    recovered = e.recovers if e.recovers_id else None
    if recovered is not None:
        lasted = span(e.created_at - recovered.created_at)
        facts.append(f"⏱ Lasted <b>{lasted}</b> (since {_when(recovered.created_at)})")
    elif e.is_incident and e.resolved_at is None:
        facts.append("📍 Incident open: it closes by itself when fixed")
    if n.awaiting_ack:
        facts.append("⏳ Waiting for your acknowledgment, or it escalates to the admins")
    if facts:
        lines += ["", *facts]
    link = absolute(n.target_url or e.target_url)
    lines += ["", f"<i>{_when(e.created_at)}</i> · {_tags(e.event_type)}"]
    if link:
        lines.append(_link(link))
    subject = f"[PBNify] {'ESCALATION: ' if escalation else ''}{e.title}"
    return message(subject, "\n".join(lines), link, e.severity, buttons(n))


def _counts(severities: Counter) -> str:
    return "  ".join(f"{MARK[s]} {severities[s]}" for s in sorted(severities, key=lambda s: -RANK[s]) if s in MARK)


def digest(notifications: list[Notification]) -> Message:
    count = len(notifications)
    lines = [f"📬 <b>PBNify daily digest: {count} notification(s)</b>",
             _counts(Counter(n.event.severity for n in notifications))]  # fmt: skip
    by_module: dict[str, list[Notification]] = {}
    for n in sorted(notifications, key=lambda n: (-RANK.get(n.event.severity, 0), n.event.created_at)):
        by_module.setdefault(n.event.source_module, []).append(n)
    shown = 0
    for module, rows in by_module.items():
        if shown >= 40:
            break
        lines += ["", f"<b>{esc(catalog.MODULES.get(module, module))}</b>"]
        for n in rows[: 40 - shown]:
            repeats = f" <i>{n.event.occurrences}×</i>" if n.event.occurrences > 1 else ""
            lines.append(f"{MARK.get(n.event.severity, '')} {esc(n.event.title)}{repeats}")
            shown += 1
    if count > shown:
        lines += ["", f"… and {count - shown} more"]
    link = absolute("/notifications")
    lines += ["", _link(link, "Open all in PBNify →")] if link else []
    worst = max((n.event.severity for n in notifications), key=lambda s: RANK.get(s, 0), default=Severity.INFO)
    return message(f"[PBNify] Daily digest: {count} notification(s)", "\n".join(lines), link, worst)


def daily_report(user, now) -> Message:
    """The last day as the person saw it: what came by severity and module, what is still open, what recovered."""
    since = now - timedelta(days=1)
    rows = list(Notification.objects.filter(recipient=user, bumped_at__gte=since).select_related("event"))
    severities = Counter(n.event.severity for n in rows)
    modules = Counter(catalog.MODULES.get(n.event.source_module, n.event.source_module) for n in rows)
    still_open = sorted((n.event for n in Notification.objects.filter(
        recipient=user, event__is_incident=True, event__resolved_at__isnull=True).select_related("event")),
        key=lambda e: (-RANK[e.severity], e.created_at))  # fmt: skip
    recovered = sum(1 for n in rows if n.event.recovers_id)
    lines = ["☀️ <b>PBNify, the last 24 h</b>", f"<i>{_when(now)}</i>", ""]
    if rows:
        lines += [f"📊 <b>{len(rows)} notification(s)</b>   {_counts(severities)}",
                  "By module: " + " · ".join(f"{esc(m)} {c}" for m, c in modules.most_common(6))]  # fmt: skip
    else:
        lines.append("📊 Nothing new: a quiet day.")
    if recovered:
        lines.append(f"🟢 Recovered: <b>{recovered}</b>")
    lines.append("")
    if still_open:
        lines.append(f"🚨 <b>Still open: {len(still_open)}</b>")
        for e in still_open[:10]:
            repeats = f", {e.occurrences}×" if e.occurrences > 1 else ""
            lines.append(f"{MARK.get(e.severity, '')} {esc(e.title)} <i>({span(now - e.created_at)}{repeats})</i>")
        if len(still_open) > 10:
            lines.append(f"… and {len(still_open) - 10} more")
    else:
        lines.append("✅ No open incidents")
    link = absolute("/notifications")
    lines += ["", _link(link)] if link else []
    worst = max((e.severity for e in still_open), key=lambda s: RANK[s], default=Severity.SUCCESS)
    return message("[PBNify] The last 24 h", "\n".join(lines), link, worst)
