from django.conf import settings
from django.db import models
from django.db.models import Q
from django.utils import timezone

from apps.core.crypto import EncryptedJSONField
from apps.core.models import TimeStamped


class Severity(models.TextChoices):
    INFO = "info", "Info"
    SUCCESS = "success", "Success"
    WARNING = "warning", "Warning"
    CRITICAL = "critical", "Critical"


# Info and Success are the same level: "minimum severity: warning" mutes both.
RANK = {Severity.INFO: 0, Severity.SUCCESS: 0, Severity.WARNING: 1, Severity.CRITICAL: 2}


def at_least(severity: str, minimum: str) -> bool:
    return RANK[severity] >= RANK[minimum]


class Channel(models.TextChoices):
    IN_APP = "in_app", "In-app"
    TELEGRAM = "telegram", "Telegram"
    EMAIL = "email", "Email"


EXTERNAL = (Channel.TELEGRAM, Channel.EMAIL)


class NotificationEvent(models.Model):
    """Something that happened in a module, recorded in the same transaction as the operation (the outbox): it is
    fanned out to recipients once committed (dispatched_at), by the on-commit task or, if that was lost, the sweep.

    An incident (catalog: an event type with a recovery) is one open row per deduplication_key: repeats only count
    occurrences, resolve() closes it. Other events with the same key inside the grouping window are folded the same
    way, so a job failing on every retry is one notification, not one per attempt."""

    event_type = models.CharField(max_length=64, db_index=True)
    source_module = models.CharField(max_length=32, db_index=True)
    object_type = models.CharField(max_length=64, blank=True, help_text="app_label.model of the related object")
    object_id = models.CharField(max_length=64, blank=True)
    object_repr = models.CharField(max_length=255, blank=True)
    severity = models.CharField(max_length=16, choices=Severity.choices, db_index=True)
    title = models.CharField(max_length=255)
    message = models.TextField(blank=True)
    metadata = models.JSONField(default=dict, blank=True)
    deduplication_key = models.CharField(max_length=200, db_index=True)
    target_url = models.CharField(max_length=500, blank=True, help_text="A path inside PBNify (never an outside URL)")
    audience = models.JSONField(null=True, blank=True, help_text="User ids; null = everyone who may see the object")
    is_incident = models.BooleanField(default=False)
    occurrences = models.PositiveIntegerField(default=1)
    last_seen_at = models.DateTimeField(default=timezone.now)
    resolved_at = models.DateTimeField(null=True, blank=True, db_index=True)
    dismissed_at = models.DateTimeField(
        null=True, blank=True, help_text="Off the Dashboard: an open incident seen and dealt with (a new one shows)"
    )
    recovers = models.ForeignKey("self", null=True, blank=True, related_name="recoveries", on_delete=models.SET_NULL)
    dispatched_at = models.DateTimeField(null=True, blank=True, db_index=True)
    escalated_at = models.DateTimeField(null=True, blank=True)
    created_at = models.DateTimeField(default=timezone.now, db_index=True)

    class Meta:
        ordering = ["-created_at"]
        constraints = [
            models.UniqueConstraint(
                fields=["deduplication_key"],
                condition=Q(is_incident=True, resolved_at__isnull=True),
                name="one_open_incident_per_key",
            )
        ]

    def __str__(self):
        return f"[{self.severity}] {self.event_type}: {self.title}"

    @property
    def is_open(self) -> bool:
        return self.is_incident and self.resolved_at is None


