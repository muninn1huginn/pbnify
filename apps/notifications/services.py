"""What the console does with notifications: read and acknowledge, preferences, channels, tests, settings.
The API views stay thin; every admin change is written to the AuditLog."""

from email.utils import parseaddr

from django.conf import settings
from django.core.exceptions import ValidationError
from django.core.validators import validate_email
from django.utils import timezone

from apps.core.models import AuditLog

from . import catalog, rules
from .channels import ADAPTERS, DeliveryError
from .channels.telegram import token
from .events import emit
from .models import (
    EXTERNAL,
    Channel,
    Notification,
    NotificationChannelConfig,
    NotificationMute,
    NotificationPreference,
    NotificationProfile,
    NotificationSettings,
    Severity,
)

SECRETS = {Channel.TELEGRAM: ("bot_token",), Channel.EMAIL: ("password",)}
OPTIONS = {Channel.TELEGRAM: (), Channel.EMAIL: ("host", "port", "username", "from_email", "use_tls", "use_ssl")}
SETTINGS_FIELDS = ("retention_days", "group_window_minutes", "escalation_minutes", "max_attempts",
                   "max_per_user_hour", "public_url")  # fmt: skip


def mine(user):
    """The person's own notifications, as the bell and the Notifications page show them."""
    return Notification.objects.filter(recipient=user, in_app=True).select_related("event")


def mark_read(user, ids: list[int] | None = None) -> int:
    qs = mine(user).filter(read_at__isnull=True)
    if ids is not None:
        qs = qs.filter(pk__in=ids)
    return qs.update(read_at=timezone.now())


def acknowledge(notification: Notification, user) -> None:
    """ "I am on it": only Critical; stops the escalation of the incident and is audited."""
    if notification.event.severity != Severity.CRITICAL:
        raise ValidationError("Only critical notifications are acknowledged")
    if notification.acknowledged_at is None:
        now = timezone.now()
        notification.acknowledged_at = now
        notification.read_at = notification.read_at or now
        notification.awaiting_ack = False
        notification.save(update_fields=["acknowledged_at", "read_at", "awaiting_ack"])
        AuditLog.record(AuditLog.Kind.CONFIG, notification.event, actor=user, action="notification_acknowledged",
                        event_type=notification.event.event_type)  # fmt: skip


# --- preferences ------------------------------------------------------------------------------------------------
def preferences(user) -> dict:
    profile = NotificationProfile.of(user)
    return {
        "rules": [{"event_type": p.event_type, "channel": p.channel, "enabled": p.enabled,
                   "minimum_severity": p.minimum_severity, "mode": p.mode}
                  for p in NotificationPreference.objects.filter(user=user).order_by("event_type", "channel")],
        "defaults": {ch: {"enabled": r.enabled, "minimum_severity": r.minimum_severity, "mode": r.mode}
                     for ch, r in rules.DEFAULTS.items()},
        "profile": {"email": profile.email, "account_email": user.email, "digest_hour": profile.digest_hour,
                    "quiet_start": profile.quiet_start.strftime("%H:%M") if profile.quiet_start else None,
                    "quiet_end": profile.quiet_end.strftime("%H:%M") if profile.quiet_end else None,
                    "telegram_linked": bool(profile.telegram_chat_id), "telegram_username": profile.telegram_username,
                    "telegram_linked_at": profile.telegram_linked_at, "daily_report": profile.daily_report},
        "mutes": [{"id": m.pk, "event_type": m.event_type, "until": m.until}
                  for m in NotificationMute.objects.filter(user=user, until__gt=timezone.now()).order_by("until")],
    }  # fmt: skip


def unmute(user, mute_id: int) -> bool:
    return NotificationMute.objects.filter(user=user, pk=mute_id).delete()[0] > 0


