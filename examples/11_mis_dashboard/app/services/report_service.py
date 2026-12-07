"""
ReportService — orchestration layer between the API routes and the report
definitions in app.services.reporting.

Responsibilities:
    - resolve report payloads (KPIs + synthetic + analytic + charts)
    - resolve drill-down payloads
    - cache computed payloads in a TTLCache so repeated requests / filter
      changes never recompute aggregations (and never touch Netezza)
    - expose registry metadata and cache status to the routes
"""

from __future__ import annotations

import hashlib
from pathlib import Path
from typing import Any

from cachetools import TTLCache

from app.core.roles import SessionUser
from app.repositories import AsOfMISRepository, ScopedMISRepository
from app.repositories.base import MISRepository
from app.services import hierarchy_drill, product_drill, product_matrix, reporting
from app.services.derived_disk_cache import DerivedDiskCache

# Bump when the derived payload shape changes (for example new column
# descriptions) so an old disk entry is not served indefinitely.
HIERARCHY_CACHE_VERSION = 3
PRODUCT_CACHE_VERSION = 5


def _product_response(payload: dict[str, Any], user: SessionUser | None,
                      level: str) -> dict[str, Any]:
    """Attach the first-load expansion policy after the payload cache.

    Product roots are product groups, so the shared region policy disables
    itself there. Keeping the field on both product contracts means the
    frontend can read ``default_expansion`` without guessing the view.
    """
    response = dict(payload)
    response["default_expansion"] = hierarchy_drill.default_expansion(
        user, level, [])
    return response