class Notification(models.Model):
    """One event for one person. in_app=False: their preferences hide it from the bell, it exists for deliveries."""

    event = models.ForeignKey(NotificationEvent, related_name="notifications", on_delete=models.CASCADE)
    recipient = models.ForeignKey(settings.AUTH_USER_MODEL, related_name="notifications", on_delete=models.CASCADE)
    in_app = models.BooleanField(default=True)
    target_url = models.CharField(max_length=500, blank=True)
    read_at = models.DateTimeField(null=True, blank=True)
    acknowledged_at = models.DateTimeField(null=True, blank=True)
    # Critical, not acknowledged, its incident (if any) still open. Kept on the row, not derived with a join, because
    # every open console asks for this count every 30 s (the bell).
    awaiting_ack = models.BooleanField(default=False)
    created_at = models.DateTimeField(default=timezone.now)
    bumped_at = models.DateTimeField(default=timezone.now, help_text="Last repeat of the event")

    class Meta:
        ordering = ["-bumped_at", "-pk"]
        constraints = [models.UniqueConstraint(fields=["event", "recipient"], name="one_notification_per_recipient")]
        indexes = [
            models.Index(fields=["recipient", "in_app", "read_at"]),
            models.Index(fields=["recipient", "in_app", "-bumped_at"], name="notification_latest"),
            models.Index(fields=["recipient"], condition=Q(awaiting_ack=True), name="notification_awaiting_ack"),
        ]

    def __str__(self):
        return f"{self.recipient_id}: {self.event}"


class NotificationPreference(models.Model):
    """Whether, from which severity and how (now or in the daily digest) a person gets events over a channel.

    event_type is an exact type ("deploy.failed"), a module ("deploy.*") or everything ("*"); the most specific row
    wins, and without any the channel's default applies (rules.DEFAULTS)."""

    class Mode(models.TextChoices):
        IMMEDIATE = "immediate", "Immediately"
        DIGEST = "digest", "Daily digest"

    user = models.ForeignKey(settings.AUTH_USER_MODEL, related_name="notification_preferences",
                             on_delete=models.CASCADE)  # fmt: skip
    event_type = models.CharField(max_length=64)
    channel = models.CharField(max_length=16, choices=Channel.choices)
    enabled = models.BooleanField(default=True)
    minimum_severity = models.CharField(max_length=16, choices=Severity.choices, default=Severity.INFO)
    mode = models.CharField(max_length=16, choices=Mode.choices, default=Mode.IMMEDIATE)

    class Meta:
        constraints = [
            models.UniqueConstraint(fields=["user", "event_type", "channel"], name="one_preference_per_rule")
        ]

    def __str__(self):
        return f"{self.user_id} {self.event_type} {self.channel}: {'on' if self.enabled else 'off'}"


class NotificationProfile(TimeStamped):
    """A person's addresses and delivery hours."""

    user = models.OneToOneField(settings.AUTH_USER_MODEL, related_name="notification_profile",
                                on_delete=models.CASCADE)  # fmt: skip
    email = models.EmailField(blank=True, help_text="Empty: the account's email")
    telegram_chat_id = models.CharField(max_length=32, blank=True)
    telegram_username = models.CharField(max_length=64, blank=True)
    telegram_linked_at = models.DateTimeField(null=True, blank=True)
    link_code_hash = models.CharField(max_length=64, blank=True, db_index=True)
    link_code_expires_at = models.DateTimeField(null=True, blank=True)
    quiet_start = models.TimeField(null=True, blank=True, help_text="Quiet hours (TIME_ZONE): only Critical then")
    quiet_end = models.TimeField(null=True, blank=True)
    digest_hour = models.PositiveSmallIntegerField(default=9, help_text="Local hour the daily digest is sent")
    daily_report = models.BooleanField(default=True, help_text="The last day in sum over Telegram, at digest_hour")
    daily_report_sent_on = models.DateField(null=True, blank=True)

    def __str__(self):
        return f"profile of {self.user_id}"

    @classmethod
    def of(cls, user) -> "NotificationProfile":
        return cls.objects.get_or_create(user=user)[0]

    @property
    def email_address(self) -> str:
        return self.email or self.user.email


