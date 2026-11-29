"""Durable, generation-aware table snapshots backed by ``diskcache``.

Eager tables are still served from RAM. This store only adds restart recovery:
a complete generation is staged under its own key, then made active by moving a
small pointer key. ``diskcache`` writes values atomically (pickle to a temporary
file followed by a rename), so a crash cannot expose a half-written generation.

Lazy slices of the snapshot mart are small keyed entries with the same
generation id. Retention is handled by one bounded FanoutCache shared by both
kinds of entry; no separate SQLite database or file juggling is involved.
"""

from __future__ import annotations

import asyncio
import datetime as dt
from dataclasses import asdict
from pathlib import Path
from typing import Any

from diskcache import FanoutCache

from app.core.cache_types import DatasetVersion

TableData = tuple[list[str], list[list[Any]]]

_FORMAT_VERSION = 1
_ACTIVE_KEY = "tables:active"
_SNAPSHOT_PREFIX = "tables:snapshot:"
_LAZY_PREFIX = "tables:lazy:"


def _filter_value(value: Any) -> str:
    return str(value)[:10]


def _now() -> str:
    return dt.datetime.now(dt.timezone.utc).isoformat(timespec="seconds")


def _lazy_key(generation_id: str, table: str, column: str, value: Any) -> str:
    return f"{_LAZY_PREFIX}{generation_id}|{table}|{column}|{_filter_value(value)}"


