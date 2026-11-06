"""Smoke test of the built image, run inside it before it is pushed (.forgejo/workflows/ci.yml, job "image"):

    docker run --rm -e DJANGO_SECRET_KEY=… "$IMAGE" python deploy/ci/image_smoke.py

The test suite runs in a uv environment with the dev dependencies; production runs this image. What only the image
can say is checked here:
  1. every module the code imports, at the top of a file or inside a function, is in the image (an import inside a
     function only fails when that function runs: a package the tests' environment happens to have, production not);
  2. every module of the apps imports, with the production settings;
  3. Django's deploy checks pass (errors fail, warnings are shown);
  4. the migrations apply to an empty database;
  5. every task the beat schedules and every route's module is a registered Celery task;
  6. the console's frontend and static files are in the image.
Exit 1 with every failure listed.
"""

import ast
import importlib
import importlib.util
import os
import sys
import tempfile
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
SOURCES = ("apps", "config")
failures: list[str] = []


def fail(message: str) -> None:
    failures.append(message)
    print(f"FAIL {message}", flush=True)


def guarded(node: ast.AST, parents: dict) -> bool:
    """An import inside `try: … except ImportError` (or ModuleNotFoundError): optional on purpose."""
    while node in parents:
        node = parents[node]
        if isinstance(node, ast.Try):
            for handler in node.handlers:
                names = [handler.type] if not isinstance(handler.type, ast.Tuple) else handler.type.elts
                if any(isinstance(n, ast.Name) and n.id in ("ImportError", "ModuleNotFoundError") for n in names):
                    return True
    return False


def imported_modules() -> dict[str, str]:
    """{top-level module: where it is first imported} for every absolute import in the sources."""
    found: dict[str, str] = {}
    for base in SOURCES:
        for path in sorted((ROOT / base).rglob("*.py")):
            tree = ast.parse(path.read_text(encoding="utf-8"), str(path))
            parents = {child: node for node in ast.walk(tree) for child in ast.iter_child_nodes(node)}
            for node in ast.walk(tree):
                if isinstance(node, ast.Import):
                    names = [a.name for a in node.names]
                elif isinstance(node, ast.ImportFrom) and node.level == 0 and node.module:
                    names = [node.module]
                else:
                    continue
                if guarded(node, parents):
                    continue
                for name in names:
                    found.setdefault(name.split(".")[0], f"{path.relative_to(ROOT)}:{node.lineno}")
    return found


def check_imports_resolve() -> None:
    for module, where in sorted(imported_modules().items()):
        if importlib.util.find_spec(module) is None:
            fail(f"{module} is imported ({where}) but is not in the image")


def check_modules_import() -> None:
    for base in SOURCES:
        for path in sorted((ROOT / base).rglob("*.py")):
            rel = path.relative_to(ROOT).with_suffix("")
            name = ".".join(rel.parts).removesuffix(".__init__")
            if "migrations" in rel.parts or name in ("config.wsgi", "config.asgi"):
                continue  # migrations run below; the servers' entry points start nothing here
            try:
                importlib.import_module(name)
            except Exception as exc:  # noqa: BLE001 - every failure is listed, not the first only
                fail(f"import {name}: {type(exc).__name__}: {exc}")


def check_django() -> None:
    from django.core.management import call_command
    from django.core.management.base import SystemCheckError

    try:
        call_command("check", "--deploy", fail_level="ERROR")
    except SystemCheckError as exc:
        fail(f"manage.py check --deploy: {exc}")
    try:
        call_command("migrate", interactive=False, verbosity=0)
    except Exception as exc:  # noqa: BLE001 - said, with the next checks still run
        fail(f"migrate on an empty database: {type(exc).__name__}: {exc}")


def check_celery() -> None:
    from django.conf import settings

    from config.celery import app

    app.loader.import_default_modules()
    for entry, spec in settings.CELERY_BEAT_SCHEDULE.items():
        if spec["task"] not in app.tasks:
            fail(f"beat entry {entry!r}: task {spec['task']} is not registered")
    for pattern in settings.CELERY_TASK_ROUTES:
        module = pattern.removesuffix(".*")
        if not any(name.startswith(f"{module}.") for name in app.tasks):
            fail(f"route {pattern!r}: no task of {module} is registered")


def check_files() -> None:
    from django.conf import settings

    if not (Path(settings.FRONTEND_DIST) / "index.html").is_file():
        fail(f"{settings.FRONTEND_DIST}/index.html is not in the image: the frontend was not built into it")
    static = Path(settings.STATIC_ROOT)
    if not static.is_dir() or not any(static.iterdir()):
        fail(f"{static} is empty: collectstatic did not run")


def main() -> int:
    sys.path.insert(0, str(ROOT))
    os.chdir(ROOT)
    database = Path(tempfile.mkdtemp()) / "smoke.sqlite3"
    os.environ["DATABASE_URL"] = f"sqlite:///{database}"  # an empty database of its own, never the real one
    os.environ.setdefault("DJANGO_SETTINGS_MODULE", "config.settings")
    check_imports_resolve()
    import django

    django.setup()
    for check in (check_modules_import, check_django, check_celery, check_files):
        check()
    print(f"image smoke: {'FAILED, ' + str(len(failures)) + ' problems' if failures else 'ok'}", flush=True)
    return 1 if failures else 0


if __name__ == "__main__":
    sys.exit(main())
