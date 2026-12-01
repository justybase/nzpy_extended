"""Durable per-user Flat report layouts.

A layout stores the column order, per-column filters, sort and frozen-column
choice for one report. Users can keep several named layouts, switch between
them, and mark one as the report default; the implicit ``Default`` layout
always exists and is never written to disk.

The store uses the same ``diskcache`` package as the table/derived caches, but
a separate directory and key namespace. Keys always include the effective user
code and report id, so one persona can never read another persona's layout.
"""

from __future__ import annotations

import asyncio
import datetime as dt
import hashlib
import logging
import re
from pathlib import Path
from typing import Any

from diskcache import FanoutCache

logger = logging.getLogger(__name__)

DEFAULT_NAME = "Default"
FLAT_REPORTS = frozenset({
    "hierarchy_drill", "product_drill", "product_matrix", "product_nested",
})

_MAX_NAME = 60
_MAX_LAYOUTS = 100
_MAX_COLUMNS = 200
_MAX_FILTERS = 50
_CONTROL = re.compile(r"[\x00-\x1f\x7f]")


class FlatPreferenceError(ValueError):
    """A layout payload failed validation."""


def _now() -> str:
    return dt.datetime.now(dt.timezone.utc).isoformat(timespec="seconds")


def _hash(user: str, report: str, name: str) -> str:
    signature = f"{user}|{report}|{name}"
    return hashlib.sha1(signature.encode(), usedforsecurity=False).hexdigest()


def _check_report(report: str) -> None:
    if report not in FLAT_REPORTS:
        raise FlatPreferenceError(f"Unknown Flat report: {report}")


def _check_name(name: str) -> str:
    value = str(name or "").strip()
    if not value:
        raise FlatPreferenceError("Layout name is required")
    if len(value) > _MAX_NAME:
        raise FlatPreferenceError(
            f"Layout name must be at most {_MAX_NAME} characters")
    if _CONTROL.search(value):
        raise FlatPreferenceError("Layout name contains control characters")
    if value.casefold() == DEFAULT_NAME.casefold():
        raise FlatPreferenceError(
            f"{DEFAULT_NAME} is built in and cannot be overwritten")
    return value


