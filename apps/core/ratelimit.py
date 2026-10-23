"""Shared external-API rate limiter (fixed one-minute window).

Backed by Redis so all Celery workers share the same budget per API family; the in-memory
backend is for tests and single-process dev.
"""

import asyncio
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


_cooldowns: dict[str, float] = {}


def set_cooldown(family: str, seconds: float) -> None:
    """Pause the whole family (all workers), e.g. after a 429 from the provider. Never shortens a pause."""
    until = time.time() + seconds
    if settings.RATE_LIMIT_BACKEND == "memory":
        with _lock:
            _cooldowns[family] = max(_cooldowns.get(family, 0), until)
        return
    r = _redis()
    key = f"cooldown:{family}"
    current = float(r.get(key) or 0)
    if until > current:
        r.set(key, until, ex=int(seconds) + 5)


def _cooldown_left(family: str) -> float:
    if settings.RATE_LIMIT_BACKEND == "memory":
        until = _cooldowns.get(family, 0)
    else:
        until = float(_redis().get(f"cooldown:{family}") or 0)
    return max(0.0, until - time.time())


def acquire(family: str, limit: int | None = None) -> None:
    """Consume one call from the family's per-minute budget or raise RateLimited. `limit` is the budget of a
    family that is not in API_RATE_LIMITS (one per egress proxy: apps.infra.egress); else the settings' own."""
    left = _cooldown_left(family)
    if left > 0:
        raise RateLimited(family, left)
    limit = limit or settings.API_RATE_LIMITS.get(family)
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


async def wait_for_slot(family: str, max_wait: float = 120) -> None:
    """Async variant: sleep until a slot is free; give up (RateLimited) after max_wait seconds."""
    waited = 0.0
    while True:
        try:
            acquire(family)
            return
        except RateLimited as exc:
            if waited + exc.retry_after > max_wait:
                raise
            pause = min(exc.retry_after, 5.0)
            await asyncio.sleep(pause)
            waited += pause


def reset_memory() -> None:
    with _lock:
        _memory.clear()
        _cooldowns.clear()
