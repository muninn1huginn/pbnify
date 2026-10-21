"""The one entry point the deploy worker runs for the web app: an allowed operation with validated arguments.

Arguments are validated at the API boundary (apps.api.files); here they are only passed on.
"""

from django.contrib.auth import get_user_model

from .errors import FileError
from .manager import FileManager

OPERATIONS = frozenset({"listdir", "read", "search", "save", "restore", "make", "rename", "move", "copy",
                        "remove", "download", "upload"})  # fmt: skip


def run(server_id: int, user_id: int | None, op: str, params: dict) -> dict:
    from ..models import Server

    if op not in OPERATIONS:
        raise FileError(f"Unknown operation {op!r}")
    server = Server.objects.select_related("provider").get(pk=server_id)
    user = get_user_model().objects.filter(pk=user_id).first() if user_id else None
    return getattr(FileManager(server, user), op)(**params)
