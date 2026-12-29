"""Bounded LRU+TTL cache and shield-isolated AsyncSingleflight deduplicator."""

from __future__ import annotations

import asyncio
import contextlib
import time
from collections import OrderedDict
from collections.abc import Awaitable, Callable, Hashable
from typing import Any


class BoundedTTLCache[K: Hashable, V]:
    """In-memory bounded LRU cache with per-entry TTL expiration."""

    def __init__(self, maxsize: int = 4096, default_ttl: float = 1200.0) -> None:
        if maxsize < 1:
            raise ValueError("maxsize must be >= 1")
        if default_ttl <= 0:
            raise ValueError("default_ttl must be > 0")
        self._maxsize = maxsize
        self._default_ttl = float(default_ttl)
        self._store: OrderedDict[K, tuple[V, float]] = OrderedDict()
        self._hits = 0
        self._misses = 0
        self._evictions = 0
        self._expirations = 0

    def _prune_expired_front(self, now: float) -> None:
        expired_keys = [k for k, (_, exp) in self._store.items() if exp <= now]
        for k in expired_keys:
            self._store.pop(k, None)
            self._expirations += 1

    def get(self, key: K) -> V | None:
        """Retrieve a value if present and not expired; updates LRU position."""
        entry = self._store.get(key)
        if entry is None:
            self._misses += 1
            return None
        value, expires_at = entry
        if time.monotonic() >= expires_at:
            self._store.pop(key, None)
            self._expirations += 1
            self._misses += 1
            return None
        self._store.move_to_end(key)
        self._hits += 1
        return value

    def set(self, key: K, value: V, ttl: float | None = None) -> None:
        """Store a value with optional per-entry TTL (seconds)."""
        effective_ttl = self._default_ttl if ttl is None else float(ttl)
        if effective_ttl <= 0:
            self._store.pop(key, None)
            return

        now = time.monotonic()
        expires_at = now + effective_ttl
        if key in self._store:
            self._store[key] = (value, expires_at)
            self._store.move_to_end(key)
            return

        if len(self._store) >= self._maxsize:
            self._prune_expired_front(now)
        while len(self._store) >= self._maxsize:
            self._store.popitem(last=False)
            self._evictions += 1

        self._store[key] = (value, expires_at)

    def delete(self, key: K) -> bool:
        """Remove a specific key from the cache."""
        return self._store.pop(key, None) is not None

    def invalidate_where(self, predicate: Callable[[K], bool]) -> int:
        """Remove all keys matching `predicate` and return the count removed."""
        to_delete = [k for k in self._store if predicate(k)]
        for k in to_delete:
            self._store.pop(k, None)
        return len(to_delete)

    def invalidate_prefix(self, prefix: Any) -> int:
        """Remove keys starting with `prefix` (supports str keys and tuple keys)."""

        def _matches(key: K) -> bool:
            if isinstance(key, str) and isinstance(prefix, str):
                return key.startswith(prefix)
            if isinstance(key, tuple) and key:
                return key[0] == prefix
            return False

        return self.invalidate_where(_matches)

    def clear(self) -> None:
        """Remove all cached entries."""
        self._store.clear()

    def set_default_ttl(self, default_ttl: float) -> None:
        """Update the default TTL (seconds) for newly inserted cache entries."""
        if default_ttl <= 0:
            raise ValueError("default_ttl must be > 0")
        self._default_ttl = float(default_ttl)

    def __len__(self) -> int:
        return len(self._store)

    def stats(self) -> dict[str, Any]:
        """Return cache utilization and hit/miss statistics."""
        now = time.monotonic()
        self._prune_expired_front(now)
        total = self._hits + self._misses
        hit_rate = round(self._hits / total, 4) if total > 0 else 0.0
        return {
            "size": len(self._store),
            "maxsize": self._maxsize,
            "default_ttl": self._default_ttl,
            "hits": self._hits,
            "misses": self._misses,
            "evictions": self._evictions,
            "expirations": self._expirations,
            "hit_rate": hit_rate,
        }


class AsyncSingleflight:
    """Coalesce concurrent async calls for the same key.

    Each upstream call runs in its own task and callers wait via `asyncio.shield`
    so a single client disconnect never cancels an in-flight shared operation.
    Exceptions are never cached.
    """

    def __init__(self) -> None:
        self._inflight: dict[Hashable, asyncio.Task[Any]] = {}

    @staticmethod
    def _consume_exception(task: asyncio.Task[Any]) -> None:
        if task.cancelled():
            return
        with contextlib.suppress(Exception):
            task.exception()

    async def do[T](
        self,
        key: Hashable,
        factory: Callable[[], Awaitable[T]],
        *,
        timeout: float | None = None,
    ) -> T:
        """Execute `factory()` once per concurrent `key` and share its result."""
        task = self._inflight.get(key)
        if task is None or task.done():

            async def _runner() -> T:
                try:
                    if timeout is not None:
                        return await asyncio.wait_for(factory(), timeout=timeout)
                    return await factory()
                finally:
                    current = self._inflight.get(key)
                    if current is task_ref:
                        self._inflight.pop(key, None)

            task_ref: asyncio.Task[Any] = asyncio.create_task(_runner())
            task_ref.add_done_callback(self._consume_exception)
            self._inflight[key] = task_ref
            task = task_ref

        if timeout is not None:
            return await asyncio.wait_for(asyncio.shield(task), timeout=timeout)
        return await asyncio.shield(task)

    @property
    def inflight_count(self) -> int:
        return len(self._inflight)
