"""Health check of a Celery worker's container (docker-compose.yml): its node answers a ping through the broker.

    python deploy/worker_health.py <node name, as in its -n: provisioning, deploy, ...>

Celery alone, not Django (well under a second): the worker's main process answers even while every child runs a
task, so a busy worker is healthy and only one that does not consume (crashed, stuck, cut off from Redis) is not.
deploy.sh waits for every container to be healthy before a deploy counts as done.
"""

import os
import socket
import sys

from celery import Celery


def main() -> int:
    node = f"{sys.argv[1]}@{socket.gethostname()}"
    app = Celery(broker=os.environ.get("REDIS_URL", "redis://localhost:6379/0"))
    try:
        replies = app.control.ping(destination=[node], timeout=5)
    except Exception as exc:  # noqa: BLE001 - the broker unreachable: unhealthy, said in the check's output
        print(f"{node}: {type(exc).__name__}: {exc}")
        return 1
    print(f"{node}: {'pong' if replies else 'no answer'}")
    return 0 if replies else 1


if __name__ == "__main__":
    sys.exit(main())
