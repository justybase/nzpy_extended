"""Cross-tab of the organization hierarchy and the product catalog.

Rows are Region -> Branch -> Advisor.  In the default ``group`` detail each
product group is one measure column.  The ``subgroup`` detail keeps the same
rows but exposes a three-row header: the booked-value measure band, product
groups, and their subgroups.  It is the "combine both drills" view: the lazy
organization tree from the hierarchy drill stays intact, while the measure band
is a product mix rather than the standard plan/attainment columns.  The same
scoped repository and eligibility rules apply, so every cell is restricted to
the signed-in user's organization.

Each level response is authoritative for its rows.  Parent totals and cells are
never derived from child API responses, so an organization row could later be
sourced from another table/database without changing the frontend contract.
"""

from __future__ import annotations

import re
from typing import Any

from app.services import hierarchy_drill as org
from app.services import reporting

# Reuse the organization drill's table, eligibility and parent helpers: the
# matrix is the same tree with a different measure band, not a second
# authorization implementation.

LEVELS = ("region", "branch", "advisor")
DETAILS = ("group", "subgroup")
CHILD_LEVEL = {"region": "branch", "branch": "advisor", "advisor": None}
LEVEL_LABEL = {"region": "Region", "branch": "Branch", "advisor": "Advisor"}


class MatrixKeyNotFound(LookupError):
    pass


def _slug(value: Any) -> str:
    slug = re.sub(r"[^A-Z0-9]+", "_", str(value or "").upper()).strip("_")
    return slug or "MIX"


def _group_key(label: str, used: set[str]) -> str:
    base = f"grp_{_slug(label).lower()}"
    key = base
    index = 2
    while key in used:
        key = f"{base}_{index}"
        index += 1
    used.add(key)
    return key


def _subgroup_key(group: str, subgroup: str, used: set[str]) -> str:
    base = f"sg_{_slug(group).lower()}_{_slug(subgroup).lower()}"
    key = base
    index = 2
    while key in used:
        key = f"{base}_{index}"
        index += 1
    used.add(key)
    return key


