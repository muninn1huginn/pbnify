"""People, invites, projects and the Claude API account.

Two roles: an admin (Django superuser) sees everything and manages people, providers, servers and the
Claude key; an operator sees only their projects (own or shared with them) and the sites in them.
"""

import hashlib
import secrets
from datetime import timedelta

from django.contrib.auth import get_user_model, login, update_session_auth_hash
from django.contrib.auth.password_validation import validate_password
from django.core.exceptions import ValidationError
from django.db import transaction
from django.db.models import Count
from django.utils import timezone
from rest_framework import serializers, status, viewsets
from rest_framework.decorators import action, api_view, permission_classes, throttle_classes
from rest_framework.exceptions import PermissionDenied
from rest_framework.permissions import AllowAny, IsAuthenticated
from rest_framework.response import Response

from apps.ai.models import MODELS, ClaudeAccount
from apps.core.models import AuditLog, Invite, OperatorOTP, PasswordReset
from apps.projects.access import can_manage, projects_for
from apps.projects.models import Project, ProjectMember

from .permissions import Heavy, IsAdmin, SecondFactorDone, enforce_csrf

User = get_user_model()
INVITE_DAYS = 7
RESET_HOURS = 24


def _hash(token: str) -> str:
    return hashlib.sha256(token.encode()).hexdigest()


def role_of(user) -> str:
    return Invite.Role.ADMIN if user.is_superuser else Invite.Role.OPERATOR


# --- people -------------------------------------------------------------------------------------------
class UserSerializer(serializers.ModelSerializer):
    role = serializers.SerializerMethodField()
    otp_enabled = serializers.SerializerMethodField()
    projects = serializers.SerializerMethodField()

    class Meta:
        model = User
        fields = ["id", "username", "email", "role", "is_active", "otp_enabled", "last_login", "date_joined",
                  "projects"]  # fmt: skip

    def get_role(self, user):
        return role_of(user)

    def get_otp_enabled(self, user):
        otp = getattr(user, "otp", None)
        return bool(otp and otp.confirmed_at)

    def get_projects(self, user):
        return [{"id": p.id, "name": p.name, "owner": p.owner_id == user.pk} for p in projects_for(user)][:50]


