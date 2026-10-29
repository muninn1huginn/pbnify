from django.conf import settings
from django.contrib.contenttypes.fields import GenericForeignKey
from django.contrib.contenttypes.models import ContentType
from django.db import models
from django.utils import timezone

from .crypto import EncryptedJSONField


class TimeStamped(models.Model):
    created_at = models.DateTimeField(auto_now_add=True)
    updated_at = models.DateTimeField(auto_now=True)

    class Meta:
        abstract = True


class AuditLog(models.Model):
    """Append-only journal: every money operation and every policy exception lands here."""

    class Kind(models.TextChoices):
        PURCHASE = "purchase", "Purchase"
        RENEWAL = "renewal", "Renewal"
        SERVER_CREATE = "server_create", "Server create"
        SERVER_DELETE = "server_delete", "Server delete"
        APPROVAL = "approval", "Approval"
        POLICY_EXCEPTION = "policy_exception", "Policy exception"
        CONFIG = "config", "Config change"
        AUTH = "auth", "Sign-in"

    kind = models.CharField(max_length=32, choices=Kind.choices, db_index=True)
    actor = models.ForeignKey(settings.AUTH_USER_MODEL, null=True, blank=True, on_delete=models.SET_NULL)
    actor_label = models.CharField(max_length=150, blank=True, help_text="Username or 'system'")
    content_type = models.ForeignKey(ContentType, null=True, blank=True, on_delete=models.SET_NULL)
    object_id = models.CharField(max_length=64, blank=True)
    target = GenericForeignKey("content_type", "object_id")
    object_repr = models.CharField(max_length=255, blank=True)
    amount = models.DecimalField(max_digits=12, decimal_places=2, null=True, blank=True)
    currency = models.CharField(max_length=3, default="USD")
    reason = models.TextField(blank=True)
    details = models.JSONField(default=dict, blank=True)
    created_at = models.DateTimeField(default=timezone.now, db_index=True)

    class Meta:
        ordering = ["-created_at"]

    def __str__(self):
        return f"{self.created_at:%Y-%m-%d %H:%M} {self.kind} {self.object_repr} {self.amount or ''}"

    @classmethod
    def record(cls, kind, target=None, *, actor=None, amount=None, currency="USD", reason="", **details):
        return cls.objects.create(
            kind=kind,
            actor=actor if getattr(actor, "pk", None) else None,
            actor_label=getattr(actor, "username", None) or "system",
            content_type=ContentType.objects.get_for_model(target) if target is not None else None,
            object_id=str(target.pk) if target is not None else "",
            object_repr=str(target)[:255] if target is not None else "",
            amount=amount,
            currency=currency,
            reason=reason,
            details=details,
        )


class Job(TimeStamped):
    """A pipeline run over one object; made of ordered, individually retryable steps."""

    class Status(models.TextChoices):
        PENDING = "pending", "Pending"
        RUNNING = "running", "Running"
        WAITING = "waiting", "Waiting (rate limit/retry)"
        SUCCEEDED = "succeeded", "Succeeded"
        FAILED = "failed", "Failed"
        CANCELLED = "cancelled", "Cancelled"

    ACTIVE = (Status.PENDING, Status.RUNNING, Status.WAITING)  # not finished: something is still happening

    job_type = models.CharField(max_length=64, db_index=True)
    content_type = models.ForeignKey(ContentType, on_delete=models.CASCADE)
    object_id = models.CharField(max_length=64)
    target = GenericForeignKey("content_type", "object_id")
    object_repr = models.CharField(max_length=255, blank=True)
    status = models.CharField(max_length=16, choices=Status.choices, default=Status.PENDING, db_index=True)
    params = models.JSONField(default=dict, blank=True)
    queue = models.CharField(
        max_length=32, blank=True, help_text="The Celery queue it was sent to: a retry or a resume goes there again"
    )
    error = models.TextField(blank=True)
    log = models.TextField(blank=True)
    started_by = models.ForeignKey(settings.AUTH_USER_MODEL, null=True, blank=True, on_delete=models.SET_NULL)
    finished_at = models.DateTimeField(null=True, blank=True)
    heartbeat_at = models.DateTimeField(
        null=True, blank=True, help_text="Last sign of life from the worker running this job"
    )
    dismissed_at = models.DateTimeField(
        null=True, blank=True, help_text="A failure an operator has seen and dealt with: off the Dashboard"
    )

    class Meta:
        ordering = ["-created_at"]
        indexes = [
            models.Index(fields=["content_type", "object_id"]),
            models.Index(fields=["-created_at"], name="job_newest"),  # every Jobs list
            models.Index(fields=["finished_at"], name="job_finished"),  # the Dashboard's periods
        ]

    def __str__(self):
        return f"{self.job_type} #{self.pk} [{self.object_repr}]"

    def append_log(self, message: str) -> None:
        line = f"{timezone.now():%Y-%m-%d %H:%M:%S} {message}\n"
        Job.objects.filter(pk=self.pk).update(log=models.functions.Concat("log", models.Value(line)))
        self.log += line


