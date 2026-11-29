"""One-level-at-a-time hierarchy drill report.

The classic BI drill layout (a permanently visible hierarchy on the left and a
measure grid on the right) needs a different API shape from the monthly report
payload: the client asks for *one level below a parent*, so a click only ever
transfers a small slice of data.  All aggregation stays in pure Python over the
already cached tables — Netezza is never queried per click.

Row-level authorization is inherited from the repository handed to this module.
The caller passes a ScopedMISRepository (through ReportService._repo_for), which
masks both MIS_FACT_SALES and MIS_FACT_ADVISOR_PERF; the eligible member set is
derived from those masked rows, so a scoped user never sees a foreign branch in
the tree, not even as an empty node.
"""

from __future__ import annotations

from typing import Any

from app.core.roles import SessionUser
from app.services import reporting

LEVELS = ("region", "branch", "advisor")
CHILD_LEVEL = {"region": "branch", "branch": "advisor", "advisor": None}
LEVEL_LABEL = {"region": "Region", "branch": "Branch", "advisor": "Advisor"}
# Optional first-load behaviour. A deployment can trim this set to nobody,
# keep only regional directors, or replace it with a per-user policy. The
# response always states whether expansion is enabled; the browser never
# guesses it from the role.
DEFAULT_EXPANSION_ROLES = frozenset({"REGIONAL_DIRECTOR", "AREA_MANAGER"})

# The two-row header of the grid is driven by these definitions.  Keeping them
# on the server means the frontend never has to guess formats or column order.
COLUMNS: tuple[dict[str, str], ...] = (
    {"key": "code", "label": "Code", "fmt": "str",
     "description": "Stable business key of the region, branch or advisor; "
                    "use it to join this grid to other exports."},
    {"key": "name", "label": "Name", "fmt": "str",
     "description": "Entity name. The grey suffix is the parent area for a "
                    "region, the city for a branch, or the role for an advisor."},
    {"key": "amount", "label": "Booked", "fmt": "eur",
     "description": "Booked sales value for the selected months, after "
                    "cancellations, in EUR."},
    {"key": "plan", "label": "Plan", "fmt": "eur",
     "description": "Sales target for the same months, rolled up from advisor "
                    "plans to this level."},
    {"key": "attainment", "label": "Attainment", "fmt": "pct",
     "description": "Booked ÷ Plan × 100. Exactly 100% is on plan; above "
                    "100% is ahead of plan."},
    {"key": "mom", "label": "MoM", "fmt": "pct",
     "description": "Change against the immediately preceding period of the "
                    "same length, not the previous calendar month."},
    {"key": "deals", "label": "Deals", "fmt": "int",
     "description": "Number of booked sales transactions in the period."},
    {"key": "avg_ticket", "label": "Avg ticket", "fmt": "eur",
     "description": "Booked value divided by deals — the average value of one "
                    "transaction."},
    {"key": "share", "label": "Share", "fmt": "pct",
     "description": "Share of the total booked value in the current scope; "
                    "the total row is always 100%."},
    {"key": "commission", "label": "Commission", "fmt": "eur",
     "description": "Commission accrued on the booked sales in the period, in EUR."},
    {"key": "quality", "label": "Quality", "fmt": "dec",
     "description": "Plan-weighted average quality score from the advisor "
                    "performance table."},
    {"key": "rating", "label": "Rating", "fmt": "dec",
     "description": "Plan-weighted average advisor rating from the performance "
                    "table."},
    {"key": "status", "label": "Status", "fmt": "status",
     "description": "Traffic-light assessment: On plan ≥100%, Watch 95–99.9%, "
                    "Below plan <95%."},
)

GROUPS: tuple[dict[str, Any], ...] = (
    {"label": "Entity", "start": 0, "span": 2,
     "description": "The hierarchy grain and its business keys and names."},
    {"label": "Sales", "start": 2, "span": 4,
     "description": "Booked value, plan, attainment and momentum."},
    {"label": "Activity", "start": 6, "span": 4,
     "description": "Deal volume, average ticket, share and commission."},
    {"label": "Assessment", "start": 10, "span": 3,
     "description": "Quality, rating and the target-completion signal. The "
                    "Progress gauge in the UI is an alternative to the status colour."},
)