class DiskSnapshotStore:
    def __init__(self, directory: Path | None, *, size_limit_mb: int = 512,
                 shards: int = 4) -> None:
        self._directory = directory.expanduser() if directory is not None else None
        self._cache: FanoutCache | None = (
            FanoutCache(
                str(self._directory),
                shards=shards,
                timeout=5,
                size_limit=max(1, size_limit_mb) * 1024 * 1024,
                eviction_policy="least-recently-used",
            )
            if self._directory is not None else None
        )

    @property
    def enabled(self) -> bool:
        return self._cache is not None

    @property
    def directory(self) -> Path | None:
        return self._directory

    @property
    def path(self) -> Path | None:
        """Kept for status payloads that used to expose the SQLite file."""
        return self._directory

    async def restore(self, table_names: list[str]) -> dict[str, Any]:
        if self._cache is None:
            return {"restored": False, "reason": "disabled"}
        return await asyncio.to_thread(self._restore_sync, list(table_names))

    async def stage_generation(
        self,
        tables: dict[str, TableData],
        table_names: list[str],
        generation: DatasetVersion,
    ) -> str:
        if self._cache is None:
            raise RuntimeError("diskcache table snapshot store is disabled")
        return await asyncio.to_thread(
            self._stage_generation_sync, tables, list(table_names), generation)

    async def activate(self, staged_key: str) -> None:
        if self._cache is None:
            raise RuntimeError("diskcache table snapshot store is disabled")
        await asyncio.to_thread(self._activate_sync, staged_key)

    async def discard(self, staged_key: str | None) -> None:
        if self._cache is None or not staged_key:
            return
        await asyncio.to_thread(self._cache.delete, staged_key)

    async def read_lazy_slice(
        self,
        generation_id: str,
        table_name: str,
        column: str,
        value: Any,
    ) -> TableData | None:
        if self._cache is None:
            return None
        key = _lazy_key(generation_id, table_name, column, value)
        entry = await asyncio.to_thread(self._cache.get, key)
        if entry is None:
            return None
        return (list(entry["columns"]), [list(row) for row in entry["rows"]])

    async def write_lazy_slice(
        self,
        generation_id: str,
        table_name: str,
        column: str,
        value: Any,
        columns: list[str],
        rows: list[list[Any]],
    ) -> bool:
        if self._cache is None:
            return False
        key = _lazy_key(generation_id, table_name, column, value)
        entry = {"columns": list(columns), "rows": [list(row) for row in rows]}
        await asyncio.to_thread(self._cache.set, key, entry)
        return True

    async def clear(self) -> None:
        if self._cache is None:
            return
        await asyncio.to_thread(self._cache.clear)

    def close(self) -> None:
        if self._cache is not None:
            self._cache.close()

    def info(self) -> dict[str, Any]:
        if self._cache is None:
            return {"persistent_enabled": False}
        return {
            "persistent_enabled": True,
            "persistent_disk_entries": len(self._cache),
            "persistent_disk_size_bytes": self._cache.volume(),
            "persistent_disk_path": str(self._directory),
        }

    # -- synchronous internals (always called through asyncio.to_thread) ----

    def _restore_sync(self, table_names: list[str]) -> dict[str, Any]:
        assert self._cache is not None
        try:
            generation_id = self._cache.get(_ACTIVE_KEY)
            if not generation_id:
                return {"restored": False, "reason": "missing"}
            payload = self._cache.get(f"{_SNAPSHOT_PREFIX}{generation_id}")
            if not isinstance(payload, dict):
                return {"restored": False, "reason": "missing"}
            if int(payload.get("format_version", 0)) != _FORMAT_VERSION:
                raise ValueError(
                    f"Unsupported snapshot format: {payload.get('format_version')}")

            stored = payload["tables"]
            missing = sorted(set(table_names) - set(stored))
            if missing:
                raise ValueError(f"Snapshot is missing tables: {', '.join(missing)}")
            tables: dict[str, TableData] = {}
            metadata: dict[str, dict[str, Any]] = {}
            for name in table_names:
                entry = stored[name]
                columns = [str(column) for column in entry["columns"]]
                rows = [list(row) for row in entry["rows"]]
                if len(columns) != len(set(columns)):
                    raise ValueError(f"Snapshot columns changed: {name}")
                if any(len(row) != len(columns) for row in rows):
                    raise ValueError(f"Snapshot row width changed: {name}")
                if len(rows) != int(entry["rows_expected"]):
                    raise ValueError(f"Snapshot row count changed: {name}")
                tables[name] = (columns, rows)
                metadata[name] = {
                    "rows": len(rows),
                    "loaded_at": str(entry["loaded_at"]),
                    "storage": "ram+diskcache",
                }

            generation_data = payload.get("generation")
            generation = (DatasetVersion(**generation_data)
                          if generation_data is not None else None)
            return {
                "restored": True,
                "generation": generation,
                "generation_id": str(payload["generation_id"]),
                "committed_at": str(payload["committed_at"]),
                "tables": tables,
                "metadata": metadata,
            }
        except (OSError, TypeError, ValueError, KeyError) as exc:
            return {"restored": False, "reason": str(exc), "error": str(exc)}

    def _stage_generation_sync(
        self,
        tables: dict[str, TableData],
        table_names: list[str],
        generation: DatasetVersion,
    ) -> str:
        assert self._cache is not None
        if set(tables) != set(table_names):
            raise ValueError("snapshot table set is incomplete")
        stored: dict[str, dict[str, Any]] = {}
        for name in table_names:
            columns, rows = tables[name]
            if not columns or len(set(columns)) != len(columns):
                raise ValueError(f"invalid snapshot columns: {name}")
            if any(len(row) != len(columns) for row in rows):
                raise ValueError(f"snapshot row width mismatch: {name}")
            stored[name] = {
                "columns": list(columns),
                "rows": [list(row) for row in rows],
                "rows_expected": len(rows),
                "loaded_at": _now(),
            }
        generation_id = generation.generation_id
        key = f"{_SNAPSHOT_PREFIX}{generation_id}"
        self._cache.set(key, {
            "format_version": _FORMAT_VERSION,
            "generation": asdict(generation),
            "generation_id": generation_id,
            "committed_at": _now(),
            "tables": stored,
        })
        return key

    def _activate_sync(self, staged_key: str) -> None:
        assert self._cache is not None
        generation_id = staged_key[len(_SNAPSHOT_PREFIX):]
        if self._cache.get(staged_key) is None:
            raise ValueError("staged snapshot is missing")
        previous = self._cache.get(_ACTIVE_KEY)
        self._cache.set(_ACTIVE_KEY, generation_id)
        if previous and previous != generation_id:
            self._cache.delete(f"{_SNAPSHOT_PREFIX}{previous}")
            prefix = _LAZY_PREFIX + str(previous) + "|"
            # FanoutCache spreads keys across shards and does not expose a
            # combined iterkeys(), so walk each shard explicitly.
            for shard in self._cache._shards:
                for key in list(shard.iterkeys()):
                    if isinstance(key, str) and key.startswith(prefix):
                        self._cache.delete(key)
