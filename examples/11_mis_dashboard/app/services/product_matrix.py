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


async def build_level(cache: Any, level: str, parent: str | None,
                      from_ym: str, to_ym: str,
                      detail: str = "group") -> dict[str, Any]:
    """Organization level with booked values by group or group + subgroup."""
    if level not in LEVELS:
        raise ValueError("level must be region, branch or advisor")
    if detail not in DETAILS:
        raise ValueError("detail must be group or subgroup")
    if from_ym > to_ym:
        raise ValueError("from must not be after to")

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

    current = await org._sale_rows(cache, from_ym, to_ym)
    scols, srows = current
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
    for row in srows:
        if ai is not None and int(row[ai]) not in eligible:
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

    # Keep the complete catalog in the header, including groups and subgroups
    # with no sales in this scope; a zero column is meaningful for a
    # branch-level view.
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

    parent_id, parent_info = org._resolve_parent(level, parent, maps, eligible)
    member_ids = org._members(level, parent_id, maps, eligible)

    values: dict[tuple[int, str], float] = {}
    subgroup_values: dict[tuple[int, str, str], float] = {}
    for row in srows:
        advisor_id = int(row[ai])
        if advisor_id not in eligible:
            continue
        product = products.get(int(row[pi]))
        if product is None:
            continue
        entity_id = org._entity_key(level, row, scols, maps["branches"])
        if entity_id is None:
            continue
        group = str(product.get("product_group") or "Unassigned")
        subgroup = str(product.get("product_subgroup") or "Unassigned")
        amount = float(row[vi] or 0)
        values[(entity_id, group)] = (
            values.get((entity_id, group), 0.0) + amount)
        subgroup_values[(entity_id, group, subgroup)] = (
            subgroup_values.get((entity_id, group, subgroup), 0.0) + amount)

    def child_count(entity_id: int) -> int:
        if level == "advisor":
            return 0
        members = {aid for aid in eligible if org._belongs(aid, entity_id, level, maps)}
        if level == "branch":
            return len(members)
        return len({maps["advisors"][aid].get("branch_id") for aid in members})

    rows: list[dict[str, Any]] = []
    for entity_id in member_ids:
        identity = org._identity(level, entity_id, maps)
        if identity is None:
            continue
        cells: dict[str, Any] = {
            "code": identity["code"],
            "name": identity["name"],
            "total": 0.0,
        }
        total = 0.0
        if detail == "group":
            for label in group_labels:
                value = round(values.get((entity_id, label), 0.0), 2)
                cells[group_keys[label]] = value
                total += value
        else:
            for group in group_labels:
                for label in subgroup_labels[group]:
                    key = subgroup_keys[(group, label)]
                    value = round(
                        subgroup_values.get((entity_id, group, label), 0.0), 2)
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

    total_cells: dict[str, Any] = {"code": "", "name": "Total in scope",
                                   "total": 0.0}
    if detail == "group":
        for label in group_labels:
            value = round(sum(row["cells"][group_keys[label]] for row in rows), 2)
            total_cells[group_keys[label]] = value
            total_cells["total"] += value
    else:
        for group in group_labels:
            for label in subgroup_labels[group]:
                key = subgroup_keys[(group, label)]
                value = round(sum(row["cells"][key] for row in rows), 2)
                total_cells[key] = value
                total_cells["total"] += value
    total_cells["total"] = round(total_cells["total"], 2)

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

    # A subgroup detail uses three header rows: measure band, product group,
    # then product subgroup.  Code and Name span all three rows so the frozen
    # organization columns stay readable while the product band scrolls.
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

    prev_from, prev_to = reporting.comparable_period(from_ym, to_ym)
    return {
        "level": level,
        "parent": parent_info,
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
        "rows": rows,
        "total": {"cells": total_cells},
        "period": {"from": from_ym, "to": to_ym},
        "comparison": {"from": prev_from, "to": prev_to},
    }