STATUS_LABELS = {
    "good": "On plan",
    "warning": "Watch",
    "critical": "Below plan",
    "neutral": "—",
}

_EXPORT_MEASURES = tuple(column for column in COLUMNS
                         if column["key"] not in ("code", "name"))
EXPORT_COLUMNS: tuple[dict[str, str], ...] = (
    {"key": "level", "label": "Level", "fmt": "str"},
    {"key": "code", "label": "Code", "fmt": "str"},
    {"key": "name", "label": "Name", "fmt": "str"},
    {"key": "detail", "label": "Detail", "fmt": "str"},
    *_EXPORT_MEASURES,
)

# Same bands as the screen, shifted by the two identity columns this flat
# export adds (Level and Detail).
EXPORT_GROUPS: tuple[dict[str, Any], ...] = (
    {"label": "Entity", "start": 0, "span": 4},
    {"label": "Sales", "start": 4, "span": 4},
    {"label": "Activity", "start": 8, "span": 4},
    {"label": "Assessment", "start": 12, "span": 3},
)


class HierarchyKeyNotFound(LookupError):
    pass


async def _table(cache: Any, name: str) -> tuple[list[str], list[list[Any]]]:
    """Optional-table access; a minimal fixture may not define every MIS_* table.

    The cached rows are read-only for every caller in this module (and in
    ``product_matrix``), so they are returned without a defensive deep copy.
    Copying a 190k-row fact table once per level was a major part of the old
    Flat/export latency.
    """
    try:
        cols, rows = await cache.get_table(name)
        return list(cols), rows
    except KeyError:
        return [], []


def _as_map(cols: list[str], rows: list[list[Any]], key: str) -> dict[int, dict[str, Any]]:
    if key not in cols:
        return {}
    idx = cols.index(key)
    return {int(row[idx]): dict(zip(cols, row)) for row in rows}


async def _sale_rows(cache: Any, from_ym: str,
                     to_ym: str) -> tuple[list[str], list[list[Any]]]:
    cols, rows = await _table(cache, "MIS_FACT_SALES")
    if not cols:
        return [], []
    di, si = cols.index("sale_date"), cols.index("sale_status")
    selected = [r for r in rows
                if r[si] == "BOOKED" and from_ym <= str(r[di])[:7] <= to_ym]
    return cols, selected


def _entity_key(level: str, row: list[Any], cols: list[str],
                branches: dict[int, dict[str, Any]]) -> int | None:
    """Map a sale to the reporting entity id for the requested level."""
    if level == "advisor":
        return int(row[cols.index("advisor_id")])
    branch_id = int(row[cols.index("branch_id")])
    if level == "branch":
        return branch_id
    branch = branches.get(branch_id)
    return int(branch["region_id"]) if branch and branch.get("region_id") is not None else None


def _identity(level: str, entity_id: int,
              maps: dict[str, dict[int, dict[str, Any]]]) -> dict[str, Any] | None:
    if level == "region":
        entity = maps["regions"].get(entity_id)
        if entity is None:
            return None
        return {"code": entity.get("region_code"), "name": entity.get("region_name"),
                "subtitle": entity.get("area_name") or "", "parent": None}
    if level == "branch":
        entity = maps["branches"].get(entity_id)
        if entity is None:
            return None
        return {"code": entity.get("branch_code"), "name": entity.get("branch_name"),
                "subtitle": entity.get("city") or "", "parent": entity.get("region_id")}
    entity = maps["advisors"].get(entity_id)
    if entity is None:
        return None
    return {"code": entity.get("advisor_code"),
            "name": f"{entity.get('first_name', '')} {entity.get('last_name', '')}".strip(),
            "subtitle": entity.get("role") or "",
            "parent": entity.get("branch_id")}


def _branch_of(advisor_id: int,
               maps: dict[str, dict[int, dict[str, Any]]]) -> dict[str, Any]:
    branch_id = maps["advisors"].get(advisor_id, {}).get("branch_id")
    return maps["branches"].get(int(branch_id), {}) if branch_id is not None else {}