class UserViewSet(viewsets.ReadOnlyModelViewSet):
    permission_classes = [IsAdmin]
    serializer_class = UserSerializer

    def get_queryset(self):
        return User.objects.filter(is_staff=True).select_related("otp").order_by("username")

    def partial_update(self, request, pk=None):
        """{"role": "admin"|"operator", "is_active": bool}. An admin cannot demote or switch off themself, so
        the platform always keeps an admin who can get back in."""
        user = self.get_object()
        changes = {}
        if "role" in request.data:
            role = request.data["role"]
            if role not in Invite.Role.values:
                return Response({"detail": "role is admin or operator"}, status=400)
            changes["is_superuser"] = role == Invite.Role.ADMIN
        if "is_active" in request.data:
            changes["is_active"] = bool(request.data["is_active"])
        if user.pk == request.user.pk and (changes.get("is_superuser") is False or changes.get("is_active") is False):
            return Response({"detail": "You cannot take away your own admin rights or switch yourself off"},
                            status=400)  # fmt: skip
        for field, value in changes.items():
            setattr(user, field, value)
        user.save(update_fields=list(changes) or None)
        AuditLog.record(AuditLog.Kind.CONFIG, None, actor=request.user, action="user_updated", user=user.username,
                        **{k: v for k, v in changes.items()})  # fmt: skip
        return Response(UserSerializer(user).data)

    def destroy(self, request, pk=None):
        """Delete someone for good ({"transfer_to": user id}, else to the admin deleting): the projects they own go
        to that person; their own things (second factor, notifications and their settings, memberships, reset
        links) go with them; what they did stays, under their name (audit log, jobs, revisions). Never oneself, so
        the platform always keeps an admin."""
        user = self.get_object()
        if user.pk == request.user.pk:
            return Response({"detail": "You cannot delete yourself"}, status=400)
        heir = request.user
        if request.data.get("transfer_to"):
            heir = User.objects.filter(pk=request.data["transfer_to"], is_staff=True, is_active=True).first()
            if heir is None or heir.pk == user.pk:
                return Response({"transfer_to": ["Pick an active person other than the one deleted"]}, status=400)
        username = user.username
        with transaction.atomic():
            owned = list(Project.objects.filter(owner=user).values_list("name", flat=True))
            Project.objects.filter(owner=user).update(owner=heir)
            ProjectMember.objects.filter(user=heir, project__owner=heir).delete()  # an owner is not also a member
            user.delete()
        AuditLog.record(AuditLog.Kind.CONFIG, None, actor=request.user, action="user_deleted", user=username,
                        projects_to=heir.username, projects=owned)  # fmt: skip
        return Response({"deleted": username, "projects_to": heir.username, "projects": owned})

    @action(detail=True, methods=["post"], url_path="reset-link")
    def reset_link(self, request, pk=None):
        """A one-time link for someone who cannot sign in: they set a new password with it ({"reset_2fa": true}
        for a lost phone: the authenticator is set up again). Any earlier open link of theirs stops working. The
        link is in this response only."""
        user = self.get_object()
        if not user.is_active:
            return Response({"detail": "Switch the account on first"}, status=400)
        reset_2fa = bool(request.data.get("reset_2fa"))
        token = secrets.token_urlsafe(32)
        now = timezone.now()
        with transaction.atomic():
            PasswordReset.objects.filter(user=user, used_at=None, revoked_at=None).update(revoked_at=now)
            expires_at = now + timedelta(hours=RESET_HOURS)
            PasswordReset.objects.create(user=user, token_hash=_hash(token), reset_2fa=reset_2fa,
                                         created_by=request.user, expires_at=expires_at)  # fmt: skip
        AuditLog.record(AuditLog.Kind.CONFIG, None, actor=request.user, action="password_reset_link",
                        user=user.username, reset_2fa=reset_2fa)  # fmt: skip
        return Response({"url": f"/reset/{token}", "hours": RESET_HOURS}, status=201)

    @action(detail=False, methods=["get"])
    def directory(self, request):
        """Names to share a project with; open to everyone signed in (no e-mails, no roles)."""
        return Response([{"id": u.id, "username": u.username} for u in self.get_queryset().filter(is_active=True)])

    def get_permissions(self):
        if self.action == "directory":
            return [IsAuthenticated(), SecondFactorDone()]
        return super().get_permissions()


# --- invites ------------------------------------------------------------------------------------------
class InviteSerializer(serializers.ModelSerializer):
    created_by = serializers.CharField(source="created_by.username", read_only=True, default=None)
    accepted_by = serializers.CharField(source="accepted_by.username", read_only=True, default=None)
    is_open = serializers.BooleanField(read_only=True)
    projects = serializers.PrimaryKeyRelatedField(queryset=Project.objects.all(), many=True, required=False)

    class Meta:
        model = Invite
        fields = ["id", "email", "role", "projects", "created_by", "created_at", "expires_at", "accepted_at",
                  "accepted_by", "revoked_at", "is_open"]  # fmt: skip
        read_only_fields = ["expires_at", "accepted_at", "revoked_at"]


class InviteViewSet(viewsets.ModelViewSet):
    permission_classes = [IsAdmin]
    serializer_class = InviteSerializer
    http_method_names = ["get", "post", "delete"]

    def get_queryset(self):
        return Invite.objects.select_related("created_by", "accepted_by").prefetch_related("projects")

    def create(self, request, *args, **kwargs):
        """The link is in this response only: the platform keeps just a hash of it."""
        ser = self.get_serializer(data=request.data)
        ser.is_valid(raise_exception=True)
        token = secrets.token_urlsafe(32)
        invite = ser.save(created_by=request.user, token_hash=_hash(token),
                          expires_at=timezone.now() + timedelta(days=INVITE_DAYS))  # fmt: skip
        AuditLog.record(AuditLog.Kind.CONFIG, invite, actor=request.user, action="invite_created", role=invite.role,
                        email=invite.email)  # fmt: skip
        return Response({**InviteSerializer(invite).data, "url": f"/invite/{token}"}, status=201)

    def destroy(self, request, *args, **kwargs):
        """Revoke: the link stops working; the row stays for the record."""
        invite = self.get_object()
        if invite.is_open:
            invite.revoked_at = timezone.now()
            invite.save(update_fields=["revoked_at", "updated_at"])
            AuditLog.record(AuditLog.Kind.CONFIG, invite, actor=request.user, action="invite_revoked")
        return Response(InviteSerializer(invite).data)


