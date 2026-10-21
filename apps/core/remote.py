"""Run work on the worker that holds the SSH key it needs, and wait for the answer.

The web app holds no private SSH key: a request that has to reach a server (an audit, a rollback, deleting a
site) hands the work to the deploy or provisioning worker and waits for it. A remote task answers
{"ok": value} or {"error": "<exception name>", "detail": "..."}; the exceptions it declares are raised again
here with their message, so views handle them as before, and anything else becomes RemoteFailed.
"""

import functools
import logging

from celery import shared_task
from celery.exceptions import TimeoutError as CeleryTimeout
from django.conf import settings

log = logging.getLogger(__name__)


class RemoteFailed(Exception):
    """The worker failed unexpectedly, or did not answer in time."""


def remote_task(*expected: type[Exception]):
    def deco(fn):
        @shared_task(name=f"{fn.__module__}.{fn.__name__}", ignore_result=False)
        @functools.wraps(fn)
        def run(*args):
            try:
                return {"ok": fn(*args)}
            except expected as exc:
                return {"error": type(exc).__name__, "detail": str(exc)}
            except Exception as exc:  # noqa: BLE001 - reported to the waiting request, logged in full here
                log.exception("remote task %s failed", fn.__name__)
                return {"error": "", "detail": f"{type(exc).__name__}: {exc}"[:500]}

        run.expected = {e.__name__: e for e in expected}
        return run

    return deco


def call(task, *args, queue: str, timeout: float = 120):
    if settings.CELERY_TASK_ALWAYS_EAGER:  # tests and single-process dev: no worker, run it here
        reply = task(*args)
    else:
        try:
            reply = task.apply_async(args=args, queue=queue).get(timeout=timeout)
        except CeleryTimeout as exc:
            raise RemoteFailed(f"no answer from the {queue} worker in {timeout:.0f}s: is it running?") from exc
    if "ok" in reply:
        return reply["ok"]
    exc_class = task.expected.get(reply["error"], RemoteFailed)
    raise exc_class(reply["detail"])