def _belongs(advisor_id: int, entity_id: int, level: str,
             maps: dict[str, dict[int, dict[str, Any]]]) -> bool:
    branch = _branch_of(advisor_id, maps)
    if level == "advisor":
        return advisor_id == entity_id
    if level == "branch":
        return branch.get("branch_id") == entity_id
    return branch.get("region_id") == entity_id


async def _eligible_advisors(cache: Any, maps: dict[str, dict[int, dict[str, Any]]],
                             from_ym: str, to_ym: str) -> set[int]:
    """Members the signed-in user may see, including zero-activity ones."""
    pcols, prows = await _table(cache, "MIS_FACT_ADVISOR_PERF")
    if pcols and "advisor_id" in pcols:
        idx = pcols.index("advisor_id")
        return {int(r[idx]) for r in prows} & set(maps["advisors"])
    # A reduced fixture may omit the performance table: fall back to the
    # booked-sales population so the drill still has a meaningful tree.
    scols, srows = await _sale_rows(cache, from_ym, to_ym)
    if not scols:
        return set()
    ai = scols.index("advisor_id")
    return {int(r[ai]) for r in srows} & set(maps["advisors"])


def _resolve_parent(level: str, parent: str | None,
                    maps: dict[str, dict[int, dict[str, Any]]],
                    eligible: set[int]) -> tuple[int | None, dict[str, Any] | None]:
    if level == "region":
        return None, None
    wanted = (parent or "").strip().upper()
    if level == "branch":
        matches = [rid for rid, row in maps["regions"].items()
                   if str(row.get("region_code", "")).upper() == wanted]
        if not matches:
            raise HierarchyKeyNotFound(f"Unknown region: {parent}")
        region_id = matches[0]
        visible = any(_branch_of(aid, maps).get("region_id") == region_id
                      for aid in eligible)
        if not visible:
            raise HierarchyKeyNotFound(f"Region is outside your scope: {parent}")
        return region_id, _identity("region", region_id, maps)
    matches = [bid for bid, row in maps["branches"].items()
               if str(row.get("branch_code", "")).upper() == wanted]
    if not matches:
        raise HierarchyKeyNotFound(f"Unknown branch: {parent}")
    branch_id = matches[0]
    if not any(maps["advisors"].get(aid, {}).get("branch_id") == branch_id
               for aid in eligible):
        raise HierarchyKeyNotFound(f"Branch is outside your scope: {parent}")
    return branch_id, _identity("branch", branch_id, maps)


def _members(level: str, parent_id: int | None,
             maps: dict[str, dict[int, dict[str, Any]]],
             eligible: set[int]) -> list[int]:
    if level == "region":
        region_ids = set()
        for advisor_id in eligible:
            branch = _branch_of(advisor_id, maps)
            if branch.get("region_id") is not None:
                region_ids.add(int(branch["region_id"]))
        return sorted(region_ids)
    if level == "branch":
        branch_ids = set()
        for advisor_id in eligible:
            branch_id = maps["advisors"][advisor_id].get("branch_id")
            if branch_id is None:
                continue
            if maps["branches"].get(int(branch_id), {}).get("region_id") == parent_id:
                branch_ids.add(int(branch_id))
        return sorted(branch_ids)
    return sorted(aid for aid in eligible
                  if maps["advisors"][aid].get("branch_id") == parent_id)


def _status(attainment: float | None) -> str:
    if attainment is None:
        return "neutral"
    if attainment >= 100:
        return "good"
    if attainment >= 95:
        return "warning"
    return "critical"


def _filter_sales(rows: list[list[Any]], cols: list[str],
                  from_ym: str, to_ym: str) -> list[list[Any]]:
    """Return booked sale rows in the inclusive month range."""
    if not cols:
        return []
    di, si = cols.index("sale_date"), cols.index("sale_status")
    return [row for row in rows
            if row[si] == "BOOKED" and from_ym <= str(row[di])[:7] <= to_ym]