def _open_invite(token: str) -> Invite | None:
    invite = Invite.objects.filter(token_hash=_hash(token or "")).first()
    return invite if invite and invite.is_open else None


@api_view(["GET", "POST"])
@permission_classes([AllowAny])
def accept_invite(request, token: str):
    """GET: is the link valid, and for what role. POST {"username", "password"}: create the account, sign in."""
    invite = _open_invite(token)
    if invite is None:
        return Response({"detail": "This invite link is not valid any more: ask an admin for a new one"},
                        status=status.HTTP_404_NOT_FOUND)  # fmt: skip
    if request.method == "GET":
        return Response({"role": invite.role, "email": invite.email})
    enforce_csrf(request)
    username = str(request.data.get("username") or "").strip()
    password = str(request.data.get("password") or "")
    if not username or User.objects.filter(username__iexact=username).exists():
        return Response({"username": ["Choose another username"]}, status=400)
    try:
        User.username_validator(username)  # create_user does not check it: letters, digits and @.+-_ only
    except ValidationError as exc:
        return Response({"username": exc.messages}, status=400)
    if len(username) > 150:
        return Response({"username": ["At most 150 characters"]}, status=400)
    candidate = User(username=username, email=invite.email)
    try:
        validate_password(password, candidate)
    except ValidationError as exc:
        return Response({"password": exc.messages}, status=400)
    with transaction.atomic():
        invite = Invite.objects.select_for_update().get(pk=invite.pk)
        if not invite.is_open:  # two tabs, one link
            return Response({"detail": "This invite was just used"}, status=409)
        user = User.objects.create_user(username, email=invite.email, password=password, is_staff=True,
                                        is_superuser=invite.role == Invite.Role.ADMIN)  # fmt: skip
        for project in invite.projects.all():
            ProjectMember.objects.get_or_create(project=project, user=user, defaults={"added_by": invite.created_by})
        invite.accepted_at = timezone.now()
        invite.accepted_by = user
        invite.save(update_fields=["accepted_at", "accepted_by", "updated_at"])
    AuditLog.record(AuditLog.Kind.CONFIG, invite, actor=user, action="invite_accepted", role=invite.role)
    login(request, user, backend="django.contrib.auth.backends.ModelBackend")
    from .views import _me

    return Response(_me(user), status=201)


@api_view(["POST"])
@permission_classes([IsAuthenticated, SecondFactorDone])
@throttle_classes([Heavy])
def change_password(request):
    """{"current", "new"}: the current password too, so a session left open cannot lock its owner out. The other
    sessions of this account end (the password is part of each); this one stays signed in."""
    user = request.user
    if not user.check_password(str(request.data.get("current") or "")):
        return Response({"current": ["Wrong password"]}, status=400)
    new = str(request.data.get("new") or "")
    try:
        validate_password(new, user)
    except ValidationError as exc:
        return Response({"new": exc.messages}, status=400)
    user.set_password(new)
    user.save(update_fields=["password"])
    update_session_auth_hash(request, user)
    AuditLog.record(AuditLog.Kind.CONFIG, None, actor=user, action="password_changed")
    return Response({"ok": True})


def _open_reset(token: str) -> PasswordReset | None:
    reset = PasswordReset.objects.select_related("user").filter(token_hash=_hash(token or "")).first()
    return reset if reset and reset.is_open else None