def save_preferences(user, data: dict) -> None:
    """Replace the person's rules and update their profile; the whole request is checked before anything is saved."""
    errors = {}
    rows = []
    for i, r in enumerate(data.get("rules") or []):
        row = NotificationPreference(user=user, event_type=str(r.get("event_type", "")), channel=r.get("channel"),
                                     enabled=bool(r.get("enabled", True)),
                                     minimum_severity=r.get("minimum_severity") or Severity.INFO,
                                     mode=r.get("mode") or NotificationPreference.Mode.IMMEDIATE)  # fmt: skip
        if not rules.valid_pattern(row.event_type):
            errors[f"rules.{i}"] = f"Unknown event type: {row.event_type}"
        elif row.channel not in Channel.values or row.minimum_severity not in Severity.values:
            errors[f"rules.{i}"] = "Unknown channel or severity"
        elif row.mode not in NotificationPreference.Mode.values or (
            row.channel == Channel.IN_APP and row.mode != NotificationPreference.Mode.IMMEDIATE
        ):
            errors[f"rules.{i}"] = "The digest is for Telegram and email"  # fmt: skip
        rows.append(row)
    if len({(r.event_type, r.channel) for r in rows}) != len(rows):
        errors["rules"] = "One rule per event type and channel"
    profile = NotificationProfile.of(user)
    p = data.get("profile") or {}
    try:
        if "email" in p:
            profile.email = str(p["email"] or "").strip()
            if profile.email:
                validate_email(profile.email)
        if "quiet_start" in p or "quiet_end" in p:
            profile.quiet_start = rules.parse_time(p.get("quiet_start"))
            profile.quiet_end = rules.parse_time(p.get("quiet_end"))
            if (profile.quiet_start is None) != (profile.quiet_end is None):
                errors["quiet_hours"] = "Set both ends of the quiet hours, or neither"
        if "daily_report" in p:
            profile.daily_report = bool(p["daily_report"])
        if "digest_hour" in p:
            profile.digest_hour = int(p["digest_hour"])
            if not 0 <= profile.digest_hour <= 23:
                errors["digest_hour"] = "An hour from 0 to 23"
    except (ValueError, TypeError, ValidationError):
        errors["profile"] = "Check the email address and the times (HH:MM)"
    if errors:
        raise ValidationError(errors)
    if "rules" in data:
        NotificationPreference.objects.filter(user=user).delete()
        NotificationPreference.objects.bulk_create(rows)
    profile.save()


# --- channels (admin) ----------------------------------------------------------------------------------------------
def channel_view(config: NotificationChannelConfig) -> dict:
    """Secrets are write-only: only whether one is set (and a hint of the bot token) goes back."""
    secret = config.encrypted_credentials or {}
    out = {
        "channel": config.channel_type,
        "enabled": config.enabled,
        "configured": ADAPTERS[config.channel_type].configured(config),
        "last_check": config.last_check,
        "updated_at": config.updated_at,
    }
    if config.channel_type == Channel.TELEGRAM:
        bot = token(config)
        out.update(bot_username=(config.options or {}).get("bot_username", ""),
                   token_hint=f"{bot.split(':')[0]}:…{bot[-4:]}" if ":" in bot else "",
                   token_from_env=bool(bot) and not secret.get("bot_token"))  # fmt: skip
    else:
        o = config.options or {}
        out.update({k: o.get(k, "") for k in OPTIONS[Channel.EMAIL]}, password_set=bool(secret.get("password")))
        out.setdefault("use_tls", True)
    return out