async def _context(cache: Any, from_ym: str, to_ym: str,
                   detail: str) -> dict[str, Any]:
    """Read every source table once and derive the shared matrix context.

    The level endpoint and the bulk tree endpoint both use this context, so
    expanding the organization tree never re-reads or re-aggregates the 190k-row
    fact table for each region and branch.
    """
    rcols, rrows = await org._table(cache, "MIS_DIM_REGION")
    bcols, brows = await org._table(cache, "MIS_DIM_BRANCH")
    acols, arows = await org._table(cache, "MIS_DIM_ADVISOR")
    maps: dict[str, dict[int, dict[str, Any]]] = {
        "regions": org._as_map(rcols, rrows, "region_id"),
        "branches": org._as_map(bcols, brows, "branch_id"),
        "advisors": org._as_map(acols, arows, "advisor_id"),
    }
    if not maps["advisors"]:
        raise MatrixKeyNotFound("MIS_DIM_ADVISOR is empty")

    pcols, prows = await org._table(cache, "MIS_DIM_PRODUCT")
    pidx = pcols.index("product_id") if "product_id" in pcols else None
    products = {int(row[pidx]): dict(zip(pcols, row))
                for row in prows} if pidx is not None else {}
    if not products:
        raise MatrixKeyNotFound("MIS_DIM_PRODUCT is empty")

    scols, srows = await org._sale_rows(cache, from_ym, to_ym)
    if not scols:
        raise reporting.DataNotReady("MIS_FACT_SALES is empty — run: python seed.py")
    ai = scols.index("advisor_id")
    pi = scols.index("product_id")
    vi = scols.index("amount")
    eligible = await org._eligible_advisors(cache, maps, from_ym, to_ym)

    # Column order follows catalog-wide booked value, so the biggest product
    # groups and subgroups stay on the left at every level and the table does
    # not reshuffle as the user drills into a branch.
    group_totals: dict[str, float] = {}
    subgroup_totals: dict[tuple[str, str], float] = {}
    catalog: dict[str, set[str]] = {}
    for product in products.values():
        group = str(product.get("product_group") or "Unassigned")
        subgroup = str(product.get("product_subgroup") or "Unassigned")
        catalog.setdefault(group, set()).add(subgroup)

    values: dict[tuple[int, str], float] = {}
    subgroup_values: dict[tuple[int, str, str], float] = {}
    for row in srows:
        advisor_id = int(row[ai])
        if advisor_id not in eligible:
            continue
        product = products.get(int(row[pi]))
        if product is None:
            continue
        group = str(product.get("product_group") or "Unassigned")
        subgroup = str(product.get("product_subgroup") or "Unassigned")
        amount = float(row[vi] or 0)
        group_totals[group] = group_totals.get(group, 0.0) + amount
        subgroup_totals[(group, subgroup)] = (
            subgroup_totals.get((group, subgroup), 0.0) + amount)
        for level in LEVELS:
            entity_id = org._entity_key(level, row, scols, maps["branches"])
            if entity_id is None:
                continue
            values[(level, entity_id, group)] = (
                values.get((level, entity_id, group), 0.0) + amount)
            subgroup_values[(level, entity_id, group, subgroup)] = (
                subgroup_values.get((level, entity_id, group, subgroup), 0.0)
                + amount)

    # Keep the complete catalog in the header, including groups and subgroups
    # with no sales in this scope; a zero column is meaningful at branch level.
    group_labels = sorted(
        catalog, key=lambda label: (-group_totals.get(label, 0.0), label))
    subgroup_labels = {
        group: sorted(
            catalog[group],
            key=lambda label: (
                -subgroup_totals.get((group, label), 0.0), label),
        )
        for group in group_labels
    }

    used_keys: set[str] = set()
    group_keys = {label: _group_key(label, used_keys) for label in group_labels}
    subgroup_keys = {
        (group, label): _subgroup_key(group, label, used_keys)
        for group in group_labels for label in subgroup_labels[group]
    }

    columns: list[dict[str, Any]] = [
        {"key": "code", "label": "Code", "fmt": "str",
         "description": "Region, branch or advisor business key."},
        {"key": "name", "label": "Name", "fmt": "str",
         "description": "Organization member; the grey suffix shows its "
                        "parent area, city or role."},
        {"key": "total", "label": "All products", "fmt": "eur",
         "description": "Booked value across every product group in the period."},
    ]
    if detail == "group":
        for label in group_labels:
            columns.append({
                "key": group_keys[label], "label": label, "fmt": "eur",
                "description": f"Booked value for {label} in the selected months.",
            })
    else:
        for group in group_labels:
            for label in subgroup_labels[group]:
                columns.append({
                    "key": subgroup_keys[(group, label)],
                    "label": f"{group} · {label}", "fmt": "eur",
                    "description": f"Booked value for {label} in the {group} "
                                   "group, in the selected months.",
                })

    header_rows: list[list[dict[str, Any]]] = []
    if detail == "subgroup":
        leaf_count = sum(len(subgroup_labels[group]) for group in group_labels)
        header_rows = [
            [
                {"label": "Code", "rowspan": 3, "sort": "code",
                 "sticky": "code"},
                {"label": "Name", "rowspan": 3, "sort": "name",
                 "sticky": "name"},
                {"label": "Booked value (€)", "colspan": leaf_count + 1,
                 "align": "left",
                 "description": "Booked sales value in EUR. The header reads "
                                "measure, then product group, then subgroup."},
            ],
            [
                {"label": "All products", "rowspan": 2, "sort": "total",
                 "numeric": True,
                 "description": "Booked value across every product subgroup."},
                *[
                    {"label": group,
                     "colspan": len(subgroup_labels[group]),
                     "group_start": True,
                     "description": f"Booked value for {group} in the "
                                    "selected months."}
                    for group in group_labels
                ],
            ],
            [
                {"label": label, "sort": subgroup_keys[(group, label)],
                 "numeric": True,
                 "group_start": label == subgroup_labels[group][0],
                 "description": f"{group} · {label}: booked value in EUR."}
                for group in group_labels
                for label in subgroup_labels[group]
            ],
        ]

    # Child counts come from the eligible population, not from the fact rows,
    # so zero-sales members still expose their branches and advisors.
    advisors_by_branch: dict[int, set[int]] = {}
    branches_by_region: dict[int, set[int]] = {}
    for advisor_id in eligible:
        branch_id = maps["advisors"][advisor_id].get("branch_id")
        if branch_id is None:
            continue
        branch_id = int(branch_id)
        advisors_by_branch.setdefault(branch_id, set()).add(advisor_id)
        region_id = maps["branches"].get(branch_id, {}).get("region_id")
        if region_id is not None:
            branches_by_region.setdefault(int(region_id), set()).add(branch_id)

    prev_from, prev_to = reporting.comparable_period(from_ym, to_ym)
    return {
        "maps": maps, "eligible": eligible, "detail": detail,
        "group_labels": group_labels, "subgroup_labels": subgroup_labels,
        "group_keys": group_keys, "subgroup_keys": subgroup_keys,
        "values": values, "subgroup_values": subgroup_values,
        "advisors_by_branch": advisors_by_branch,
        "branches_by_region": branches_by_region,
        "columns": columns,
        "groups": [
            {"label": "Entity", "start": 0, "span": 2,
             "description": "Organization hierarchy and its business keys."},
            {"label": ("Booked by product group" if detail == "group"
                       else "Booked by group and subgroup"),
             "start": 2, "span": len(columns) - 2,
             "description": "Booked sales values, in EUR, split by product "
                            "group. The total column covers all groups."},
        ],
        "header_rows": header_rows,
        "period": {"from": from_ym, "to": to_ym},
        "comparison": {"from": prev_from, "to": prev_to},
    }