def _add_measure(store: dict[int, dict[str, Any]], key: int,
                 amount: Any, commission: Any) -> None:
    bucket = store.get(key)
    if bucket is None:
        bucket = store[key] = {"cnt": 0, "amount": 0.0, "commission": 0.0}
    bucket["cnt"] += 1
    if amount is not None:
        bucket["amount"] += float(amount)
    if commission is not None:
        bucket["commission"] += float(commission)


def _aggregate_sales(
        rows: list[list[Any]], cols: list[str],
        branches: dict[int, dict[str, Any]],
) -> tuple[dict[int, dict[str, Any]], dict[int, dict[str, Any]],
           dict[int, dict[str, Any]]]:
    """Group booked sales by advisor, branch and region in one pass."""
    if not cols:
        return {}, {}, {}
    ai = cols.index("advisor_id")
    bi = cols.index("branch_id")
    mi = cols.index("amount")
    ci = cols.index("commission")
    by_advisor: dict[int, dict[str, Any]] = {}
    by_branch: dict[int, dict[str, Any]] = {}
    by_region: dict[int, dict[str, Any]] = {}
    for row in rows:
        amount, commission = row[mi], row[ci]
        _add_measure(by_advisor, int(row[ai]), amount, commission)
        branch_id = int(row[bi])
        _add_measure(by_branch, branch_id, amount, commission)
        region_id = branches.get(branch_id, {}).get("region_id")
        if region_id is not None:
            _add_measure(by_region, int(region_id), amount, commission)
    return by_advisor, by_branch, by_region


