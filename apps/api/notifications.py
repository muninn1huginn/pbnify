"""Notification Center API. Everyone sees and changes only their own notifications, preferences and deliveries;
channels, settings, everyone's delivery logs and resending are for admins."""

from django.core.cache import cache
from django.core.exceptions import ValidationError
from django.db.models import Q
from django.shortcuts import get_object_or_404
from rest_framework import status
from rest_framework.decorators import api_view, permission_classes, throttle_classes
from rest_framework.pagination import PageNumberPagination
from rest_framework.permissions import IsAuthenticated
from rest_framework.response import Response

from apps.notifications import catalog, services, telegram_link
from apps.notifications.delivery import resend
from apps.notifications.models import (
    EXTERNAL,
    Notification,
    NotificationChannelConfig,
    NotificationDelivery,
)
from apps.notifications.targets import safe_path
from apps.notifications.tasks import deliver_task, run_now
from apps.projects.access import is_admin

from .permissions import Heavy, IsAdmin, SecondFactorDone

TEST_EVERY = 30  # seconds between one person's test messages


class Pages(PageNumberPagination):
    page_size = 25
    page_size_query_param = "page_size"
    max_page_size = 100


def _bad(exc) -> Response:
    detail = exc.message_dict if isinstance(exc, ValidationError) and hasattr(exc, "error_dict") else {
        "detail": " ".join(exc.messages) if isinstance(exc, ValidationError) else str(exc)}  # fmt: skip
    return Response(detail, status=status.HTTP_400_BAD_REQUEST)


def _csv(value: str | None) -> list[str]:
    return [v for v in (value or "").split(",") if v]


def _notification(n: Notification) -> dict:
    e = n.event
    kind = catalog.EVENT_TYPES.get(e.event_type)
    return {
        "id": n.pk, "event_type": e.event_type, "event_label": kind.label if kind else e.event_type,
        "module": e.source_module,
        "severity": e.severity, "title": e.title, "message": e.message, "object": e.object_repr,
        "target_url": safe_path(n.target_url or e.target_url), "occurrences": e.occurrences,
        "created_at": n.created_at, "last_seen_at": e.last_seen_at, "read_at": n.read_at,
        "acknowledged_at": n.acknowledged_at, "is_incident": e.is_incident, "resolved_at": e.resolved_at,
        "needs_ack": n.awaiting_ack,
    }  # fmt: skip


@api_view(["GET"])
def meta(request):
    return Response({**services.meta(), "is_admin": is_admin(request.user)})


@api_view(["GET"])
def notifications(request):
    """Filters: status (unread | read | unacknowledged), severity and module (comma lists), q."""
    p = request.query_params
    qs = services.mine(request.user)
    state = p.get("status", "")
    if state == "unread":
        qs = qs.filter(read_at__isnull=True)
    elif state == "read":
        qs = qs.filter(read_at__isnull=False)
    elif state == "unacknowledged":
        qs = qs.filter(awaiting_ack=True)
    if p.get("severity"):
        qs = qs.filter(event__severity__in=_csv(p["severity"]))
    if p.get("module"):
        qs = qs.filter(event__source_module__in=_csv(p["module"]))
    if p.get("q"):
        qs = qs.filter(Q(event__title__icontains=p["q"]) | Q(event__object_repr__icontains=p["q"]))
    pager = Pages()
    page = pager.paginate_queryset(qs, request)
    return pager.get_paginated_response([_notification(n) for n in page])


@api_view(["GET"])
def unread_count(request):
    """What the bell shows; every open console asks every 30 s, so each part is one indexed lookup."""
    mine = services.mine(request.user)
    return Response(
        {
            "unread": mine.filter(read_at__isnull=True).count(),
            "critical": mine.filter(awaiting_ack=True).count(),
            "latest": [_notification(n) for n in mine[:8]],
        }
    )


@api_view(["POST"])
def mark_read(request):
    """{"ids": [...]} or {"all": true}."""
    if request.data.get("all"):
        return Response({"updated": services.mark_read(request.user)})
    ids = [int(i) for i in request.data.get("ids") or [] if str(i).isdigit()]
    return Response({"updated": services.mark_read(request.user, ids)})


@api_view(["POST"])
def acknowledge(request, pk: int):
    notification = get_object_or_404(services.mine(request.user), pk=pk)
    try:
        services.acknowledge(notification, request.user)
    except ValidationError as exc:
        return _bad(exc)
    return Response(_notification(notification))


@api_view(["GET", "PUT"])
def preferences(request):
    if request.method == "PUT":
        try:
            services.save_preferences(request.user, request.data)
        except ValidationError as exc:
            return _bad(exc)
    return Response(services.preferences(request.user))