class JobStep(models.Model):
    class Status(models.TextChoices):
        PENDING = "pending", "Pending"
        RUNNING = "running", "Running"
        DONE = "done", "Done"
        FAILED = "failed", "Failed"
        SKIPPED = "skipped", "Skipped"

    job = models.ForeignKey(Job, related_name="steps", on_delete=models.CASCADE)
    order = models.PositiveSmallIntegerField()
    name = models.CharField(max_length=64)
    status = models.CharField(max_length=16, choices=Status.choices, default=Status.PENDING)
    attempts = models.PositiveSmallIntegerField(default=0)
    output = models.JSONField(default=dict, blank=True)
    error = models.TextField(blank=True)
    started_at = models.DateTimeField(null=True, blank=True)
    finished_at = models.DateTimeField(null=True, blank=True)

    class Meta:
        ordering = ["job", "order"]
        constraints = [models.UniqueConstraint(fields=["job", "name"], name="uniq_job_step")]

    def __str__(self):
        return f"{self.order}. {self.name} ({self.status})"


class ApiQuota(TimeStamped):
    """Monthly spending cap per budget bucket (domains, servers, claude, metrics...)."""

    bucket = models.CharField(max_length=32, unique=True)
    monthly_limit = models.DecimalField(max_digits=12, decimal_places=2)
    currency = models.CharField(max_length=3, default="USD")

    def __str__(self):
        return f"{self.bucket}: {self.monthly_limit} {self.currency}/month"


class OperatorOTP(TimeStamped):
    """Time-based one-time passwords (authenticator app) for an operator. Unconfirmed = setup in progress."""

    user = models.OneToOneField(settings.AUTH_USER_MODEL, related_name="otp", on_delete=models.CASCADE)
    secret = EncryptedJSONField(default=dict, help_text='{"secret": base32}, encrypted at rest')
    confirmed_at = models.DateTimeField(null=True, blank=True)
    last_step = models.BigIntegerField(default=0, help_text="Last accepted 30-second step: a code works once")

    def __str__(self):
        return f"OTP for {self.user} ({'on' if self.confirmed_at else 'setup'})"


class Invite(TimeStamped):
    """A one-time link an admin sends: whoever opens it picks a username and password and gets the role.

    Only a hash of the token is stored, so the database alone cannot be used to accept an invite.
    """

    class Role(models.TextChoices):
        ADMIN = "admin", "Admin"
        OPERATOR = "operator", "Operator"

    email = models.EmailField(blank=True)
    role = models.CharField(max_length=16, choices=Role.choices, default=Role.OPERATOR)
    token_hash = models.CharField(max_length=64, unique=True)
    projects = models.ManyToManyField("projects.Project", blank=True, help_text="Shared with the new user on sign-up")
    created_by = models.ForeignKey(settings.AUTH_USER_MODEL, null=True, related_name="+", on_delete=models.SET_NULL)
    expires_at = models.DateTimeField()
    accepted_at = models.DateTimeField(null=True, blank=True)
    accepted_by = models.ForeignKey(settings.AUTH_USER_MODEL, null=True, blank=True, related_name="+",
                                    on_delete=models.SET_NULL)  # fmt: skip
    revoked_at = models.DateTimeField(null=True, blank=True)

    class Meta:
        ordering = ["-created_at"]

    @property
    def is_open(self) -> bool:
        return not self.accepted_at and not self.revoked_at and self.expires_at > timezone.now()


class PasswordReset(TimeStamped):
    """A one-time link an admin makes for someone who cannot sign in: whoever opens it sets a new password (and,
    for a lost phone, the second factor is set up again on the next sign-in). Only a hash of the token is kept."""

    user = models.ForeignKey(settings.AUTH_USER_MODEL, related_name="+", on_delete=models.CASCADE)
    token_hash = models.CharField(max_length=64, unique=True)
    reset_2fa = models.BooleanField(default=False)
    created_by = models.ForeignKey(settings.AUTH_USER_MODEL, null=True, related_name="+", on_delete=models.SET_NULL)
    expires_at = models.DateTimeField()
    used_at = models.DateTimeField(null=True, blank=True)
    revoked_at = models.DateTimeField(null=True, blank=True)

    class Meta:
        ordering = ["-created_at"]

    @property
    def is_open(self) -> bool:
        return not self.used_at and not self.revoked_at and self.expires_at > timezone.now() and self.user.is_active