@api_view(["GET", "POST"])
@permission_classes([AllowAny])
def accept_reset(request, token: str):
    """GET: whose link it is. POST {"password"}: the new password. Not a sign-in: they sign in after, with the
    second factor if they still have one, so a leaked link alone opens nothing (with reset_2fa, the first sign-in
    sets up a new one before anything else)."""
    reset = _open_reset(token)
    if reset is None:
        return Response({"detail": "This link is not valid any more: ask an admin for a new one"},
                        status=status.HTTP_404_NOT_FOUND)  # fmt: skip
    user = reset.user
    if request.method == "GET":
        return Response({"username": user.username, "reset_2fa": reset.reset_2fa})
    enforce_csrf(request)
    password = str(request.data.get("password") or "")
    try:
        validate_password(password, user)
    except ValidationError as exc:
        return Response({"password": exc.messages}, status=400)
    with transaction.atomic():
        reset = PasswordReset.objects.select_for_update().select_related("user").get(pk=reset.pk)
        if not reset.is_open:  # two tabs, one link
            return Response({"detail": "This link was just used"}, status=409)
        user.set_password(password)
        user.save(update_fields=["password"])
        if reset.reset_2fa:
            OperatorOTP.objects.filter(user=user).delete()
        reset.used_at = timezone.now()
        reset.save(update_fields=["used_at", "updated_at"])
    AuditLog.record(AuditLog.Kind.CONFIG, None, actor=user, action="password_reset", reset_2fa=reset.reset_2fa)
    return Response({"ok": True, "username": user.username})


# --- projects -----------------------------------------------------------------------------------------
class ProjectSerializer(serializers.ModelSerializer):
    owner_name = serializers.CharField(source="owner.username", read_only=True)
    members = serializers.SerializerMethodField()
    sites = serializers.IntegerField(source="site_count", read_only=True, default=0)
    domains = serializers.IntegerField(source="domain_count", read_only=True, default=0)
    can_manage = serializers.SerializerMethodField()

    class Meta:
        model = Project
        fields = ["id", "name", "description", "owner", "owner_name", "members", "sites", "domains", "can_manage",
                  "created_at"]  # fmt: skip
        read_only_fields = ["owner", "created_at"]

    def get_members(self, project):
        return [{"id": m.user_id, "username": m.user.username} for m in project.memberships.all()]

    def get_can_manage(self, project):
        return can_manage(self.context["request"].user, project)


class ProjectViewSet(viewsets.ModelViewSet):
    serializer_class = ProjectSerializer
    http_method_names = ["get", "post", "patch", "delete"]

    def get_queryset(self):
        return self._annotated(projects_for(self.request.user))

    @staticmethod
    def _annotated(qs):
        return (
            qs.select_related("owner").prefetch_related("memberships__user")
            .annotate(domain_count=Count("domains", distinct=True), site_count=Count("domains__site", distinct=True))
            .order_by("name", "pk")  # a grouped query drops Meta.ordering
        )  # fmt: skip

    def perform_create(self, serializer):
        project = serializer.save(owner=self.request.user)
        AuditLog.record(AuditLog.Kind.CONFIG, project, actor=self.request.user, action="project_created")

    def _guard(self, project):
        if not can_manage(self.request.user, project):
            raise PermissionDenied("Only the project's owner or an admin can do this")

    def perform_update(self, serializer):
        self._guard(serializer.instance)
        serializer.save()

    def destroy(self, request, *args, **kwargs):
        project = self.get_object()
        self._guard(project)
        if project.domains.exists():
            return Response({"detail": "Move or delete the project's domains and sites first"}, status=409)
        AuditLog.record(AuditLog.Kind.CONFIG, None, actor=request.user, action="project_deleted", name=project.name)
        project.delete()
        return Response(status=204)

    @action(detail=True, methods=["post"])
    def share(self, request, pk=None):
        """{"user": id} gives them access; {"user": id, "remove": true} takes it away."""
        project = self.get_object()
        self._guard(project)
        user = User.objects.filter(pk=request.data.get("user"), is_staff=True, is_active=True).first()
        if user is None:
            return Response({"detail": "No such user"}, status=400)
        if request.data.get("remove"):
            ProjectMember.objects.filter(project=project, user=user).delete()
        elif user.pk != project.owner_id:
            ProjectMember.objects.get_or_create(project=project, user=user, defaults={"added_by": request.user})
        AuditLog.record(AuditLog.Kind.CONFIG, project, actor=request.user, action="project_shared",
                        user=user.username, removed=bool(request.data.get("remove")))  # fmt: skip
        return Response(self.get_serializer(self.get_queryset().get(pk=project.pk)).data)

    @action(detail=True, methods=["post"])
    def transfer(self, request, pk=None):
        """{"user": id, "keep_access": bool}: they own the project from now on, with its domains, sites and jobs
        (the project alone decides who sees them). The previous owner stays a member with keep_access, else loses
        it (an admin sees everything anyway). The owner's and admins' to do."""
        project = self.get_object()
        self._guard(project)
        heir = User.objects.filter(pk=request.data.get("user"), is_staff=True, is_active=True).first()
        if heir is None or heir.pk == project.owner_id:
            return Response({"user": ["Pick an active person other than the owner"]}, status=400)
        previous = project.owner
        with transaction.atomic():
            project.owner = heir
            project.save(update_fields=["owner", "updated_at"])
            ProjectMember.objects.filter(project=project, user=heir).delete()  # an owner is not also a member
            if request.data.get("keep_access"):
                ProjectMember.objects.get_or_create(project=project, user=previous,
                                                    defaults={"added_by": request.user})  # fmt: skip
        AuditLog.record(AuditLog.Kind.CONFIG, project, actor=request.user, action="project_transferred",
                        previous=previous.username, owner=heir.username,
                        kept_access=bool(request.data.get("keep_access")))  # fmt: skip
        # as it is now, also to a previous owner who no longer sees it
        return Response(self.get_serializer(self._annotated(Project.objects.filter(pk=project.pk)).get()).data)