def _rows_for(ctx: dict[str, Any], level: str,
              parent_id: int | None) -> list[dict[str, Any]]:
    maps = ctx["maps"]
    detail = ctx["detail"]
    group_labels = ctx["group_labels"]
    subgroup_labels = ctx["subgroup_labels"]
    group_keys = ctx["group_keys"]
    subgroup_keys = ctx["subgroup_keys"]
    values = ctx["values"]
    subgroup_values = ctx["subgroup_values"]

    def child_count(entity_id: int) -> int:
        if level == "advisor":
            return 0
        if level == "branch":
            return len(ctx["advisors_by_branch"].get(entity_id, ()))
        return len(ctx["branches_by_region"].get(entity_id, ()))

    rows: list[dict[str, Any]] = []
    for entity_id in org._members(level, parent_id, maps, ctx["eligible"]):
        identity = org._identity(level, entity_id, maps)
        if identity is None:
            continue
        cells: dict[str, Any] = {
            "code": identity["code"], "name": identity["name"], "total": 0.0}
        total = 0.0
        if detail == "group":
            for label in group_labels:
                value = round(
                    values.get((level, entity_id, label), 0.0), 2)
                cells[group_keys[label]] = value
                total += value
        else:
            for group in group_labels:
                for label in subgroup_labels[group]:
                    key = subgroup_keys[(group, label)]
                    value = round(
                        subgroup_values.get(
                            (level, entity_id, group, label), 0.0), 2)
                    cells[key] = value
                    total += value
        cells["total"] = round(total, 2)
        rows.append({
            "code": identity["code"], "name": identity["name"],
            "subtitle": identity["subtitle"], "level": level,
            "has_children": CHILD_LEVEL[level] is not None,
            "child_count": child_count(entity_id), "status": "neutral",
            "path": "", "cells": cells,
        })
    rows.sort(key=lambda node: node["cells"]["total"] or 0, reverse=True)
    return rows