def save_channel(channel: str, data: dict, actor) -> NotificationChannelConfig:
    if channel not in EXTERNAL:
        raise ValidationError("Unknown channel")
    config = NotificationChannelConfig.of(channel)
    changed = []
    secrets = dict(config.encrypted_credentials or {})
    for name in SECRETS[channel]:
        value = str(data.get(name) or "").strip()
        if value:
            secrets[name] = value
            changed.append(name)
        if data.get(f"remove_{name}"):
            secrets.pop(name, None)
            changed.append(f"{name}_removed")
    options = dict(config.options or {})
    for name in OPTIONS[channel]:
        if name in data:
            options[name] = data[name]
            changed.append(name)
    if channel == Channel.EMAIL:
        try:
            options["port"] = int(options.get("port") or 587)
            if options.get("from_email"):  # "alerts@example.com" or "PBNify <alerts@example.com>"
                validate_email(parseaddr(options["from_email"])[1])
        except (ValueError, ValidationError):
            raise ValidationError("Check the port and the sender address") from None
        if options.get("use_tls") and options.get("use_ssl"):
            raise ValidationError("TLS (STARTTLS) or SSL, not both")
    config.encrypted_credentials, config.options = secrets, options
    if "enabled" in data:
        config.enabled = bool(data["enabled"])
        changed.append("enabled")
    if channel == Channel.TELEGRAM and "bot_token" in changed:
        config.last_check = check_channel(config, save=False)
    config.save()
    AuditLog.record(AuditLog.Kind.CONFIG, config, actor=actor, action="notification_channel_updated",
                    channel=channel, fields=changed)  # fmt: skip
    return config


def check_channel(config: NotificationChannelConfig, save: bool = True) -> dict:
    """Prove the credentials work (no message sent). For Telegram it also learns the bot's @name for the links."""
    result = {"checked_at": timezone.now().isoformat()}
    try:
        result.update(ADAPTERS[config.channel_type].check(config))
    except DeliveryError as exc:
        result.update(ok=False, error=str(exc))
    if config.channel_type == Channel.TELEGRAM and result.get("bot_username"):
        config.options = {**(config.options or {}), "bot_username": result["bot_username"]}
    config.last_check = result
    if save:
        config.save(update_fields=["last_check", "options", "updated_at"])
    return result


def send_test(user, channels: list[str]) -> int | None:
    """A test notification to this person over the channels asked for (preferences and quiet hours aside), through
    the whole pipeline: Delivery Logs show how each channel did."""
    wanted = [c for c in channels if c in Channel.values] or [Channel.IN_APP]
    event = emit("system.test", recipients=[user], title=f"Test notification for {user.username}",
                 message="If you can read this, the channel works.", target_url="/notifications",
                 metadata={"channels": wanted, "requested_by": user.username},
                 dedup_key=f"system.test:{user.pk}:{timezone.now().timestamp()}")  # fmt: skip
    AuditLog.record(AuditLog.Kind.CONFIG, None, actor=user, action="notification_test_sent", channels=wanted)
    return event.pk if event else None


# --- settings (admin) ----------------------------------------------------------------------------------------------
def settings_view() -> dict:
    cfg = NotificationSettings.current()
    # the console's own address (deploy.sh --domain / --ip sets SITE_ADDRESS): links follow it unless overridden
    return {**{f: getattr(cfg, f) for f in SETTINGS_FIELDS}, "console_url": settings.PLATFORM_URL}


def save_settings(data: dict, actor) -> dict:
    cfg = NotificationSettings.current()
    for name in SETTINGS_FIELDS:
        if name in data:
            setattr(cfg, name, data[name])
    try:
        cfg.full_clean()
    except ValidationError as exc:
        raise ValidationError(exc.message_dict) from None
    if cfg.public_url and not cfg.public_url.startswith(("https://", "http://")):
        raise ValidationError({"public_url": "An address like https://pbnify.example"})
    if not 1 <= cfg.max_attempts <= 20 or not 1 <= cfg.retention_days <= 3650:
        raise ValidationError("Attempts 1–20, retention 1–3650 days")
    cfg.save()
    AuditLog.record(AuditLog.Kind.CONFIG, cfg, actor=actor, action="notification_settings_updated",
                    **settings_view())  # fmt: skip
    return settings_view()


def meta() -> dict:
    from .models import NotificationDelivery

    return {
        "modules": catalog.as_choices(),
        "severities": [{"value": v, "label": label} for v, label in Severity.choices],
        "channels": [{"value": v, "label": label} for v, label in Channel.choices],
        "delivery_statuses": [{"value": v, "label": label} for v, label in NotificationDelivery.Status.choices],
        "modes": [{"value": v, "label": label} for v, label in NotificationPreference.Mode.choices],
    }
