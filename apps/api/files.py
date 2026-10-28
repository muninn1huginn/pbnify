"""Server file manager API (admins): /api/servers/<id>/files/…

Arguments are validated here; the operation itself runs on the deploy worker (apps.infra.files), which holds
the deploy key, and this module only waits for it. Uploads and downloads pass through FILE_TRANSFER_DIR, a
volume the web app and the worker both mount, so large files never travel through the task queue.
"""

import uuid

from django.conf import settings
from django.http import StreamingHttpResponse
from django.shortcuts import get_object_or_404
from django.utils.http import content_disposition_header
from rest_framework import serializers, status, viewsets
from rest_framework.decorators import action
from rest_framework.parsers import FormParser, JSONParser, MultiPartParser
from rest_framework.response import Response

from apps.core import remote
from apps.core.models import AuditLog
from apps.infra import tasks as infra_tasks
from apps.infra.files import paths
from apps.infra.files.errors import FileConflict, FileError, PathDenied, SshFailed, TooLarge
from apps.infra.files.fs import UNREACHABLE_FOR, unreachable
from apps.infra.files.manager import decode_text, transfer_dir
from apps.infra.models import FileVersion, Server

from .permissions import IsAdmin, SecondFactorDone

STATUS = [(FileConflict, 409), (TooLarge, 413), (PathDenied, 403), (SshFailed, 502), (FileError, 400)]


# --- arguments ----------------------------------------------------------------------------------------------
class PathArg(serializers.Serializer):
    path = serializers.CharField(max_length=4096, trim_whitespace=False, required=False)


class SearchArg(serializers.Serializer):
    path = serializers.CharField(max_length=4096, trim_whitespace=False, required=False)
    q = serializers.CharField(min_length=2, max_length=200)


class SaveArg(serializers.Serializer):
    path = serializers.CharField(max_length=4096, trim_whitespace=False)
    content = serializers.CharField(allow_blank=True, trim_whitespace=False,
                                    max_length=settings.FILE_MANAGER_MAX_EDIT_BYTES)  # fmt: skip
    expected_sha256 = serializers.RegexField(r"^[0-9a-f]{64}$")
    bom = serializers.BooleanField(default=False)


class MakeArg(serializers.Serializer):
    directory = serializers.CharField(max_length=4096, trim_whitespace=False)
    name = serializers.CharField(max_length=255, trim_whitespace=False)
    kind = serializers.ChoiceField(choices=["file", "dir"])


class RenameArg(serializers.Serializer):
    path = serializers.CharField(max_length=4096, trim_whitespace=False)
    name = serializers.CharField(max_length=255, trim_whitespace=False)


class Paths(serializers.ListField):
    child = serializers.CharField(max_length=4096, trim_whitespace=False)
    min_length, max_length = 1, 500


class BatchArg(serializers.Serializer):
    items = Paths()
    destination = serializers.CharField(max_length=4096, trim_whitespace=False)


class RemoveArg(serializers.Serializer):
    items = Paths()
    confirm = serializers.BooleanField()

    def validate_confirm(self, value):
        if not value:
            raise serializers.ValidationError("Deleting needs confirm: true")
        return value


class RestoreArg(serializers.Serializer):
    expected_sha256 = serializers.RegexField(r"^[0-9a-f]{64}$")


class RootsArg(serializers.Serializer):
    roots = serializers.ListField(child=serializers.CharField(max_length=4096), max_length=20)


def _args(serializer_class, data) -> dict:
    ser = serializer_class(data=data)
    ser.is_valid(raise_exception=True)
    return dict(ser.validated_data)