class _HierarchyContext:
    """One-pass source snapshot shared by every level of a hierarchy build.

    A full export used to call :func:`build_level` 48 times (6 regions and 41
    branches), and each call copied and filtered the whole sales table.  With
    190k sales rows that meant 96 full scans and took ~30 seconds, blocking the
    event loop.  This context loads and aggregates the source tables once;
    individual levels and the export then only roll up the small pre-computed
    maps.
    """

    def __init__(self, from_ym: str, to_ym: str) -> None:
        self.from_ym = from_ym
        self.to_ym = to_ym
        self.maps: dict[str, dict[int, dict[str, Any]]] = {
            "regions": {}, "branches": {}, "advisors": {}}
        self.eligible: set[int] = set()
        self.plans: dict[int, float] = {}
        self.weights: dict[int, float] = {}
        self.quality_weighted: dict[int, float] = {}
        self.rating_weighted: dict[int, float] = {}
        self.by_advisor: dict[int, dict[str, Any]] = {}
        self.by_branch: dict[int, dict[str, Any]] = {}
        self.by_region: dict[int, dict[str, Any]] = {}
        self.prev_by_advisor: dict[int, dict[str, Any]] = {}
        self.prev_by_branch: dict[int, dict[str, Any]] = {}
        self.prev_by_region: dict[int, dict[str, Any]] = {}
        self.advisors_by_branch: dict[int, set[int]] = {}
        self.advisors_by_region: dict[int, set[int]] = {}
        self.branches_by_region: dict[int, set[int]] = {}

    @classmethod
    async def create(cls, cache: Any, from_ym: str,
                     to_ym: str) -> "_HierarchyContext":
        context = cls(from_ym, to_ym)
        await context._load(cache)
        return context

    async def _load(self, cache: Any) -> None:
        rcols, rrows = await _table(cache, "MIS_DIM_REGION")
        bcols, brows = await _table(cache, "MIS_DIM_BRANCH")
        acols, arows = await _table(cache, "MIS_DIM_ADVISOR")
        self.maps = {
            "regions": _as_map(rcols, rrows, "region_id"),
            "branches": _as_map(bcols, brows, "branch_id"),
            "advisors": _as_map(acols, arows, "advisor_id"),
        }

        scols, srows = await _table(cache, "MIS_FACT_SALES")
        current_rows = _filter_sales(srows, scols, self.from_ym, self.to_ym)
        prev_from, prev_to = reporting.comparable_period(self.from_ym, self.to_ym)
        previous_rows = _filter_sales(srows, scols, prev_from, prev_to)

        pcols, prows = await _table(cache, "MIS_FACT_ADVISOR_PERF")
        if pcols and "advisor_id" in pcols:
            eligible_index = pcols.index("advisor_id")
            self.eligible = ({int(row[eligible_index]) for row in prows}
                             & set(self.maps["advisors"]))
        elif scols:
            advisor_index = scols.index("advisor_id")
            self.eligible = ({int(row[advisor_index]) for row in current_rows}
                             & set(self.maps["advisors"]))

        # Plans and scores live at advisor grain; collecting them once avoids
        # repeating the 8k-row performance scan for every branch.
        if pcols and {"advisor_id", "perf_month", "plan_amount"} <= set(pcols):
            ai = pcols.index("advisor_id")
            mi = pcols.index("perf_month")
            pi = pcols.index("plan_amount")
            qi = pcols.index("quality_score") if "quality_score" in pcols else None
            ri = pcols.index("rating") if "rating" in pcols else None
            for row in prows:
                if not (self.from_ym <= str(row[mi])[:7] <= self.to_ym):
                    continue
                advisor_id = int(row[ai])
                if advisor_id not in self.eligible:
                    continue
                plan = float(row[pi] or 0)
                self.plans[advisor_id] = self.plans.get(advisor_id, 0.0) + plan
                weight = plan or 1.0
                self.weights[advisor_id] = self.weights.get(advisor_id, 0.0) + weight
                if qi is not None and row[qi] is not None:
                    self.quality_weighted[advisor_id] = (
                        self.quality_weighted.get(advisor_id, 0.0)
                        + float(row[qi]) * weight)
                if ri is not None and row[ri] is not None:
                    self.rating_weighted[advisor_id] = (
                        self.rating_weighted.get(advisor_id, 0.0)
                        + float(row[ri]) * weight)

        (self.by_advisor, self.by_branch,
         self.by_region) = _aggregate_sales(
            current_rows, scols, self.maps["branches"])
        (self.prev_by_advisor, self.prev_by_branch,
         self.prev_by_region) = _aggregate_sales(
            previous_rows, scols, self.maps["branches"])

        for advisor_id in self.eligible:
            advisor = self.maps["advisors"].get(advisor_id)
            if advisor is None or advisor.get("branch_id") is None:
                continue
            branch_id = int(advisor["branch_id"])
            self.advisors_by_branch.setdefault(branch_id, set()).add(advisor_id)
            region_id = self.maps["branches"].get(branch_id, {}).get("region_id")
            if region_id is not None:
                self.advisors_by_region.setdefault(int(region_id), set()).add(advisor_id)

        for branch_id in self.advisors_by_branch:
            region_id = self.maps["branches"].get(branch_id, {}).get("region_id")
            if region_id is not None:
                self.branches_by_region.setdefault(int(region_id), set()).add(branch_id)

    # -- roll-up helpers ----------------------------------------------------

    def _members(self, level: str, parent_id: int | None) -> list[int]:
        if level == "region":
            return sorted(self.branches_by_region)
        if parent_id is None:
            return []
        if level == "branch":
            return sorted(self.branches_by_region.get(parent_id, ()))
        return sorted(self.advisors_by_branch.get(parent_id, ()))

    def _current(self, level: str) -> dict[int, dict[str, Any]]:
        return {"region": self.by_region, "branch": self.by_branch,
                "advisor": self.by_advisor}[level]

    def _previous(self, level: str) -> dict[int, dict[str, Any]]:
        return {"region": self.prev_by_region, "branch": self.prev_by_branch,
                "advisor": self.prev_by_advisor}[level]

    def _plan(self, level: str, entity_id: int) -> float:
        if level == "advisor":
            return self.plans.get(entity_id, 0.0)
        advisor_ids = (self.advisors_by_branch.get(entity_id, ())
                       if level == "branch"
                       else self.advisors_by_region.get(entity_id, ()))
        return sum(self.plans.get(advisor_id, 0.0) for advisor_id in advisor_ids)

    def _advisors(self, level: str, entity_id: int) -> set[int]:
        if level == "advisor":
            return {entity_id} if entity_id in self.eligible else set()
        if level == "branch":
            return self.advisors_by_branch.get(entity_id, set())
        return self.advisors_by_region.get(entity_id, set())

    def _child_count(self, level: str, entity_id: int) -> int:
        if level == "advisor":
            return 0
        if level == "branch":
            return len(self.advisors_by_branch.get(entity_id, ()))
        return len(self.branches_by_region.get(entity_id, ()))

    def _score(self, advisor_ids: set[int],
               weighted: dict[int, float]) -> float | None:
        total_weight = sum(self.weights.get(aid, 1.0) for aid in advisor_ids)
        if not advisor_ids or not total_weight:
            return None
        return round(sum(weighted.get(aid, 0.0) for aid in advisor_ids)
                     / total_weight, 2)

    # -- payloads -----------------------------------------------------------

    def payload(self, level: str, parent: str | None) -> dict[str, Any]:
        if level not in LEVELS:
            raise ValueError("level must be region, branch or advisor")
        parent_id, parent_info = _resolve_parent(
            level, parent, self.maps, self.eligible)
        member_ids = self._members(level, parent_id)
        current = self._current(level)
        previous = self._previous(level)
        prev_from, prev_to = reporting.comparable_period(self.from_ym, self.to_ym)

        rows: list[dict[str, Any]] = []
        for entity_id in member_ids:
            identity = _identity(level, entity_id, self.maps)
            if identity is None:
                continue
            agg = current.get(entity_id, {})
            amount = round(float(agg.get("amount") or 0), 2)
            plan = round(self._plan(level, entity_id), 2)
            previous_amount = float(
                previous.get(entity_id, {}).get("amount") or 0)
            deals = int(agg.get("cnt") or 0)
            advisor_ids = self._advisors(level, entity_id)
            cells: dict[str, Any] = {
                "code": identity["code"],
                "name": identity["name"],
                "amount": amount,
                "plan": plan,
                "attainment": round(amount / plan * 100, 2) if plan else None,
                "mom": round((amount - previous_amount) / previous_amount * 100, 2)
                       if previous_amount else None,
                "deals": deals,
                "avg_ticket": round(amount / deals, 2) if deals else None,
                "share": None,  # filled once the level total is known
                "commission": round(float(agg.get("commission") or 0), 2),
                "quality": self._score(advisor_ids, self.quality_weighted),
                "rating": self._score(advisor_ids, self.rating_weighted),
                "status": "neutral",
            }
            cells["status"] = _status(cells["attainment"])
            rows.append({
                "id": entity_id,
                "code": identity["code"], "name": identity["name"],
                "subtitle": identity["subtitle"], "level": level,
                "has_children": CHILD_LEVEL[level] is not None,
                "child_count": self._child_count(level, entity_id),
                "status": cells["status"], "cells": cells,
            })

        rows.sort(key=lambda node: node["cells"]["amount"], reverse=True)
        total_amount = round(sum(node["cells"]["amount"] for node in rows), 2)
        for node in rows:
            node["cells"]["share"] = (
                round(node["cells"]["amount"] / total_amount * 100, 2)
                if total_amount else None)

        total_plan = round(sum(node["cells"]["plan"] for node in rows), 2)
        total_previous = round(sum(
            float(previous.get(eid, {}).get("amount") or 0)
            for eid in member_ids), 2)
        total_deals = sum(node["cells"]["deals"] for node in rows)
        all_advisors: set[int] = set()
        for entity_id in member_ids:
            all_advisors |= self._advisors(level, entity_id)
        total_cells: dict[str, Any] = {
            "code": "", "name": "Total in scope",
            "amount": total_amount, "plan": total_plan,
            "attainment": round(total_amount / total_plan * 100, 2)
                          if total_plan else None,
            "mom": round((total_amount - total_previous) / total_previous * 100, 2)
                   if total_previous else None,
            "deals": total_deals,
            "avg_ticket": round(total_amount / total_deals, 2) if total_deals else None,
            "share": 100.0 if rows else None,
            "commission": round(sum(node["cells"]["commission"] for node in rows), 2),
            "quality": self._score(all_advisors, self.quality_weighted),
            "rating": self._score(all_advisors, self.rating_weighted),
            "status": "neutral",
        }
        total_cells["status"] = _status(total_cells["attainment"])

        return {
            "level": level,
            "parent": parent_info,
            "columns": [dict(column) for column in COLUMNS],
            "groups": [dict(group) for group in GROUPS],
            "rows": rows,
            "total": {"cells": total_cells},
            "period": {"from": self.from_ym, "to": self.to_ym},
            "comparison": {"from": prev_from, "to": prev_to},
        }