@api_view(["DELETE"])
def unmute(request, pk: int):
    """Undo a 🔕 pressed under a Telegram message (one's own only)."""
    if not services.unmute(request.user, pk):
        return Response({"detail": "Not found"}, status=404)
    return Response(services.preferences(request.user))


@api_view(["POST", "DELETE"])
def telegram_link_view(request):
    """POST: a one-time link to the bot. DELETE: stop Telegram messages to this account."""
    if request.method == "DELETE":
        telegram_link.unlink(request.user)
        return Response(services.preferences(request.user)["profile"])
    try:
        return Response(telegram_link.start(request.user))
    except ValueError as exc:
        return _bad(exc)


@api_view(["POST"])
@throttle_classes([Heavy])
def telegram_link_check(request):
    """The person pressed Start in Telegram: read the bot's updates now instead of waiting for the sweep."""
    telegram_link.poll()
    return Response(services.preferences(request.user)["profile"])


@api_view(["POST"])
@throttle_classes([Heavy])
def send_test(request):
    """{"channels": ["in_app", "telegram", "email"]}: to yourself, at most once every TEST_EVERY seconds."""
    if not cache.add(f"notifications:test:{request.user.pk}", 1, timeout=TEST_EVERY):
        return Response({"detail": f"One test every {TEST_EVERY} seconds"}, status=status.HTTP_429_TOO_MANY_REQUESTS)
    event_id = services.send_test(request.user, list(request.data.get("channels") or []))
    return Response({"event": event_id}, status=status.HTTP_202_ACCEPTED)


@api_view(["GET"])
def deliveries(request):
    """Delivery Logs: an admin sees everyone's (user=<id> narrows), anyone else only their own.
    Filters: status, channel (comma lists), q (title or recipient)."""
    p = request.query_params
    qs = NotificationDelivery.objects.select_related("notification__event", "notification__recipient")
    if not is_admin(request.user):
        qs = qs.filter(notification__recipient=request.user)
    elif p.get("user", "").isdigit():
        qs = qs.filter(notification__recipient_id=int(p["user"]))
    if p.get("status"):
        qs = qs.filter(status__in=_csv(p["status"]))
    if p.get("channel"):
        qs = qs.filter(channel__in=_csv(p["channel"]))
    if p.get("q"):
        qs = qs.filter(Q(notification__event__title__icontains=p["q"])
                       | Q(notification__recipient__username__icontains=p["q"]))  # fmt: skip
    pager = Pages()
    page = pager.paginate_queryset(qs.order_by("-created_at", "-pk"), request)
    return pager.get_paginated_response([{
        "id": d.pk, "channel": d.channel, "purpose": d.purpose, "status": d.status, "attempts": d.attempts,
        "last_error": d.last_error, "next_attempt_at": d.next_attempt_at, "delivered_at": d.delivered_at,
        "created_at": d.created_at, "updated_at": d.updated_at, "recipient": d.notification.recipient.username,
        "notification": d.notification_id, "title": d.notification.event.title,
        "severity": d.notification.event.severity, "event_type": d.notification.event.event_type,
    } for d in page])  # fmt: skip


@api_view(["POST"])
@permission_classes([IsAuthenticated, SecondFactorDone, IsAdmin])
def resend_deliveries(request):
    """{"ids": [...]}: send failed, skipped or held deliveries again (each audited)."""
    ids = [int(i) for i in request.data.get("ids") or [] if str(i).isdigit()][:500]
    queued = []
    for delivery in NotificationDelivery.objects.filter(pk__in=ids):
        if resend(delivery, request.user):
            queued.append(delivery.pk)
            run_now(deliver_task, delivery.pk)
    return Response({"queued": queued})


@api_view(["GET", "PUT"])
@permission_classes([IsAuthenticated, SecondFactorDone, IsAdmin])
def channels(request, channel: str | None = None):
    if request.method == "PUT":
        try:
            services.save_channel(channel or "", request.data, request.user)
        except ValidationError as exc:
            return _bad(exc)
    return Response([services.channel_view(NotificationChannelConfig.of(c)) for c in EXTERNAL])


@api_view(["POST"])
@permission_classes([IsAuthenticated, SecondFactorDone, IsAdmin])
@throttle_classes([Heavy])
def channel_check(request, channel: str):
    if channel not in EXTERNAL:
        return Response({"detail": "Unknown channel"}, status=status.HTTP_404_NOT_FOUND)
    services.check_channel(NotificationChannelConfig.of(channel))
    return Response(services.channel_view(NotificationChannelConfig.of(channel)))


@api_view(["GET", "PUT"])
@permission_classes([IsAuthenticated, SecondFactorDone, IsAdmin])
def center_settings(request):
    if request.method == "PUT":
        try:
            return Response(services.save_settings(request.data, request.user))
        except ValidationError as exc:
            return _bad(exc)
    return Response(services.settings_view())
