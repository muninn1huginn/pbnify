"""Shared external-API rate limiter (fixed one-minute window).

Backed by Redis so all Celery workers share the same budget per API family; the in-memory
backend is for tests and single-process dev.
"""

import threading
import time

from django.conf import settings


class RateLimited(Exception):
    def __init__(self, family: str, retry_after: float):
        super().__init__(f"Rate limit for '{family}' exhausted, retry in {retry_after:.0f}s")
        self.family = family
        self.retry_after = retry_after


_memory: dict[tuple[str, int], int] = {}
_lock = threading.Lock()


def _redis():
    import redis

    return redis.Redis.from_url(settings.CELERY_BROKER_URL)


def acquire(family: str) -> None:
    """Consume one call from the family's per-minute budget or raise RateLimited."""
    limit = settings.API_RATE_LIMITS.get(family)
    if not limit:
        return
    now = time.time()
    window = int(now // 60)
    retry_after = 60 - (now % 60)
    if settings.RATE_LIMIT_BACKEND == "memory":
        with _lock:
            count = _memory.get((family, window), 0) + 1
            _memory[(family, window)] = count
    else:
        key = f"ratelimit:{family}:{window}"
        pipe = _redis().pipeline()
        pipe.incr(key)
        pipe.expire(key, 120)
        count = pipe.execute()[0]
    if count > limit:
        raise RateLimited(family, retry_after)


def reset_memory() -> None:
    with _lock:
        _memory.clear()
