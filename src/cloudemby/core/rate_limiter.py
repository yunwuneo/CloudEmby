"""Async token bucket rate limiter and exponential backoff retry helper."""

from __future__ import annotations

import asyncio
import random
import time
from collections.abc import Awaitable, Callable


class AsyncTokenBucket:
    """Asynchronous token bucket limiter for outgoing cloud drive requests."""

    def __init__(self, qps: float = 5.0, capacity: float | None = None) -> None:
        if qps <= 0:
            raise ValueError("qps must be > 0")
        self._rate = float(qps)
        self._capacity = float(capacity) if capacity is not None else max(1.0, float(qps))
        self._tokens = self._capacity
        self._updated_at = time.monotonic()
        self._lock = asyncio.Lock()

    @property
    def qps(self) -> float:
        return self._rate

    def update_rate(self, qps: float) -> None:
        if qps <= 0:
            raise ValueError("qps must be > 0")
        self._rate = float(qps)
        self._capacity = max(1.0, self._rate)
        self._tokens = min(self._tokens, self._capacity)

    async def acquire(self, tokens: float = 1.0) -> None:
        """Wait asynchronously until `tokens` are available and consume them."""
        if tokens <= 0:
            return
        if tokens > self._capacity:
            tokens = self._capacity

        async with self._lock:
            while True:
                now = time.monotonic()
                elapsed = max(0.0, now - self._updated_at)
                self._updated_at = now
                self._tokens = min(self._capacity, self._tokens + elapsed * self._rate)
                if self._tokens >= tokens:
                    self._tokens -= tokens
                    return
                wait_seconds = (tokens - self._tokens) / self._rate
                await asyncio.sleep(wait_seconds)


async def retry_with_backoff[T](
    fn: Callable[[], Awaitable[T]],
    *,
    max_attempts: int = 3,
    base_delay: float = 0.5,
    max_delay: float = 8.0,
    jitter: float = 0.2,
    retry_on: tuple[type[BaseException], ...] = (Exception,),
    should_retry: Callable[[BaseException], bool] | None = None,
) -> T:
    """Retry an async callable with exponential backoff and bounded jitter."""
    if max_attempts < 1:
        raise ValueError("max_attempts must be >= 1")

    last_exc: BaseException | None = None
    for attempt in range(1, max_attempts + 1):
        try:
            return await fn()
        except retry_on as exc:
            last_exc = exc
            if should_retry is not None and not should_retry(exc):
                raise
            if attempt >= max_attempts:
                raise
            delay = min(max_delay, base_delay * (2 ** (attempt - 1)))
            if jitter > 0:
                delay += random.uniform(0.0, delay * jitter)
            await asyncio.sleep(delay)

    assert last_exc is not None  # pragma: no cover
    raise last_exc