def _check_state(
    column_order: Any, filters: Any, sort: Any, freeze_columns: Any,
    *,
    sorts: Any = None,
    column_widths: Any = None,
    hidden_columns: Any = None,
    search: Any = "",
    freeze_count: Any = 2,
    panel: Any = False,
) -> tuple[list[str], dict[str, str], dict[str, Any] | None, bool,
           list[dict[str, Any]], dict[str, int], list[str], str, int, bool]:
    if not isinstance(column_order, list):
        raise FlatPreferenceError("column_order must be a list")
    if len(column_order) > _MAX_COLUMNS:
        raise FlatPreferenceError("column_order is too long")
    order: list[str] = []
    for key in column_order:
        value = str(key or "").strip()
        if not value or len(value) > 100:
            raise FlatPreferenceError("column_order contains an invalid key")
        if value not in order:
            order.append(value)

    if not isinstance(filters, dict):
        raise FlatPreferenceError("filters must be an object")
    if len(filters) > _MAX_FILTERS:
        raise FlatPreferenceError("Too many column filters")
    clean_filters: dict[str, str] = {}
    for key, value in filters.items():
        raw_key = str(key or "").strip()
        text = str(value or "").strip()
        if not raw_key or len(raw_key) > 100 or len(text) > 200:
            raise FlatPreferenceError("Invalid column filter")
        if text:
            clean_filters[raw_key] = text

    clean_sort: dict[str, Any] | None = None
    if sort is not None:
        if not isinstance(sort, dict):
            raise FlatPreferenceError("sort must be an object or null")
        sort_key = str(sort.get("key") or "").strip()
        direction = sort.get("dir")
        if not sort_key or len(sort_key) > 100:
            raise FlatPreferenceError("sort.key is invalid")
        if direction not in (-1, 1):
            raise FlatPreferenceError("sort.dir must be -1 or 1")
        clean_sort = {"key": sort_key, "dir": int(direction)}

    clean_sorts: list[dict[str, Any]] = []
    if sorts is not None:
        if not isinstance(sorts, list) or len(sorts) > 4:
            raise FlatPreferenceError("sorts must be a list of up to 4 keys")
        for entry in sorts:
            if not isinstance(entry, dict):
                raise FlatPreferenceError("sorts contains an invalid entry")
            key = str(entry.get("key") or "").strip()
            direction = entry.get("dir")
            if not key or len(key) > 100 or direction not in (-1, 1):
                raise FlatPreferenceError("sorts contains an invalid key")
            item = {"key": key, "dir": int(direction)}
            if item not in clean_sorts:
                clean_sorts.append(item)
    if clean_sort is None and clean_sorts:
        clean_sort = clean_sorts[0]

    clean_widths: dict[str, int] = {}
    if column_widths is not None:
        if not isinstance(column_widths, dict):
            raise FlatPreferenceError("column_widths must be an object")
        if len(column_widths) > _MAX_COLUMNS:
            raise FlatPreferenceError("Too many column widths")
        for key, value in column_widths.items():
            clean_key = str(key or "").strip()
            if not clean_key or len(clean_key) > 100:
                raise FlatPreferenceError("column_widths has an invalid key")
            if isinstance(value, bool) or not isinstance(value, int):
                raise FlatPreferenceError("column_widths values must be integers")
            if not 40 <= value <= 900:
                raise FlatPreferenceError(
                    "column width must be between 40 and 900 pixels")
            clean_widths[clean_key] = value

    clean_hidden: list[str] = []
    if hidden_columns is not None:
        if not isinstance(hidden_columns, list) or len(hidden_columns) > _MAX_COLUMNS:
            raise FlatPreferenceError("hidden_columns must be a short list")
        for key in hidden_columns:
            value = str(key or "").strip()
            if not value or len(value) > 100:
                raise FlatPreferenceError("hidden_columns has an invalid key")
            if value not in clean_hidden:
                clean_hidden.append(value)

    clean_search = str(search or "")[:200]
    if freeze_count is not None:
        if isinstance(freeze_count, bool) or not isinstance(freeze_count, int):
            raise FlatPreferenceError("freeze_count must be an integer")
        if not 0 <= freeze_count <= 50:
            raise FlatPreferenceError("freeze_count must be between 0 and 50")
    if not isinstance(panel, bool):
        raise FlatPreferenceError("panel must be a boolean")
    if not isinstance(freeze_columns, bool):
        raise FlatPreferenceError("freeze_columns must be a boolean")
    return (order, clean_filters, clean_sort, freeze_columns, clean_sorts,
            clean_widths, clean_hidden, clean_search, freeze_count, panel)