# --- Claude API ---------------------------------------------------------------------------------------
def _claude(account: ClaudeAccount) -> dict:
    return {"has_key": account.has_key, "key_hint": account.key_hint(), "model": account.model,
            "models": [{"value": v, "label": label} for v, label in MODELS], "is_active": account.is_active,
            "last_check": account.last_check, "updated_at": account.updated_at}  # fmt: skip


@api_view(["GET", "PUT"])
@permission_classes([IsAdmin])
def claude_settings(request):
    """The key is write-only: it is never sent back, only its first and last characters."""
    account = ClaudeAccount.current()
    if request.method == "PUT":
        changed = []
        key = str(request.data.get("api_key") or "").strip()
        if key:
            if not key.startswith("sk-ant-"):
                return Response({"api_key": ["A Claude API key starts with sk-ant-"]}, status=400)
            account.credentials = {"api_key": key}
            account.last_check = {}
            changed.append("api_key")
        if request.data.get("remove_key"):
            account.credentials, account.last_check = {}, {}
            changed.append("api_key_removed")
        if "model" in request.data:
            if request.data["model"] not in dict(MODELS):
                return Response({"model": ["Unknown model"]}, status=400)
            account.model = request.data["model"]
            changed.append("model")
        if "is_active" in request.data:
            account.is_active = bool(request.data["is_active"])
            changed.append("is_active")
        account.save()
        AuditLog.record(AuditLog.Kind.CONFIG, account, actor=request.user, action="claude_updated", fields=changed)
    return Response(_claude(account))


@api_view(["POST"])
@permission_classes([IsAdmin])
@throttle_classes([Heavy])
def claude_check(request):
    """A free call (look up the chosen model) that proves the key works and the model is available to it."""
    import anthropic

    account = ClaudeAccount.current()
    result = {"checked_at": timezone.now().isoformat()}
    try:
        info = account.client().models.retrieve(account.model)
        result.update(ok=True, model=info.id, display_name=info.display_name)
    except ValueError as exc:
        result.update(ok=False, error=str(exc))
    except anthropic.AuthenticationError:
        result.update(ok=False, error="The key was rejected: check it in the Claude Console")
    except anthropic.PermissionDeniedError:
        result.update(ok=False, error="The key has no access to this model")
    except anthropic.NotFoundError:
        result.update(ok=False, error=f"{account.model} is not available to this key")
    except anthropic.APIConnectionError:
        result.update(ok=False, error="Cannot reach api.anthropic.com from the platform")
    except anthropic.APIStatusError as exc:
        result.update(ok=False, error=f"Claude API error {exc.status_code}: {exc.message}"[:300])
    account.last_check = result
    account.save(update_fields=["last_check", "updated_at"])
    return Response(_claude(account))
