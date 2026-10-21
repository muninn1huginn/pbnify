"""File manager: browse and edit files on a server over SFTP, inside the directories allowed for it.

    errors   what the operator is told (each maps to one HTTP status in apps.api.files)
    fs       how files are reached: SFTP as the deploy user, or a local directory for fake servers
    paths    which directories are allowed and how a path is checked against them
    manager  the operations: listdir, read, search, save, restore, make, rename, move, copy, remove, transfers
    ops      the entry point the deploy worker runs for the web app (apps.infra.tasks.file_op)

The web app holds no SSH key: every operation runs on the deploy worker (apps.core.remote), which logs in as
the deploy user. That user owns the sites root and nothing of the system, so the server's own permissions
back every check made here. Uploads and downloads pass through FILE_TRANSFER_DIR, a volume both mount.
"""