class ReportService:
    def __init__(self, repository: MISRepository, ttl: int = 120, maxsize: int = 512,
                 derived_disk_path: str | Path | None = None,
                 derived_disk_size_mb: int = 256,
                 derived_disk_ttl: int | None = None) -> None:
        self._repository = repository
        self._cache: TTLCache[Any, dict[str, Any]] = TTLCache(
            maxsize=maxsize, ttl=ttl
        )
        self._disk = (DerivedDiskCache(derived_disk_path,
                                       size_limit_mb=derived_disk_size_mb,
                                       ttl_seconds=derived_disk_ttl)
                      if derived_disk_path else None)

    # -- report payloads ----------------------------------------------------

    def _repo_for(self, user: SessionUser | None, as_of: str | None = None,
                  attribution: str = "historical") -> MISRepository:
        """Row-level role masking: scoped repository for non-analyst users."""
        repository: MISRepository = self._repository
        if as_of is not None:
            repository = AsOfMISRepository(repository, as_of, attribution)
        if user is None or user.has_full_scope:
            return repository
        return ScopedMISRepository(repository, user)

    def _snapshot_id(self) -> str:
        snapshot = self._repository.snapshot()
        tables = snapshot.get("tables", {})
        loaded = sorted(str(info.get("loaded_at", "")) for info in tables.values())
        # Key computed reports by the version actually in memory. During a
        # failed refresh the control table may already advertise a newer
        # version, but the old complete table set is still what we serve.
        data_version = snapshot.get("refreshed_version") or snapshot.get("dataset_version")
        signature = "|".join([
            str(snapshot.get("dataset_name", "")),
            str(data_version or ""),
            *loaded,
        ])
        return hashlib.sha1(signature.encode(), usedforsecurity=False).hexdigest()[:12]

    def _freshness(self) -> dict[str, Any]:
        snapshot = self._repository.snapshot()
        tables = snapshot.get("tables", {})
        loaded = sorted(str(info.get("loaded_at", "")) for info in tables.values())
        result = {
            "loaded_at": max(loaded, default=None),
            "stale": bool(snapshot.get("stale") or snapshot.get("last_error")),
            "snapshot_id": self._snapshot_id(),
        }
        for key in (
            "dataset_name", "dataset_version", "load_id", "source_watermark",
            "published_at", "refreshed_version", "control_checked_at", "control_check_ok",
            "cache_age_seconds", "unconfirmed_age_seconds",
            "max_unconfirmed_seconds", "last_refresh_at", "last_refresh_reason",
            "control_error", "refresh_error", "persistent_enabled",
            "persistent_snapshot_present", "persistent_snapshot_version",
            "persistent_snapshot_load_id", "persistent_generation_id",
            "persistent_snapshot_at", "persistent_error", "restored_from_disk",
            "lazy_persistent_hits", "lazy_persistent_misses",
        ):
            if key in snapshot:
                result[key] = snapshot[key]
        return result

    async def build(self, report_id: str, from_: str | None, to: str | None,
                    dim: str | None,
                    user: SessionUser | None = None,
                    as_of: str | None = None,
                    attribution: str = "historical") -> dict[str, Any]:
        if attribution not in ("historical", "current"):
            raise ValueError("attribution must be 'historical' or 'current'")
        audit: dict[str, Any] | None = None
        if as_of is not None:
            acols, arows = await self._repository.get_table("MIS_AUDIT_SNAPSHOT_LOAD")
            audit = next((dict(zip(acols, row)) for row in arows
                          if str(row[acols.index("snapshot_date")])[:10] == as_of), None)
            if audit is None:
                raise ValueError(f"Snapshot {as_of} is unavailable")
            if (audit["status"] != "PASS"
                    or str(audit["source_max_date"])[:10] != as_of):
                raise ValueError(f"Snapshot {as_of} failed the reporting quality gate")
            # The trend may start earlier, but it may never claim to extend
            # beyond the data cut-off represented by the snapshot.
            to = min(to or as_of[:7], as_of[:7])
            if from_ is not None and from_ > to:
                from_ = to
        scope = user.code if user and not user.has_full_scope else "full"
        key = ("report", self._snapshot_id(), scope, report_id, from_, to, dim,
               as_of, attribution)
        cached = self._cache.get(key)
        if cached is not None:
            return cached
        payload = await reporting.build(report_id, self._repo_for(user, as_of, attribution),
                                        from_, to, dim)
        payload["freshness"] = self._freshness()
        if as_of is not None and audit is not None:
            data_through = str(audit["source_max_date"])[:10]
            payload["reporting_context"] = {
                "as_of": as_of, "data_through": data_through,
                "load_id": audit["load_id"], "loaded_at": audit["loaded_at"],
                "attribution": attribution,
                "complete": audit["status"] == "PASS" and data_through == as_of,
            }
        self._cache[key] = payload
        return payload

    async def drill(self, report_id: str, target: str, key: str,
                    from_: str | None, to: str | None,
                    user: SessionUser | None = None,
                    as_of: str | None = None,
                    attribution: str = "historical") -> dict[str, Any]:
        if attribution not in ("historical", "current"):
            raise ValueError("attribution must be 'historical' or 'current'")
        audit: dict[str, Any] | None = None
        if as_of is not None:
            acols, arows = await self._repository.get_table("MIS_AUDIT_SNAPSHOT_LOAD")
            audit = next((dict(zip(acols, row)) for row in arows
                          if str(row[acols.index("snapshot_date")])[:10] == as_of), None)
            if (audit is None or audit["status"] != "PASS"
                    or str(audit["source_max_date"])[:10] != as_of):
                raise ValueError(f"Snapshot {as_of} is unavailable or failed its quality gate")
            to = min(to or as_of[:7], as_of[:7])
            if from_ is not None and from_ > to:
                from_ = to
        scope = user.code if user and not user.has_full_scope else "full"
        cache_key = ("drill", self._snapshot_id(), scope, report_id, target, key, from_, to,
                     as_of, attribution)
        cached = self._cache.get(cache_key)
        if cached is not None:
            return cached
        payload = await reporting.drill(report_id, self._repo_for(user, as_of, attribution),
                                        from_, to, target, key)
        if as_of is not None and audit is not None:
            data_through = str(audit["source_max_date"])[:10]
            payload["reporting_context"] = {
                "as_of": as_of, "data_through": data_through,
                "load_id": audit["load_id"], "loaded_at": audit["loaded_at"],
                "attribution": attribution,
                "complete": audit["status"] == "PASS" and data_through == as_of,
            }
        self._cache[cache_key] = payload
        return payload

    async def hierarchy_level(self, level: str, parent: str | None,
                              from_: str | None, to: str | None,
                              user: SessionUser | None = None,
                              as_of: str | None = None,
                              attribution: str = "historical") -> dict[str, Any]:
        """One level of the Region → branch → advisor drill tree.

        Unlike a full report, this returns only the requested level, so the UI
        can expand a single node without transferring the whole hierarchy.
        Scope, cache keys and freshness follow the same rules as report builds.
        """
        payload = await self._hierarchy_level_payload(
            level, parent, from_, to, user, as_of, attribution)
        # Presentation policy is intentionally added after the payload cache:
        # the aggregation payload is data, while the default expansion is a
        # per-user UI preference. It can change without invalidating the data.
        response = dict(payload)
        response["default_expansion"] = hierarchy_drill.default_expansion(
            user, level, response.get("rows", []))
        return response

    async def _hierarchy_level_payload(self, level: str, parent: str | None,
                                       from_: str | None, to: str | None,
                                       user: SessionUser | None,
                                       as_of: str | None,
                                       attribution: str) -> dict[str, Any]:
        if attribution not in ("historical", "current"):
            raise ValueError("attribution must be 'historical' or 'current'")
        audit: dict[str, Any] | None = None
        if as_of is not None:
            acols, arows = await self._repository.get_table("MIS_AUDIT_SNAPSHOT_LOAD")
            audit = next((dict(zip(acols, row)) for row in arows
                          if str(row[acols.index("snapshot_date")])[:10] == as_of), None)
            if audit is None:
                raise ValueError(f"Snapshot {as_of} is unavailable")
            if (audit["status"] != "PASS"
                    or str(audit["source_max_date"])[:10] != as_of):
                raise ValueError(f"Snapshot {as_of} failed the reporting quality gate")
            to = min(to or as_of[:7], as_of[:7])
            if from_ is not None and from_ > to:
                from_ = to

        if from_ is None or to is None:
            months = await reporting.available_months(self._repository)
            if not months:
                raise reporting.DataNotReady("MIS_FACT_SALES is empty — run: python seed.py")
            from_ = from_ or months[0]
            to = to or months[-1]
        if from_ > to:
            from_, to = to, from_

        scope = user.code if user and not user.has_full_scope else "full"
        snapshot_id = self._snapshot_id()
        key = ("hierarchy", HIERARCHY_CACHE_VERSION, snapshot_id, scope, level,
               parent or "", from_, to, as_of, attribution)
        cached = self._cache.get(key)
        if cached is not None:
            return cached
        disk_key = DerivedDiskCache.key(*key)
        if self._disk is not None:
            persisted = await self._disk.get(disk_key)
            if persisted is not None:
                self._cache[key] = persisted
                return persisted
        payload = await hierarchy_drill.build_level(
            self._repo_for(user, as_of, attribution), level, parent, from_, to)
        payload["freshness"] = self._freshness()
        if as_of is not None and audit is not None:
            data_through = str(audit["source_max_date"])[:10]
            payload["reporting_context"] = {
                "as_of": as_of, "data_through": data_through,
                "load_id": audit["load_id"], "loaded_at": audit["loaded_at"],
                "attribution": attribution,
                "complete": audit["status"] == "PASS" and data_through == as_of,
            }
        self._cache[key] = payload
        if self._disk is not None:
            await self._disk.set(disk_key, payload)
        return payload

    async def hierarchy_export(self, from_: str | None, to: str | None,
                               user: SessionUser | None = None,
                               as_of: str | None = None,
                               attribution: str = "historical") -> dict[str, Any]:
        """Full authorized hierarchy table used by the XLSX/XLSB export."""
        if attribution not in ("historical", "current"):
            raise ValueError("attribution must be 'historical' or 'current'")
        audit: dict[str, Any] | None = None
        if as_of is not None:
            acols, arows = await self._repository.get_table("MIS_AUDIT_SNAPSHOT_LOAD")
            audit = next((dict(zip(acols, row)) for row in arows
                          if str(row[acols.index("snapshot_date")])[:10] == as_of), None)
            if audit is None:
                raise ValueError(f"Snapshot {as_of} is unavailable")
            if (audit["status"] != "PASS"
                    or str(audit["source_max_date"])[:10] != as_of):
                raise ValueError(f"Snapshot {as_of} failed the reporting quality gate")
            to = min(to or as_of[:7], as_of[:7])
            if from_ is not None and from_ > to:
                from_ = to

        if from_ is None or to is None:
            months = await reporting.available_months(self._repository)
            if not months:
                raise reporting.DataNotReady("MIS_FACT_SALES is empty — run: python seed.py")
            from_ = from_ or months[0]
            to = to or months[-1]
        if from_ > to:
            from_, to = to, from_

        scope = user.code if user and not user.has_full_scope else "full"
        key = ("hierarchy-export", HIERARCHY_CACHE_VERSION,
               self._snapshot_id(), scope, from_, to, as_of, attribution)
        cached = self._cache.get(key)
        if cached is not None:
            return cached
        payload = await hierarchy_drill.build_export(
            self._repo_for(user, as_of, attribution), from_, to)
        payload["freshness"] = self._freshness()
        if as_of is not None and audit is not None:
            data_through = str(audit["source_max_date"])[:10]
            payload["reporting_context"] = {
                "as_of": as_of, "data_through": data_through,
                "load_id": audit["load_id"], "loaded_at": audit["loaded_at"],
                "attribution": attribution,
                "complete": audit["status"] == "PASS" and data_through == as_of,
            }
        self._cache[key] = payload
        return payload

    async def hierarchy_flat(self, from_: str | None, to: str | None,
                             user: SessionUser | None = None,
                             as_of: str | None = None,
                             attribution: str = "historical") -> dict[str, Any]:
        """All leaf rows for the Excel-style Flat density.

        Flat ignores the region/branch group rows, so it returns only nodes
        without children (advisors in the demo). It reuses the cached full
        export payload rather than making the browser fetch every level.
        """
        export = await self.hierarchy_export(
            from_, to, user, as_of, attribution)
        keys = [column["key"] for column in export["columns"]]
        identity = {"level", "code", "name", "detail"}
        measure_keys = [key for key in keys if key not in identity]
        status_keys = {label: key for key, label
                       in hierarchy_drill.STATUS_LABELS.items()}

        def cells_from(values: list[Any]) -> dict[str, Any]:
            raw = dict(zip(keys, values))
            cells = {key: raw.get(key) for key in measure_keys}
            cells["status"] = status_keys.get(
                str(cells.get("status")), "neutral")
            cells["code"] = raw.get("code")
            cells["name"] = raw.get("name")
            return cells

        export_rows = export.get("rows", [])
        total_cells = cells_from(export_rows[0]) if export_rows else {}
        rows: list[dict[str, Any]] = []
        region_name = ""
        branch_name = ""
        for values in export_rows[1:]:
            raw = dict(zip(keys, values))
            level = raw.get("level")
            if level == "Region":
                region_name = str(raw.get("name") or "")
                branch_name = ""
                continue
            if level == "Branch":
                branch_name = str(raw.get("name") or "")
                continue
            if level != "Advisor":
                continue
            cells = cells_from(values)
            rows.append({
                "level": "advisor",
                "code": raw.get("code"),
                "name": raw.get("name") or "",
                "subtitle": raw.get("detail") or "",
                "has_children": False,
                "child_count": 0,
                "status": cells.get("status", "neutral"),
                "path": f"{region_name} {branch_name}".strip(),
                "cells": cells,
            })
        return {
            "level": "flat",
            "parent": None,
            "columns": [dict(column) for column in hierarchy_drill.COLUMNS],
            "groups": [dict(group) for group in hierarchy_drill.GROUPS],
            "rows": rows,
            "total": {"cells": total_cells},
            "period": export.get("period"),
            "comparison": export.get("comparison"),
            "freshness": export.get("freshness", {}),
            "reporting_context": export.get("reporting_context", {}),
        }

    async def hierarchy_tree(self, from_: str | None, to: str | None,
                             user: SessionUser | None = None,
                             as_of: str | None = None,
                             attribution: str = "historical") -> dict[str, Any]:
        """All hierarchy levels in one payload for the browser's Expand all.

        Expanding the tree level by level used to issue one request per region
        and branch (48 on the demo data), and every request rebuilt the full
        190k-row aggregation. The cached full export already contains every
        authorized member, so derive the level payloads from its rows and send
        them in a single response.
        """
        export = await self.hierarchy_export(
            from_, to, user, as_of, attribution)
        keys = [column["key"] for column in export["columns"]]
        identity = {"level", "code", "name", "detail"}
        measure_keys = [key for key in keys if key not in identity]
        status_keys = {label: key for key, label
                       in hierarchy_drill.STATUS_LABELS.items()}

        def cells_from(values: list[Any], code: Any, name: str) -> dict[str, Any]:
            raw = dict(zip(keys, values))
            cells = {key: raw.get(key) for key in measure_keys}
            cells["status"] = status_keys.get(
                str(cells.get("status")), "neutral")
            cells["code"] = code
            cells["name"] = name
            return cells

        def node_from(raw: dict[str, Any], values: list[Any], level: str,
                      has_children: bool) -> dict[str, Any]:
            code = raw.get("code")
            name = raw.get("name") or ""
            cells = cells_from(values, code, name)
            return {
                "id": None,
                "code": code,
                "name": name,
                "subtitle": raw.get("detail") or "",
                "level": level,
                "has_children": has_children,
                "child_count": 0,
                "status": cells["status"],
                "cells": cells,
            }

        export_rows = export.get("rows", [])
        total_cells = cells_from(export_rows[0], "", "Total in scope") \
            if export_rows else {}
        period = export.get("period") or {}
        prev_from, prev_to = reporting.comparable_period(
            period["from"], period["to"])
        base: dict[str, Any] = {
            "columns": [dict(column) for column in hierarchy_drill.COLUMNS],
            "groups": [dict(group) for group in hierarchy_drill.GROUPS],
            "total": {"cells": total_cells},
            "period": period,
            "comparison": {"from": prev_from, "to": prev_to},
            "freshness": export.get("freshness", {}),
            "reporting_context": export.get("reporting_context", {}),
        }

        levels: dict[str, dict[str, Any]] = {}
        region_payload: dict[str, Any] | None = None
        branch_payload: dict[str, Any] | None = None
        for values in export_rows[1:]:
            raw = dict(zip(keys, values))
            level = raw.get("level")
            code = str(raw.get("code") or "")
            name = raw.get("name") or ""
            detail = raw.get("detail") or ""
            if level == "Region":
                region_payload = dict(base)
                region_payload.update(level="branch", parent={
                    "code": code, "name": name, "subtitle": detail}, rows=[])
                levels[f"region:{code}"] = region_payload
                branch_payload = None
            elif level == "Branch":
                if region_payload is not None:
                    region_payload["rows"].append(
                        node_from(raw, values, "branch", True))
                branch_payload = dict(base)
                branch_payload.update(level="advisor", parent={
                    "code": code, "name": name, "subtitle": detail}, rows=[])
                levels[f"branch:{code}"] = branch_payload
            elif level == "Advisor" and branch_payload is not None:
                branch_payload["rows"].append(
                    node_from(raw, values, "advisor", False))

        for payload in levels.values():
            for node in payload["rows"]:
                child = levels.get(f"{node['level']}:{node.get('code')}")
                node["child_count"] = len(child["rows"]) if child else 0

        return {
            "level": "tree",
            "levels": levels,
            "period": period,
            "freshness": export.get("freshness", {}),
            "reporting_context": export.get("reporting_context", {}),
        }

    async def product_level(self, level: str, parent: str | None,
                            from_: str | None, to: str | None,
                            user: SessionUser | None = None,
                            as_of: str | None = None,
                            attribution: str = "historical") -> dict[str, Any]:
        """One level of the product group -> subgroup -> product tree."""
        if attribution not in ("historical", "current"):
            raise ValueError("attribution must be 'historical' or 'current'")
        audit: dict[str, Any] | None = None
        if as_of is not None:
            acols, arows = await self._repository.get_table("MIS_AUDIT_SNAPSHOT_LOAD")
            audit = next((dict(zip(acols, row)) for row in arows
                          if str(row[acols.index("snapshot_date")])[:10] == as_of), None)
            if audit is None:
                raise ValueError(f"Snapshot {as_of} is unavailable")
            if (audit["status"] != "PASS"
                    or str(audit["source_max_date"])[:10] != as_of):
                raise ValueError(f"Snapshot {as_of} failed the reporting quality gate")
            to = min(to or as_of[:7], as_of[:7])
            if from_ is not None and from_ > to:
                from_ = to

        if from_ is None or to is None:
            months = await reporting.available_months(self._repository)
            if not months:
                raise reporting.DataNotReady("MIS_FACT_SALES is empty — run: python seed.py")
            from_ = from_ or months[0]
            to = to or months[-1]
        if from_ > to:
            from_, to = to, from_

        scope = user.code if user and not user.has_full_scope else "full"
        snapshot_id = self._snapshot_id()
        key = ("product", PRODUCT_CACHE_VERSION, snapshot_id, scope, level,
               parent or "", from_, to, as_of, attribution)
        cached = self._cache.get(key)
        if cached is not None:
            return _product_response(cached, user, level)
        disk_key = DerivedDiskCache.key(*key)
        if self._disk is not None:
            persisted = await self._disk.get(disk_key)
            if persisted is not None:
                self._cache[key] = persisted
                return _product_response(persisted, user, level)
        payload = await product_drill.build_level(
            self._repo_for(user, as_of, attribution), level, parent, from_, to)
        payload["freshness"] = self._freshness()
        if as_of is not None and audit is not None:
            data_through = str(audit["source_max_date"])[:10]
            payload["reporting_context"] = {
                "as_of": as_of, "data_through": data_through,
                "load_id": audit["load_id"], "loaded_at": audit["loaded_at"],
                "attribution": attribution,
                "complete": audit["status"] == "PASS" and data_through == as_of,
            }
        self._cache[key] = payload
        if self._disk is not None:
            await self._disk.set(disk_key, payload)
        return _product_response(payload, user, level)

    async def product_tree(self, from_: str | None, to: str | None,
                           user: SessionUser | None = None,
                           as_of: str | None = None,
                           attribution: str = "historical") -> dict[str, Any]:
        """Every product level in one payload for Flat and Expand all.

        The level endpoint is intentionally lazy; a 10k-product catalogue
        would otherwise need one request per subgroup just to fill the Flat
        sheet. The bulk tree reads the product dimension and booked sales once
        and is cached exactly like a level payload.
        """
        if attribution not in ("historical", "current"):
            raise ValueError("attribution must be 'historical' or 'current'")
        audit: dict[str, Any] | None = None
        if as_of is not None:
            acols, arows = await self._repository.get_table("MIS_AUDIT_SNAPSHOT_LOAD")
            audit = next((dict(zip(acols, row)) for row in arows
                          if str(row[acols.index("snapshot_date")])[:10] == as_of), None)
            if audit is None:
                raise ValueError(f"Snapshot {as_of} is unavailable")
            if (audit["status"] != "PASS"
                    or str(audit["source_max_date"])[:10] != as_of):
                raise ValueError(f"Snapshot {as_of} failed the reporting quality gate")
            to = min(to or as_of[:7], as_of[:7])
            if from_ is not None and from_ > to:
                from_ = to

        if from_ is None or to is None:
            months = await reporting.available_months(self._repository)
            if not months:
                raise reporting.DataNotReady("MIS_FACT_SALES is empty — run: python seed.py")
            from_ = from_ or months[0]
            to = to or months[-1]
        if from_ > to:
            from_, to = to, from_

        scope = user.code if user and not user.has_full_scope else "full"
        snapshot_id = self._snapshot_id()
        key = ("product-tree", PRODUCT_CACHE_VERSION, snapshot_id, scope,
               from_, to, as_of, attribution)
        cached = self._cache.get(key)
        if cached is not None:
            return cached
        disk_key = DerivedDiskCache.key(*key)
        if self._disk is not None:
            persisted = await self._disk.get(disk_key)
            if persisted is not None:
                self._cache[key] = persisted
                return persisted
        payload = await product_drill.build_tree(
            self._repo_for(user, as_of, attribution), from_, to)
        payload["freshness"] = self._freshness()
        if as_of is not None and audit is not None:
            data_through = str(audit["source_max_date"])[:10]
            payload["reporting_context"] = {
                "as_of": as_of, "data_through": data_through,
                "load_id": audit["load_id"], "loaded_at": audit["loaded_at"],
                "attribution": attribution,
                "complete": audit["status"] == "PASS" and data_through == as_of,
            }
        self._cache[key] = payload
        if self._disk is not None:
            await self._disk.set(disk_key, payload)
        return payload

    async def product_matrix_level(self, level: str, parent: str | None,
                                   from_: str | None, to: str | None,
                                   user: SessionUser | None = None,
                                   as_of: str | None = None,
                                   attribution: str = "historical",
                                   detail: str = "group") -> dict[str, Any]:
        """Organization level with booked values by product group or subgroup."""
        if attribution not in ("historical", "current"):
            raise ValueError("attribution must be 'historical' or 'current'")
        if detail not in ("group", "subgroup"):
            raise ValueError("detail must be 'group' or 'subgroup'")
        audit: dict[str, Any] | None = None
        if as_of is not None:
            acols, arows = await self._repository.get_table("MIS_AUDIT_SNAPSHOT_LOAD")
            audit = next((dict(zip(acols, row)) for row in arows
                          if str(row[acols.index("snapshot_date")])[:10] == as_of), None)
            if audit is None:
                raise ValueError(f"Snapshot {as_of} is unavailable")
            if (audit["status"] != "PASS"
                    or str(audit["source_max_date"])[:10] != as_of):
                raise ValueError(f"Snapshot {as_of} failed the reporting quality gate")
            to = min(to or as_of[:7], as_of[:7])
            if from_ is not None and from_ > to:
                from_ = to

        if from_ is None or to is None:
            months = await reporting.available_months(self._repository)
            if not months:
                raise reporting.DataNotReady("MIS_FACT_SALES is empty — run: python seed.py")
            from_ = from_ or months[0]
            to = to or months[-1]
        if from_ > to:
            from_, to = to, from_

        scope = user.code if user and not user.has_full_scope else "full"
        snapshot_id = self._snapshot_id()
        # The matrix payload embeds a per-user expansion policy, so a shared
        # full-scope cache entry must still be keyed by role and region.
        expansion_scope = (user.role, user.region_id) if user else None
        key = ("product-matrix", PRODUCT_CACHE_VERSION, snapshot_id, scope,
               level, parent or "", detail, from_, to, as_of, attribution,
               expansion_scope)
        cached = self._cache.get(key)
        if cached is not None:
            return cached
        disk_key = DerivedDiskCache.key(*key)
        if self._disk is not None:
            persisted = await self._disk.get(disk_key)
            if persisted is not None:
                self._cache[key] = persisted
                return persisted
        payload = await product_matrix.build_level(
            self._repo_for(user, as_of, attribution), level, parent, from_, to,
            detail=detail, user=user)
        payload["freshness"] = self._freshness()
        if as_of is not None and audit is not None:
            data_through = str(audit["source_max_date"])[:10]
            payload["reporting_context"] = {
                "as_of": as_of, "data_through": data_through,
                "load_id": audit["load_id"], "loaded_at": audit["loaded_at"],
                "attribution": attribution,
                "complete": audit["status"] == "PASS" and data_through == as_of,
            }
        self._cache[key] = payload
        if self._disk is not None:
            await self._disk.set(disk_key, payload)
        return payload

    async def product_matrix_tree(self, from_: str | None, to: str | None,
                                  user: SessionUser | None = None,
                                  as_of: str | None = None,
                                  attribution: str = "historical",
                                  detail: str = "group") -> dict[str, Any]:
        """Every matrix level in one payload for the browser's Expand all.

        The level-by-level path issued one aggregation request per region and
        branch. One cached tree response replaces all of them, just as the
        organization drill's bulk endpoint does.
        """
        if attribution not in ("historical", "current"):
            raise ValueError("attribution must be 'historical' or 'current'")
        if detail not in ("group", "subgroup"):
            raise ValueError("detail must be 'group' or 'subgroup'")
        audit: dict[str, Any] | None = None
        if as_of is not None:
            acols, arows = await self._repository.get_table(
                "MIS_AUDIT_SNAPSHOT_LOAD")
            audit = next((dict(zip(acols, row)) for row in arows
                          if str(row[acols.index("snapshot_date")])[:10] == as_of), None)
            if audit is None:
                raise ValueError(f"Snapshot {as_of} is unavailable")
            if (audit["status"] != "PASS"
                    or str(audit["source_max_date"])[:10] != as_of):
                raise ValueError(f"Snapshot {as_of} failed the reporting quality gate")
            to = min(to or as_of[:7], as_of[:7])
            if from_ is not None and from_ > to:
                from_ = to

        if from_ is None or to is None:
            months = await reporting.available_months(self._repository)
            if not months:
                raise reporting.DataNotReady(
                    "MIS_FACT_SALES is empty — run: python seed.py")
            from_ = from_ or months[0]
            to = to or months[-1]
        if from_ > to:
            from_, to = to, from_

        scope = user.code if user and not user.has_full_scope else "full"
        snapshot_id = self._snapshot_id()
        key = ("product-matrix-tree", PRODUCT_CACHE_VERSION, snapshot_id,
               scope, detail, from_, to, as_of, attribution)
        cached = self._cache.get(key)
        if cached is not None:
            return cached
        disk_key = DerivedDiskCache.key(*key)
        if self._disk is not None:
            persisted = await self._disk.get(disk_key)
            if persisted is not None:
                self._cache[key] = persisted
                return persisted
        payload = await product_matrix.build_tree(
            self._repo_for(user, as_of, attribution), from_, to, detail=detail)
        payload["freshness"] = self._freshness()
        if as_of is not None and audit is not None:
            data_through = str(audit["source_max_date"])[:10]
            payload["reporting_context"] = {
                "as_of": as_of, "data_through": data_through,
                "load_id": audit["load_id"], "loaded_at": audit["loaded_at"],
                "attribution": attribution,
                "complete": audit["status"] == "PASS" and data_through == as_of,
            }
        self._cache[key] = payload
        if self._disk is not None:
            await self._disk.set(disk_key, payload)
        return payload

    # -- metadata -----------------------------------------------------------

    async def available_months(self) -> list[str]:
        return await reporting.available_months(self._repository)

    def report_list(self) -> list[dict[str, str]]:
        return [{"id": rid, "title": spec["title"]} for rid, spec in reporting.REGISTRY.items()]

    def cache_info(self) -> dict[str, Any]:
        info: dict[str, Any] = {
            "report_cache_size": len(self._cache),
            "report_cache_ttl": self._cache.ttl,
            "derived_disk_enabled": False,
        }
        if self._disk is not None:
            info.update(self._disk.info())
        return info

    async def clear_cache(self) -> None:
        self._cache.clear()
        if self._disk is not None:
            await self._disk.clear()

    def close(self) -> None:
        if self._disk is not None:
            self._disk.close()