def default_expansion(user: SessionUser | None, level: str,
                      rows: list[dict[str, Any]]) -> dict[str, Any]:
    """Optional first-load expansion for a region-scoped hierarchy head.

    The frontend applies this only to the initial request and only if the
    user's saved preference allows it. Returning a policy instead of a hidden
    client-side role check keeps the example ready for a real per-user or
    per-tenant setting: change ``DEFAULT_EXPANSION_ROLES`` or replace this
    function, and the response contract stays the same.
    """
    disabled: dict[str, Any] = {
        "enabled": False, "level": None, "codes": [], "reason": ""}
    if user is None or level != "region" or user.region_id is None:
        return disabled
    if user.role not in DEFAULT_EXPANSION_ROLES:
        return disabled
    region = next((row for row in rows if row.get("id") == user.region_id), None)
    if region is None or not region.get("code"):
        return disabled
    return {
        "enabled": True,
        "level": "region",
        "codes": [str(region["code"])],
        "reason": "region_scope",
    }


async def build_level(cache: Any, level: str, parent: str | None,
                      from_ym: str, to_ym: str,
                      context: _HierarchyContext | None = None) -> dict[str, Any]:
    """Aggregate one level of the hierarchy, scoped by the supplied repository.

    Pass a shared ``context`` when several levels are built together (an
    export); otherwise the context is created for this request only.
    """
    if level not in LEVELS:
        raise ValueError("level must be region, branch or advisor")
    if from_ym > to_ym:
        raise ValueError("from must not be after to")
    ctx = context if context is not None else await _HierarchyContext.create(
        cache, from_ym, to_ym)
    return ctx.payload(level, parent)