class NotificationMute(models.Model):
    """A person silenced an event type (or a module, "deploy.*") on the external channels until a time: the 🔕
    button under a Telegram message. The bell still shows it; Critical still comes, as through quiet hours."""

    user = models.ForeignKey(settings.AUTH_USER_MODEL, related_name="notification_mutes", on_delete=models.CASCADE)
    event_type = models.CharField(max_length=64)
    until = models.DateTimeField()
    created_at = models.DateTimeField(default=timezone.now)

    class Meta:
        constraints = [models.UniqueConstraint(fields=["user", "event_type"], name="one_mute_per_event_type")]

    def __str__(self):
        return f"{self.user_id} mutes {self.event_type} until {self.until}"


class NotificationDelivery(TimeStamped):
    """One notification over one external channel: its attempts, error and outcome. The unique key makes a repeated
    dispatch or a redelivered task a no-op; a retry reuses the row."""

    class Status(models.TextChoices):
        PENDING = "pending", "Pending"
        SCHEDULED = "scheduled", "Held for quiet hours"
        DIGEST = "digest", "Waiting for the digest"
        SENDING = "sending", "Sending"
        RETRYING = "retrying", "Retrying"
        SENT = "sent", "Sent"
        SKIPPED = "skipped", "Skipped"
        DEAD = "dead", "Failed (dead letter)"

    class Purpose(models.TextChoices):
        NOTIFY = "notify", "Notification"
        ESCALATION = "escalation", "Escalation"

    FINAL = (Status.SENT, Status.SKIPPED, Status.DEAD)

    notification = models.ForeignKey(Notification, related_name="deliveries", on_delete=models.CASCADE)
    channel = models.CharField(max_length=16, choices=Channel.choices)
    purpose = models.CharField(max_length=16, choices=Purpose.choices, default=Purpose.NOTIFY)
    status = models.CharField(max_length=16, choices=Status.choices, default=Status.PENDING, db_index=True)
    attempts = models.PositiveSmallIntegerField(default=0)
    last_error = models.TextField(blank=True)
    next_attempt_at = models.DateTimeField(null=True, blank=True, db_index=True)
    delivered_at = models.DateTimeField(null=True, blank=True)

    class Meta:
        ordering = ["-created_at", "-pk"]
        constraints = [
            models.UniqueConstraint(fields=["notification", "channel", "purpose"], name="one_delivery_per_channel")
        ]

    def __str__(self):
        return f"{self.channel} #{self.notification_id}: {self.status}"


class NotificationChannelConfig(TimeStamped):
    """A channel's account, set by an admin. Secrets (bot token, SMTP password) are encrypted at rest and never
    returned by the API; `options` holds the rest (SMTP host, sender, the bot's name)."""

    channel_type = models.CharField(max_length=16, choices=[c for c in Channel.choices if c[0] in EXTERNAL],
                                    unique=True)  # fmt: skip
    enabled = models.BooleanField(default=False)
    encrypted_credentials = EncryptedJSONField(blank=True)
    options = models.JSONField(default=dict, blank=True)
    last_check = models.JSONField(default=dict, blank=True)

    def __str__(self):
        return f"{self.channel_type} ({'on' if self.enabled else 'off'})"

    @classmethod
    def of(cls, channel: str) -> "NotificationChannelConfig":
        return cls.objects.get_or_create(channel_type=channel)[0]


class NotificationSettings(TimeStamped):
    """The Notification Center's settings: one row, edited by admins."""

    retention_days = models.PositiveSmallIntegerField(default=90, help_text="Events and delivery logs are kept")
    group_window_minutes = models.PositiveSmallIntegerField(default=60, help_text="Repeats folded into one event")
    escalation_minutes = models.PositiveSmallIntegerField(
        default=30, help_text="An unacknowledged open Critical incident then goes to every admin; 0 = never"
    )
    max_attempts = models.PositiveSmallIntegerField(default=6, help_text="Then the delivery is a dead letter")
    max_per_user_hour = models.PositiveSmallIntegerField(
        default=30, help_text="Per person and channel; above it non-critical messages wait for the digest"
    )
    public_url = models.CharField(max_length=200, blank=True, help_text="Links in messages; empty: PLATFORM_URL")

    @classmethod
    def current(cls) -> "NotificationSettings":
        return cls.objects.get_or_create(pk=1)[0]
