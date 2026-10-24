"""The migrations a change adds must suit a blue-green deploy (deploy.sh): for a few seconds the old web runs on
the new schema, and a rollback runs the old code on it for good. So a migration may add, never take away.

Refused (exit 1): removing or renaming a column or a table, raw SQL, a column that allowed NULL turned NOT NULL (the
old code may still leave it empty). A new NOT NULL column on a table the old code inserts into wants a db_default.
A migration that must break the rule says so in a line `# deploy: destructive-ok <why>` and goes out in two
deploys: first the code that no longer needs the column, then the migration ("expand, then contract").

    python deploy/ci/check_migrations.py <base commit>   # the migrations added since it
"""

import os
import subprocess
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
OK_MARK = "# deploy: destructive-ok"


def added(base: str) -> list[Path]:
    pattern = "apps/*/migrations/0*.py"
    out = subprocess.run(["git", "diff", "--name-only", "--diff-filter=A", base, "HEAD", "--", pattern], cwd=ROOT,
                         capture_output=True, text=True, check=True).stdout  # fmt: skip
    return [ROOT / line for line in out.split() if line]


def problems(path: Path, loader) -> list[str]:
    from django.db import migrations

    refused = (migrations.RemoveField, migrations.DeleteModel, migrations.RenameField, migrations.RenameModel,
               migrations.AlterModelTable, migrations.RunSQL)  # fmt: skip
    app, name = path.parts[-3], path.stem
    migration = loader.disk_migrations[(app, name)]
    state = loader.project_state((app, name), at_end=False).clone()  # the schema the old code runs on
    errors = []
    for op in migration.operations:  # each against the schema as the operations before it left it
        where = f"{path.relative_to(ROOT)}: {op.describe()}"
        if isinstance(op, refused):
            errors.append(where)
        elif isinstance(op, migrations.AlterField) and not op.field.null:
            model = state.models.get((app, op.model_name_lower))
            old = model.fields.get(op.name) if model else None
            if old is not None and old.null:
                errors.append(f"{where}: NULL allowed before, not now (the old code may still leave it empty)")
        op.state_forwards(app, state)
    return errors


def main(base: str) -> int:
    paths = added(base)
    if not paths:
        print("no new migrations")
        return 0
    sys.path.insert(0, str(ROOT))
    os.environ.setdefault("DJANGO_SETTINGS_MODULE", "config.settings")
    os.environ.setdefault("DJANGO_SECRET_KEY", "migration-check-only")
    import django

    django.setup()
    from django.db.migrations.loader import MigrationLoader

    loader = MigrationLoader(None, ignore_no_migrations=True)
    failed = False
    for path in paths:
        errors = problems(path, loader)
        if errors and OK_MARK not in path.read_text():
            failed = True
            for e in errors:
                print(f"::error::{e}: not safe while the old web still runs (or after a rollback); mark the file "
                      f"'{OK_MARK} <why>' and ship the code that stops using it first")  # fmt: skip
        else:
            print(f"ok: {path.relative_to(ROOT)}" + (" (marked destructive-ok)" if errors else ""))
    return 1 if failed else 0


if __name__ == "__main__":
    sys.exit(main(sys.argv[1]))