def _export_row(level_label: str, code: str, name: str, detail: str,
                cells: dict[str, Any]) -> list[Any]:
    values: list[Any] = [level_label, code, name, detail]
    for column in _EXPORT_MEASURES:
        key = column["key"]
        values.append(STATUS_LABELS.get(str(cells.get("status") or ""), "—")
                      if key == "status" else cells.get(key))
    return values


async def build_export(cache: Any, from_ym: str, to_ym: str) -> dict[str, Any]:
    """Full Region → Branch → Advisor table for a spreadsheet export.

    The UI is lazy, but an export is a snapshot: it contains every authorized
    member, including branches and advisors the user has not expanded.  The
    level label keeps the flat sheet understandable.
    """
    if from_ym > to_ym:
        raise ValueError("from must not be after to")
    context = await _HierarchyContext.create(cache, from_ym, to_ym)
    regions = context.payload("region", None)
    rows: list[list[Any]] = [
        _export_row("Total", "", "Total in scope", "", regions["total"]["cells"]),
    ]
    for region in regions["rows"]:
        rows.append(_export_row("Region", region["code"] or "", region["name"],
                                region["subtitle"], region["cells"]))
        branches = context.payload("branch", region["code"])
        for branch in branches["rows"]:
            rows.append(_export_row("Branch", branch["code"] or "", branch["name"],
                                    branch["subtitle"], branch["cells"]))
            advisors = context.payload("advisor", branch["code"])
            for advisor in advisors["rows"]:
                rows.append(_export_row("Advisor", advisor["code"] or "",
                                        advisor["name"], advisor["subtitle"],
                                        advisor["cells"]))
    return {
        "title": "Hierarchy — region / branch / advisor",
        "columns": [dict(column) for column in EXPORT_COLUMNS],
        "groups": [dict(group) for group in EXPORT_GROUPS],
        "rows": rows,
        "period": regions["period"],
        "reporting_context": regions.get("reporting_context", {}),
    }
