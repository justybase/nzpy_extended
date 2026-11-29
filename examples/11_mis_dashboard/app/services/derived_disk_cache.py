"""Durable on-disk cache for derived MIS payloads (diskcache pattern).

The table cache in CachedMISRepository keeps the seeded MIS_* rows on disk so a
restart does not query Netezza.  Derived payloads (a hierarchy level, its
measures, its scope) are a second layer: they are cheap to recompute from RAM
but still cost CPU on every cold start and every drill click.  Storing them in a
sharded diskcache gives a warm start and keeps repeated clicks off both the
database and the aggregation code.

Keys always include the in-memory snapshot id and the effective user scope, so
a refresh (or a different persona) can never read a stale or foreign payload.
"""

from __future__ import annotations

import asyncio
import hashlib
from pathlib import Path
from typing import Any

from diskcache import FanoutCache


class DerivedDiskCache:
    def __init__(self, directory: str | Path, *, size_limit_mb: int = 256,
                 shards: int = 4, ttl_seconds: int | None = None) -> None:
        self._directory = str(directory)
        self._ttl = ttl_seconds
        self._cache = FanoutCache(
            self._directory,
            shards=shards,
            timeout=5,
            size_limit=max(1, size_limit_mb) * 1024 * 1024,
            eviction_policy="least-recently-used",
        )

    @staticmethod
    def key(*parts: Any) -> str:
        signature = "|".join(str(part) for part in parts)
        return hashlib.sha1(signature.encode(), usedforsecurity=False).hexdigest()

    async def get(self, key: str) -> dict[str, Any] | None:
        return await asyncio.to_thread(self._cache.get, key)

    async def set(self, key: str, payload: dict[str, Any]) -> None:
        await asyncio.to_thread(self._cache.set, key, payload, self._ttl)

    async def clear(self) -> None:
        await asyncio.to_thread(self._cache.clear)

    def close(self) -> None:
        self._cache.close()

    def info(self) -> dict[str, Any]:
        return {
            "derived_disk_enabled": True,
            "derived_disk_entries": len(self._cache),
            "derived_disk_size_bytes": self._cache.volume(),
            "derived_disk_path": self._directory,
        }