class FlatPreferenceService:
    def __init__(self, directory: Path | None, *, size_limit_mb: int = 16,
                 shards: int = 2) -> None:
        self._directory = (
            directory.expanduser() if directory is not None else None)
        self._cache: FanoutCache | None = None
        if self._directory is not None:
            try:
                self._cache = FanoutCache(
                    str(self._directory),
                    shards=shards,
                    timeout=5,
                    size_limit=max(1, size_limit_mb) * 1024 * 1024,
                    eviction_policy="least-recently-used",
                )
            except Exception:
                # Layouts are a convenience, not report data. A broken or
                # read-only preference directory must not stop the dashboard.
                logger.warning(
                    "Flat layout store unavailable at %s; using defaults",
                    self._directory, exc_info=True)
        self._lock = asyncio.Lock()

    @property
    def enabled(self) -> bool:
        return self._cache is not None

    @property
    def directory(self) -> Path | None:
        return self._directory

    def close(self) -> None:
        if self._cache is not None:
            self._cache.close()
            self._cache = None

    @staticmethod
    def _index_key(user: str, report: str) -> str:
        return f"flat-prefs:index:{user}:{report}"

    @staticmethod
    def _active_key(user: str, report: str) -> str:
        return f"flat-prefs:active:{user}:{report}"

    @staticmethod
    def _report_default_key(user: str, report: str) -> str:
        return f"flat-prefs:report-default:{user}:{report}"

    @staticmethod
    def _config_key(user: str, report: str, name: str) -> str:
        return f"flat-prefs:cfg:{_hash(user, report, name)}"

    @staticmethod
    def _default_payload(report: str) -> dict[str, Any]:
        return {
            "report": report,
            "name": DEFAULT_NAME,
            "column_order": [],
            "filters": {},
            "sort": None,
            "sorts": [],
            "column_widths": {},
            "hidden_columns": [],
            "search": "",
            "freeze_columns": True,
            "freeze_count": 2,
            "panel": False,
            "updated_at": None,
            "builtin": True,
        }

    async def get(self, user: str, report: str) -> dict[str, Any]:
        _check_report(report)
        if self._cache is None:
            return self._payload(user, report, [])
        return await asyncio.to_thread(self._get_sync, user, report)

    async def save(self, user: str, report: str, name: str,
                   column_order: Any, filters: Any, sort: Any,
                   freeze_columns: Any = True, *,
                   sorts: Any = None, column_widths: Any = None,
                   hidden_columns: Any = None, search: Any = "",
                   freeze_count: Any = 2, panel: Any = False) -> dict[str, Any]:
        _check_report(report)
        clean_name = _check_name(name)
        (order, clean_filters, clean_sort, freeze, clean_sorts, widths,
         hidden, clean_search, clean_freeze_count,
         clean_panel) = _check_state(
            column_order, filters, sort, freeze_columns,
            sorts=sorts, column_widths=column_widths,
            hidden_columns=hidden_columns, search=search,
            freeze_count=freeze_count, panel=panel)
        if self._cache is None:
            raise FlatPreferenceError("Flat layout persistence is disabled")
        async with self._lock:
            return await asyncio.to_thread(
                self._save_sync, user, report, clean_name,
                order, clean_filters, clean_sort, freeze,
                clean_sorts, widths, hidden, clean_search,
                clean_freeze_count, clean_panel)

    async def activate(self, user: str, report: str,
                       name: str) -> dict[str, Any]:
        _check_report(report)
        clean_name = (
            DEFAULT_NAME
            if str(name or "").strip().casefold() == DEFAULT_NAME.casefold()
            else _check_name(name)
        )
        if self._cache is None:
            return self._payload(user, report, [])
        async with self._lock:
            return await asyncio.to_thread(
                self._activate_sync, user, report, clean_name)

    async def delete(self, user: str, report: str, name: str) -> dict[str, Any]:
        _check_report(report)
        if str(name or "").strip().casefold() == DEFAULT_NAME.casefold():
            raise FlatPreferenceError(
                f"The {DEFAULT_NAME} layout cannot be deleted")
        clean_name = _check_name(name)
        if self._cache is None:
            return self._payload(user, report, [])
        async with self._lock:
            return await asyncio.to_thread(
                self._delete_sync, user, report, clean_name)

    async def reset(self, user: str, report: str) -> dict[str, Any]:
        _check_report(report)
        if self._cache is None:
            return self._payload(user, report, [])
        async with self._lock:
            return await asyncio.to_thread(
                self._activate_sync, user, report, DEFAULT_NAME)

    async def set_default(self, user: str, report: str,
                          name: str) -> dict[str, Any]:
        """Open this layout automatically when the report starts."""
        _check_report(report)
        clean_name = _check_name(name)
        if self._cache is None:
            raise FlatPreferenceError("Flat layout persistence is disabled")
        async with self._lock:
            return await asyncio.to_thread(
                self._set_default_sync, user, report, clean_name)

    async def clear_default(self, user: str, report: str) -> dict[str, Any]:
        """Clear the report default and keep the current layout active."""
        _check_report(report)
        if self._cache is None:
            return self._payload(user, report, [])
        async with self._lock:
            return await asyncio.to_thread(
                self._clear_default_sync, user, report)

    # -- synchronous internals --------------------------------------------

    def _get_sync(self, user: str, report: str) -> dict[str, Any]:
        assert self._cache is not None
        return self._payload(user, report, self._names(user, report))

    def _save_sync(self, user: str, report: str, name: str,
                   column_order: list[str], filters: dict[str, str],
                   sort: dict[str, Any] | None, freeze_columns: bool,
                   sorts: list[dict[str, Any]],
                   column_widths: dict[str, int],
                   hidden_columns: list[str], search: str,
                   freeze_count: int, panel: bool) -> dict[str, Any]:
        assert self._cache is not None
        names = self._names(user, report)
        for existing in names:
            if existing != name and existing.casefold() == name.casefold():
                raise FlatPreferenceError(
                    f"A layout named {existing!r} already exists")
        if name not in names and len(names) >= _MAX_LAYOUTS:
            raise FlatPreferenceError(
                f"A report can keep at most {_MAX_LAYOUTS} saved layouts")
        payload = {
            "report": report,
            "name": name,
            "column_order": column_order,
            "filters": filters,
            "sort": sort,
            "sorts": sorts,
            "column_widths": column_widths,
            "hidden_columns": hidden_columns,
            "search": search,
            "freeze_columns": freeze_columns,
            "freeze_count": freeze_count,
            "panel": panel,
            "updated_at": _now(),
            "builtin": False,
        }
        self._cache.set(self._config_key(user, report, name), payload)
        if name not in names:
            names.append(name)
        self._cache.set(self._index_key(user, report), names)
        self._cache.set(self._active_key(user, report), name)
        return self._payload(user, report, names)

    def _activate_sync(self, user: str, report: str,
                       name: str) -> dict[str, Any]:
        assert self._cache is not None
        names = self._names(user, report)
        if name != DEFAULT_NAME and name not in names:
            raise FlatPreferenceError(f"Unknown layout: {name}")
        self._cache.set(self._active_key(user, report), name)
        return self._payload(user, report, names)

    def _delete_sync(self, user: str, report: str,
                     name: str) -> dict[str, Any]:
        assert self._cache is not None
        names = self._names(user, report)
        if name in names:
            names.remove(name)
            self._cache.set(self._index_key(user, report), names)
        self._cache.delete(self._config_key(user, report, name))
        active = self._active(user, report, names)
        if active == name:
            self._cache.set(self._active_key(user, report), DEFAULT_NAME)
        if self._default_name(user, report, names) == name:
            self._cache.delete(self._report_default_key(user, report))
        return self._payload(user, report, names)

    def _set_default_sync(self, user: str, report: str,
                          name: str) -> dict[str, Any]:
        assert self._cache is not None
        names = self._names(user, report)
        if name not in names:
            raise FlatPreferenceError(f"Unknown layout: {name}")
        self._cache.set(self._report_default_key(user, report), name)
        # The default is also the layout currently shown when the user chose it.
        self._cache.set(self._active_key(user, report), name)
        return self._payload(user, report, names)

    def _clear_default_sync(self, user: str, report: str) -> dict[str, Any]:
        assert self._cache is not None
        names = self._names(user, report)
        # Keep the active pointer untouched: the browser is showing that layout
        # while it clears the startup default.
        self._cache.delete(self._report_default_key(user, report))
        return self._payload(user, report, names)

    def _names(self, user: str, report: str) -> list[str]:
        assert self._cache is not None
        names = self._cache.get(self._index_key(user, report))
        if not isinstance(names, list):
            return []
        indexed = [str(name) for name in names if isinstance(name, str)]
        # An evicted or partially removed config must not stay in the picker;
        # drop dangling index entries before the UI sees them.
        alive = [
            name for name in indexed
            if isinstance(
                self._cache.get(self._config_key(user, report, name)), dict)
        ]
        if alive != indexed:
            self._cache.set(self._index_key(user, report), alive)
        return alive

    def _active(self, user: str, report: str,
                names: list[str] | None = None) -> str:
        assert self._cache is not None
        active = self._cache.get(self._active_key(user, report))
        available = self._names(user, report) if names is None else names
        if active == DEFAULT_NAME or active not in available:
            return DEFAULT_NAME
        return str(active)

    def _default_name(self, user: str, report: str,
                      names: list[str] | None = None) -> str | None:
        assert self._cache is not None
        stored = self._cache.get(self._report_default_key(user, report))
        available = self._names(user, report) if names is None else names
        if not isinstance(stored, str) or stored not in available:
            if stored is not None:
                self._cache.delete(self._report_default_key(user, report))
            return None
        return stored

    def _payload(self, user: str, report: str,
                 names: list[str]) -> dict[str, Any]:
        configs: list[dict[str, Any]] = []
        if self._cache is not None:
            for name in names:
                payload = self._cache.get(
                    self._config_key(user, report, name))
                if isinstance(payload, dict):
                    config = dict(payload)
                    config.setdefault("freeze_columns", True)
                    config.setdefault("sorts", [])
                    config.setdefault("column_widths", {})
                    config.setdefault("hidden_columns", [])
                    config.setdefault("search", "")
                    config.setdefault("freeze_count", 2)
                    config.setdefault("panel", False)
                    configs.append(config)
        return {
            "report": report,
            "active": self._active(user, report, names)
            if self._cache is not None else DEFAULT_NAME,
            "default_name": self._default_name(user, report, names)
            if self._cache is not None else None,
            "configs": configs,
            "default": self._default_payload(report),
        }