# --- the view -----------------------------------------------------------------------------------------------
class ServerFilesViewSet(viewsets.ViewSet):
    permission_classes = [IsAdmin, SecondFactorDone]
    parser_classes = [JSONParser, MultiPartParser, FormParser]

    def _server(self, server_pk) -> Server:
        servers = Server.objects.select_related("provider").exclude(status=Server.Status.DELETED)
        return get_object_or_404(servers, pk=server_pk)

    def _run(self, server, op: str, params: dict, timeout: float = 120) -> Response | dict:
        """The operation on the deploy worker; its result, or the error as a response with a fitting status. A server
        SSH just failed to reach is answered at once (a web thread held for each try was what it cost)."""
        if why := unreachable(server.pk):
            return Response({"detail": f"{why}. Not tried again for up to {UNREACHABLE_FOR} s.",
                             "error": "SshFailed"}, status=status.HTTP_502_BAD_GATEWAY)  # fmt: skip
        try:
            return remote.call(infra_tasks.file_op, server.pk, self.request.user.pk, op, params, queue="deploy",
                               timeout=timeout)  # fmt: skip
        except FileError as exc:
            code = next(c for cls, c in STATUS if isinstance(exc, cls))
            return Response({"detail": str(exc), "error": type(exc).__name__}, status=code)
        except remote.RemoteFailed as exc:
            return Response({"detail": f"The deploy worker failed: {exc}"[:500], "error": "RemoteFailed"},
                            status=status.HTTP_502_BAD_GATEWAY)  # fmt: skip

    def _respond(self, result, code=status.HTTP_200_OK) -> Response:
        return result if isinstance(result, Response) else Response(result, status=code)

    def list(self, request, server_pk=None):
        """Entries of a directory (?path=, default: the first allowed root)."""
        params = _args(PathArg, request.query_params)
        return self._respond(self._run(self._server(server_pk), "listdir", {"path": params.get("path")}))

    @action(detail=False, methods=["get"])
    def read(self, request, server_pk=None):
        params = _args(PathArg, request.query_params)
        if "path" not in params:
            return Response({"detail": "path is required"}, status=400)
        return self._respond(self._run(self._server(server_pk), "read", params))

    @action(detail=False, methods=["get"])
    def search(self, request, server_pk=None):
        params = _args(SearchArg, request.query_params)
        args = {"path": params.get("path"), "query": params["q"]}
        return self._respond(self._run(self._server(server_pk), "search", args, timeout=300))

    @action(detail=False, methods=["post"])
    def save(self, request, server_pk=None):
        """{path, content, expected_sha256, bom}: 409 if the file changed since it was opened."""
        return self._respond(self._run(self._server(server_pk), "save", _args(SaveArg, request.data)))

    # Not "create"/"delete": a ViewSet method named after an HTTP verb or a router action would also answer it.
    @action(detail=False, methods=["post"])
    def make(self, request, server_pk=None):
        """{directory, name, kind: file|dir}: a new empty file or directory."""
        return self._respond(self._run(self._server(server_pk), "make", _args(MakeArg, request.data)), 201)

    @action(detail=False, methods=["post"])
    def rename(self, request, server_pk=None):
        return self._respond(self._run(self._server(server_pk), "rename", _args(RenameArg, request.data)))

    @action(detail=False, methods=["post"])
    def move(self, request, server_pk=None):
        return self._respond(self._run(self._server(server_pk), "move", _args(BatchArg, request.data), timeout=300))

    @action(detail=False, methods=["post"])
    def copy(self, request, server_pk=None):
        return self._respond(self._run(self._server(server_pk), "copy", _args(BatchArg, request.data), timeout=600))

    @action(detail=False, methods=["post"])
    def remove(self, request, server_pk=None):
        """{items: [...], confirm: true}: files, symlinks (not their targets) and directories with their contents."""
        params = _args(RemoveArg, request.data)
        return self._respond(self._run(self._server(server_pk), "remove", {"items": params["items"]}, timeout=300))

    @action(detail=False, methods=["get"])
    def download(self, request, server_pk=None):
        params = _args(PathArg, request.query_params)
        if "path" not in params:
            return Response({"detail": "path is required"}, status=400)
        result = self._run(self._server(server_pk), "download", params, timeout=900)
        if isinstance(result, Response):
            return result
        local = transfer_dir() / paths.valid_name(result["token"])

        def chunks():
            try:
                with local.open("rb") as f:
                    while chunk := f.read(256 * 1024):
                        yield chunk
            finally:
                local.unlink(missing_ok=True)

        response = StreamingHttpResponse(chunks(), content_type="application/octet-stream")
        response["Content-Disposition"] = content_disposition_header(True, result["name"])
        response["Content-Length"] = str(result["size"])
        response["X-Content-Type-Options"] = "nosniff"
        return response

    @action(detail=False, methods=["post"])
    def upload(self, request, server_pk=None):
        """multipart: directory, files (one or more), overwrite ("true" to replace files of the same name)."""
        server = self._server(server_pk)
        files = request.FILES.getlist("files")
        directory = request.data.get("directory")
        if not files or not directory:
            return Response({"detail": "directory and files are required"}, status=400)
        overwrite = str(request.data.get("overwrite", "")).lower() in ("1", "true", "yes")
        uploaded = []
        for f in files:
            if f.size > settings.FILE_MANAGER_MAX_TRANSFER_BYTES:
                return Response({"detail": f"{f.name} is larger than {settings.FILE_MANAGER_MAX_TRANSFER_BYTES:,} "
                                           "bytes", "uploaded": uploaded}, status=413)  # fmt: skip
            local = transfer_dir() / uuid.uuid4().hex
            with local.open("wb") as out:
                for chunk in f.chunks():
                    out.write(chunk)
            result = self._run(server, "upload", {"token": local.name, "directory": directory, "name": f.name,
                                                  "overwrite": overwrite}, timeout=900)  # fmt: skip
            local.unlink(missing_ok=True)  # the worker removes it; this covers a worker that never ran
            if isinstance(result, Response):
                result.data["uploaded"] = uploaded
                return result
            uploaded.append(result["path"])
        return Response({"uploaded": uploaded}, status=201)

    # --- versions: stored on the platform, read without the server
    def _versions(self, server, path):
        return FileVersion.objects.filter(server=server, path=paths.normalize(path, paths.roots_of(server))[0])

    @action(detail=False, methods=["get"])
    def versions(self, request, server_pk=None):
        server = self._server(server_pk)
        path = request.query_params.get("path", "")
        try:
            rows = self._versions(server, path).select_related("saved_by")
        except PathDenied as exc:
            return Response({"detail": str(exc)}, status=403)
        return Response([{"id": v.pk, "path": v.path, "created_at": v.created_at, "size": v.size, "reason": v.reason,
                          "sha256": v.sha256, "saved_by": v.saved_by.username if v.saved_by else None}
                         for v in rows])  # fmt: skip

    @action(detail=False, methods=["get"], url_path=r"versions/(?P<version_pk>\d+)")
    def version(self, request, server_pk=None, version_pk=None):
        v = get_object_or_404(FileVersion, server=self._server(server_pk), pk=version_pk)
        return Response({"id": v.pk, "path": v.path, "created_at": v.created_at, "sha256": v.sha256,
                         "content": decode_text(bytes(v.content))})  # fmt: skip

    @action(detail=False, methods=["post"], url_path=r"versions/(?P<version_pk>\d+)/restore")
    def restore(self, request, server_pk=None, version_pk=None):
        """{expected_sha256} of the file as it is now: the version replaces it (and is kept as a version too)."""
        params = _args(RestoreArg, request.data)
        return self._respond(self._run(self._server(server_pk), "restore",
                                       {"version_id": int(version_pk), **params}))  # fmt: skip

    # --- allowed directories
    @action(detail=False, methods=["get", "put"])
    def roots(self, request, server_pk=None):
        """GET: the allowed directories. PUT {"roots": [...]}: replace them; [] = the default (the sites root)."""
        server = self._server(server_pk)
        if request.method == "PUT":
            try:
                roots = paths.clean_roots(_args(RootsArg, request.data)["roots"])
            except FileError as exc:
                return Response({"detail": str(exc)}, status=400)
            AuditLog.record(AuditLog.Kind.CONFIG, server, actor=request.user, action="file_roots",
                            old=server.file_roots, new=roots)  # fmt: skip
            server.file_roots = roots
            server.save(update_fields=["file_roots", "updated_at"])
        return Response({"roots": paths.roots_of(server), "custom": bool(server.file_roots),
                         "default": paths.default_roots(server), "system": list(paths.SYSTEM_DIRS)})  # fmt: skip
