"""What can go wrong, in words for the operator. apps.api.files maps each class to one HTTP status."""


class FileError(Exception):
    """The operation cannot be done as asked (400)."""


class PathDenied(FileError):
    """Outside the allowed directories, or the server refuses it (403)."""


class FileConflict(FileError):
    """The file changed on the server since it was opened, or another save is in progress (409)."""


class TooLarge(FileError):
    """Over the editor or transfer size limit (413)."""


class SshFailed(FileError):
    """The server could not be reached over SSH/SFTP (502)."""


ALL = (FileError, PathDenied, FileConflict, TooLarge, SshFailed)