def _payload(ctx: dict[str, Any], level: str,
             parent: dict[str, Any] | None,
             rows: list[dict[str, Any]]) -> dict[str, Any]:
    total_cells: dict[str, Any] = {
        "code": "", "name": "Total in scope", "total": 0.0}
    if ctx["detail"] == "group":
        for label in ctx["group_labels"]:
            key = ctx["group_keys"][label]
            value = round(sum(row["cells"][key] for row in rows), 2)
            total_cells[key] = value
            total_cells["total"] += value
    else:
        for group in ctx["group_labels"]:
            for label in ctx["subgroup_labels"][group]:
                key = ctx["subgroup_keys"][(group, label)]
                value = round(sum(row["cells"][key] for row in rows), 2)
                total_cells[key] = value
                total_cells["total"] += value
    total_cells["total"] = round(total_cells["total"], 2)
    return {
        "level": level,
        "parent": parent,
        "columns": ctx["columns"],
        "groups": ctx["groups"],
        "header_rows": ctx["header_rows"],
        "rows": rows,
        "total": {"cells": total_cells},
        "period": ctx["period"],
        "comparison": ctx["comparison"],
    }


async def build_level(cache: Any, level: str, parent: str | None,
                      from_ym: str, to_ym: str,
                      detail: str = "group",
                      user: Any = None) -> dict[str, Any]:
    """Organization level with booked values by group or group + subgroup."""
    if level not in LEVELS:
        raise ValueError("level must be region, branch or advisor")
    if detail not in DETAILS:
        raise ValueError("detail must be group or subgroup")
    if from_ym > to_ym:
        raise ValueError("from must not be after to")
    ctx = await _context(cache, from_ym, to_ym, detail)
    parent_id, parent_info = org._resolve_parent(
        level, parent, ctx["maps"], ctx["eligible"])
    payload = _payload(ctx, level, parent_info,
                       _rows_for(ctx, level, parent_id))
    payload["default_expansion"] = _default_expansion(
        user, level, ctx["maps"])
    return payload


def _default_expansion(user: Any, level: str,
                       maps: dict[str, dict[int, dict[str, Any]]]) -> dict[str, Any]:
    """Resolve the region-scope policy through the matrix's id maps.

    Matrix rows expose the region code but not its surrogate id, so the shared
    hierarchy policy (which matches on ``id``) receives a small id/code view of
    the region dimension instead of the response rows. Any non-region level is
    left to the same policy, which disables itself.
    """
    regions = maps.get("regions", {})
    rows = [{"id": region_id, "code": entity.get("region_code")}
            for region_id, entity in regions.items()]
    return org.default_expansion(user, level, rows)


async def build_tree(cache: Any, from_ym: str, to_ym: str,
                     detail: str = "group") -> dict[str, Any]:
    """All organization levels in one payload for the browser's Expand all.

    Expanding the matrix level by level used to issue one request per region
    and branch (47 on the demo data), and every request re-read the full
    aggregation. The shared context above reads each source table once and
    derives every level from it.
    """
    if detail not in DETAILS:
        raise ValueError("detail must be group or subgroup")
    if from_ym > to_ym:
        raise ValueError("from must not be after to")
    ctx = await _context(cache, from_ym, to_ym, detail)
    maps = ctx["maps"]
    eligible = ctx["eligible"]
    levels: dict[str, dict[str, Any]] = {}
    for region_id in org._members("region", None, maps, eligible):
        region = org._identity("region", region_id, maps)
        if region is None:
            continue
        # A key holds the children of that member, matching pvNodeKey in the
        # browser: region:<code> -> branches, branch:<code> -> advisors.
        levels[f"region:{region['code']}"] = _payload(
            ctx, "branch", region,
            _rows_for(ctx, "branch", region_id))
        for branch_id in org._members("branch", region_id, maps, eligible):
            branch = org._identity("branch", branch_id, maps)
            if branch is None:
                continue
            levels[f"branch:{branch['code']}"] = _payload(
                ctx, "advisor", branch,
                _rows_for(ctx, "advisor", branch_id))
    root_rows = _rows_for(ctx, "region", None)
    return {
        "level": "tree",
        "rows": root_rows,
        "levels": levels,
        "columns": ctx["columns"],
        "groups": ctx["groups"],
        "header_rows": ctx["header_rows"],
        "total": {"cells": _payload(ctx, "region", None, root_rows)
                  ["total"]["cells"]},
        "period": ctx["period"],
        "comparison": ctx["comparison"],
    }
