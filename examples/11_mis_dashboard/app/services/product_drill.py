"""One-level-at-a-time product drill report.

The product hierarchy has three levels: group -> subgroup -> product.  It is
deliberately shaped like the organization drill so the frontend can reuse the
same dense table language: the client asks for one level below a parent and
only a small slice crosses the wire.  All aggregation runs over the already
cached MIS_* tables; authorized sales rows are supplied by the scoped
repository, so a user never sees turnover from outside their organization.
"""

from __future__ import annotations

import re
from typing import Any

from app.services import reporting

LEVELS = ("group", "subgroup", "product")
CHILD_LEVEL = {"group": "subgroup", "subgroup": "product", "product": None}
LEVEL_LABEL = {"group": "Group", "subgroup": "Subgroup", "product": "Product"}

COLUMNS: tuple[dict[str, str], ...] = (
    {"key": "code", "label": "Code", "fmt": "str",
     "description": "Stable key of the product group, subgroup or product."},
    {"key": "name", "label": "Name", "fmt": "str",
     "description": "Product group, subgroup or product name."},
    {"key": "amount", "label": "Booked", "fmt": "eur",
     "description": "Booked sales value for the selected months, after "
                    "cancellations, in EUR."},
    {"key": "deals", "label": "Deals", "fmt": "int",
     "description": "Number of booked sales transactions in the period."},
    {"key": "avg_ticket", "label": "Avg ticket", "fmt": "eur",
     "description": "Booked value divided by deals — the average value of "
                    "one transaction."},
    {"key": "commission", "label": "Commission", "fmt": "eur",
     "description": "Commission accrued on the booked sales in the period."},
    {"key": "share", "label": "Share", "fmt": "pct",
     "description": "Share of the total booked value in the current scope; "
                    "the total row is always 100%."},
    {"key": "mom", "label": "MoM", "fmt": "pct",
     "description": "Change against the immediately preceding period of the "
                    "same length."},
)

GROUPS: tuple[dict[str, Any], ...] = (
    {"label": "Entity", "start": 0, "span": 2,
     "description": "Product hierarchy grain and its business keys."},
    {"label": "Sales", "start": 2, "span": 4,
     "description": "Booked value, deal volume, average ticket and commission."},
    {"label": "Mix", "start": 6, "span": 2,
     "description": "Share of the current scope and momentum against the "
                    "comparable preceding period."},
)


class ProductKeyNotFound(LookupError):
    pass


def _slug(value: Any) -> str:
    slug = re.sub(r"[^A-Z0-9]+", "_", str(value or "").upper()).strip("_")
    return slug or "UNKNOWN"


async def _sales_by_product(cache: Any, from_ym: str, to_ym: str) -> dict[int, dict[str, float]]:
    """Booked amount / deal count / commission per product for one period."""
    try:
        cols, rows = await cache.get_table("MIS_FACT_SALES")
    except KeyError:
        return {}
    cols = list(cols)
    if not {"sale_date", "product_id", "sale_status", "amount"} <= set(cols):
        return {}
    di = cols.index("sale_date")
    pi = cols.index("product_id")
    si = cols.index("sale_status")
    ai = cols.index("amount")
    ci = cols.index("commission") if "commission" in cols else None
    result: dict[int, dict[str, float]] = {}
    for row in rows:
        if row[si] != "BOOKED":
            continue
        if not (from_ym <= str(row[di])[:7] <= to_ym):
            continue
        product_id = int(row[pi])
        bucket = result.setdefault(
            product_id, {"amount": 0.0, "deals": 0.0, "commission": 0.0})
        bucket["amount"] += float(row[ai] or 0)
        bucket["deals"] += 1
        if ci is not None:
            bucket["commission"] += float(row[ci] or 0)
    return result


async def _products(cache: Any) -> list[dict[str, Any]]:
    try:
        cols, rows = await cache.get_table("MIS_DIM_PRODUCT")
    except KeyError:
        return []
    cols = list(cols)
    return [dict(zip(cols, row)) for row in rows]


def _group_code(name: str) -> str:
    return _slug(name)


def _subgroup_codes(products: list[dict[str, Any]]) -> dict[tuple[str, str], str]:
    """Stable, globally unique subgroup keys for the parent/child contract."""
    all_pairs = sorted({(str(p.get("product_group") or ""),
                         str(p.get("product_subgroup") or ""))
                        for p in products})
    counts: dict[str, int] = {}
    for _, subgroup in all_pairs:
        base = _slug(subgroup)
        counts[base] = counts.get(base, 0) + 1
    codes: dict[tuple[str, str], str] = {}
    for group, subgroup in all_pairs:
        base = _slug(subgroup)
        codes[(group, subgroup)] = (
            base if counts[base] == 1 else f"{_slug(group)}__{base}")
    return codes


def _metrics(metrics: dict[int, dict[str, float]],
             product_ids: list[int]) -> dict[str, float]:
    amount = sum(metrics.get(pid, {}).get("amount", 0.0) for pid in product_ids)
    deals = sum(metrics.get(pid, {}).get("deals", 0.0) for pid in product_ids)
    commission = sum(metrics.get(pid, {}).get("commission", 0.0)
                     for pid in product_ids)
    return {"amount": amount, "deals": int(deals), "commission": commission}


async def _level_metrics(
    cache: Any, level: str,
    selected: list[tuple[str, str, list[dict[str, Any]]]],
    from_ym: str, to_ym: str,
) -> dict[str, dict[str, float]]:
    """Booked metrics for one level, keyed by row code.

    The level is part of the contract on purpose. A deployment may source
    group rows from a different table or database and return their metrics
    here; the frontend still receives ordinary rows and never rolls children
    up into a parent. The default aggregates the product sales fact.
    """
    by_product = await _sales_by_product(cache, from_ym, to_ym)
    metrics: dict[str, dict[str, float]] = {}
    for _, code, members in selected:
        ids = [int(p["product_id"]) for p in members
               if p.get("product_id") is not None]
        metrics[code] = _metrics(by_product, ids)
    return metrics


def _cells(name: str, code: str | None, current: dict[str, float],
           previous_amount: float, total_amount: float) -> dict[str, Any]:
    amount = round(current["amount"], 2)
    deals = int(current["deals"])
    return {
        "code": code,
        "name": name,
        "amount": amount,
        "deals": deals,
        "avg_ticket": round(amount / deals, 2) if deals else None,
        "commission": round(current["commission"], 2),
        "share": round(amount / total_amount * 100, 2) if total_amount else None,
        "mom": round((amount - previous_amount) / previous_amount * 100, 2)
               if previous_amount else None,
    }


async def build_level(cache: Any, level: str, parent: str | None,
                      from_ym: str, to_ym: str) -> dict[str, Any]:
    """Aggregate one product-hierarchy level inside the supplied scope.

    A response is the complete source of truth for its rows. Parent values are
    never derived from child API responses, and ``_level_metrics`` can be
    replaced per level to read a different table or database.
    """
    if level not in LEVELS:
        raise ValueError("level must be group, subgroup or product")
    if from_ym > to_ym:
        raise ValueError("from must not be after to")

    products = await _products(cache)
    if not products:
        raise ProductKeyNotFound("MIS_DIM_PRODUCT is empty")
    subgroup_codes = _subgroup_codes(products)

    def group_of(p: dict[str, Any]) -> str:
        return str(p.get("product_group") or "Unassigned")

    def subgroup_of(p: dict[str, Any]) -> str:
        return str(p.get("product_subgroup") or "Unassigned")

    groups: dict[str, list[dict[str, Any]]] = {}
    subgroups: dict[tuple[str, str], list[dict[str, Any]]] = {}
    for product in products:
        group = group_of(product)
        groups.setdefault(group, []).append(product)
        subgroups.setdefault((group, subgroup_of(product)), []).append(product)

    parent_info: dict[str, Any] | None = None
    if level == "group":
        selected: list[tuple[str, str, list[dict[str, Any]]]] = [
            (group, _group_code(group), items) for group, items in groups.items()
        ]
    elif level == "subgroup":
        wanted = (parent or "").strip()
        match = next((group for group in groups
                      if _group_code(group).upper() == wanted.upper()), None)
        if match is None:
            raise ProductKeyNotFound(f"Unknown product group: {parent}")
        parent_info = {"code": _group_code(match), "name": match, "level": "group"}
        selected = [
            (subgroup, subgroup_codes[(match, subgroup)], items)
            for (group, subgroup), items in subgroups.items()
            if group == match
        ]
    else:
        wanted = (parent or "").strip()
        match = next(((group, subgroup) for (group, subgroup) in subgroups
                      if subgroup_codes[(group, subgroup)].upper() == wanted.upper()),
                     None)
        if match is None:
            raise ProductKeyNotFound(f"Unknown product subgroup: {parent}")
        group, subgroup = match
        parent_info = {"code": subgroup_codes[match], "name": subgroup,
                       "level": "subgroup"}
        selected = [
            (str(p.get("product_name") or p.get("product_code") or ""),
             str(p.get("product_code") or ""), [p])
            for p in subgroups[match]
        ]

    current = await _level_metrics(cache, level, selected, from_ym, to_ym)
    prev_from, prev_to = reporting.comparable_period(from_ym, to_ym)
    previous = await _level_metrics(cache, level, selected, prev_from, prev_to)

    calculated: list[dict[str, Any]] = []
    for name, code, members in selected:
        current_metrics = current[code]
        previous_metrics = previous[code]
        if level == "group":
            child_count = len({subgroup_of(p) for p in members})
            subtitle = f"{child_count} subgroups · {len(members)} products"
        elif level == "subgroup":
            child_count = len(members)
            subtitle = f"{child_count} products"
        else:
            child_count = 0
            product = members[0]
            subtitle = f"{group_of(product)} · {subgroup_of(product)}"
        calculated.append({
            "code": code, "name": name, "subtitle": subtitle,
            "level": level, "has_children": level != "product",
            "child_count": child_count,
            "status": "neutral",
            "_amount": current_metrics["amount"],
            "_previous": previous_metrics["amount"],
            "_metrics": current_metrics,
        })

    total_amount = round(sum(row["_amount"] for row in calculated), 2)
    total_previous = sum(row["_previous"] for row in calculated)
    rows: list[dict[str, Any]] = []
    for item in calculated:
        cells = _cells(item["name"], item["code"], item["_metrics"],
                       item["_previous"], total_amount)
        rows.append({
            "code": item["code"], "name": item["name"],
            "subtitle": item["subtitle"], "level": item["level"],
            "has_children": item["has_children"],
            "child_count": item["child_count"], "status": "neutral",
            "path": "", "cells": cells,
        })
    rows.sort(key=lambda node: node["cells"]["amount"] or 0, reverse=True)

    total_metrics = {
        "amount": sum(item["_metrics"]["amount"] for item in calculated),
        "deals": sum(item["_metrics"]["deals"] for item in calculated),
        "commission": sum(item["_metrics"]["commission"] for item in calculated),
    }
    total_cells = _cells("Total in scope", "", total_metrics,
                         total_previous, total_amount)
    total_cells["share"] = 100.0 if rows else None

    return {
        "level": level,
        "parent": parent_info,
        "columns": [dict(column) for column in COLUMNS],
        "groups": [dict(group) for group in GROUPS],
        "rows": rows,
        "total": {"cells": total_cells},
        "period": {"from": from_ym, "to": to_ym},
        "comparison": {"from": prev_from, "to": prev_to},
    }


async def build_tree(cache: Any, from_ym: str, to_ym: str) -> dict[str, Any]:
    """Every product level in one payload for Flat and Expand all.

    The level endpoint intentionally re-reads the dimensions for every request;
    that keeps each payload authoritative. Walking a 10k-product catalogue one
    subgroup at a time would repeat the fact-table scan hundreds of times, so
    this bulk variant reads the product dimension and booked sales once and
    rolls the shared maps up into group, subgroup and product rows.
    """
    if from_ym > to_ym:
        raise ValueError("from must not be after to")

    products = await _products(cache)
    if not products:
        raise ProductKeyNotFound("MIS_DIM_PRODUCT is empty")
    subgroup_codes = _subgroup_codes(products)

    groups: dict[str, list[dict[str, Any]]] = {}
    subgroups: dict[tuple[str, str], list[dict[str, Any]]] = {}
    for product in products:
        group = str(product.get("product_group") or "Unassigned")
        subgroup = str(product.get("product_subgroup") or "Unassigned")
        groups.setdefault(group, []).append(product)
        subgroups.setdefault((group, subgroup), []).append(product)

    current = await _sales_by_product(cache, from_ym, to_ym)
    prev_from, prev_to = reporting.comparable_period(from_ym, to_ym)
    previous = await _sales_by_product(cache, prev_from, prev_to)

    def bucket(metrics: dict[int, dict[str, float]], product_id: int) -> dict[str, float]:
        return metrics.get(product_id, {"amount": 0.0, "deals": 0.0,
                                        "commission": 0.0})

    def rollup(metrics: dict[int, dict[str, float]],
               members: list[dict[str, Any]]) -> dict[str, float]:
        ids = [int(p["product_id"]) for p in members
               if p.get("product_id") is not None]
        return _metrics(metrics, ids)

    def payload(level: str, parent: dict[str, Any] | None,
                rows: list[dict[str, Any]], total_cells: dict[str, Any]) -> dict[str, Any]:
        return {
            "level": level,
            "parent": parent,
            "columns": [dict(column) for column in COLUMNS],
            "groups": [dict(group) for group in GROUPS],
            "rows": rows,
            "total": {"cells": total_cells},
            "period": {"from": from_ym, "to": to_ym},
            "comparison": {"from": prev_from, "to": prev_to},
        }

    all_metrics = rollup(current, products)
    all_previous = rollup(previous, products)["amount"]
    catalog_total = round(all_metrics["amount"], 2)
    catalog_cells = _cells("Total in scope", "", all_metrics,
                           all_previous, catalog_total)
    catalog_cells["share"] = 100.0 if products else None

    levels: dict[str, dict[str, Any]] = {}
    root_rows: list[dict[str, Any]] = []
    for group, group_products in groups.items():
        group_code = _group_code(group)
        group_metrics = rollup(current, group_products)
        group_previous = rollup(previous, group_products)["amount"]
        group_total = round(group_metrics["amount"], 2)
        group_subgroups = {
            (g, subgroup): items
            for (g, subgroup), items in subgroups.items() if g == group
        }
        subgroup_rows: list[dict[str, Any]] = []
        for (_, subgroup), items in group_subgroups.items():
            sg_code = subgroup_codes[(group, subgroup)]
            sg_metrics = rollup(current, items)
            sg_previous = rollup(previous, items)["amount"]
            sg_total = round(sg_metrics["amount"], 2)

            product_rows: list[dict[str, Any]] = []
            for product in items:
                product_name = str(
                    product.get("product_name") or product.get("product_code") or "")
                product_code = str(product.get("product_code") or "")
                product_id = int(product["product_id"])
                metrics = bucket(current, product_id)
                cells = _cells(product_name, product_code, metrics,
                               bucket(previous, product_id)["amount"], sg_total)
                product_rows.append({
                    "code": product_code, "name": product_name,
                    "subtitle": f"{group} · {subgroup}",
                    "level": "product", "has_children": False,
                    "child_count": 0, "status": "neutral", "path": "",
                    "cells": cells,
                })
            product_rows.sort(
                key=lambda node: node["cells"]["amount"] or 0, reverse=True)
            product_cells = _cells(
                "Total in scope", "", sg_metrics, sg_previous, sg_total)
            product_cells["share"] = 100.0 if product_rows else None
            levels[f"subgroup:{sg_code}"] = payload(
                "product", {"code": sg_code, "name": subgroup,
                            "level": "subgroup"},
                product_rows, product_cells)

            cells = _cells(subgroup, sg_code, sg_metrics, sg_previous,
                           group_total)
            subgroup_rows.append({
                "code": sg_code, "name": subgroup,
                "subtitle": f"{len(items)} products",
                "level": "subgroup", "has_children": True,
                "child_count": len(items), "status": "neutral", "path": "",
                "cells": cells,
            })
        subgroup_rows.sort(
            key=lambda node: node["cells"]["amount"] or 0, reverse=True)
        group_cells = _cells("Total in scope", "", group_metrics,
                             group_previous, group_total)
        group_cells["share"] = 100.0 if subgroup_rows else None
        levels[f"group:{group_code}"] = payload(
            "subgroup", {"code": group_code, "name": group, "level": "group"},
            subgroup_rows, group_cells)

        cells = _cells(group, group_code, group_metrics, group_previous,
                       catalog_total)
        root_rows.append({
            "code": group_code, "name": group,
            "subtitle": f"{len(group_subgroups)} subgroups · "
                        f"{len(group_products)} products",
            "level": "group", "has_children": True,
            "child_count": len(group_subgroups), "status": "neutral",
            "path": "", "cells": cells,
        })
    root_rows.sort(key=lambda node: node["cells"]["amount"] or 0, reverse=True)
    return {
        "level": "tree",
        "rows": root_rows,
        "levels": levels,
        "columns": [dict(column) for column in COLUMNS],
        "groups": [dict(group) for group in GROUPS],
        "total": {"cells": catalog_cells},
        "period": {"from": from_ym, "to": to_ym},
        "comparison": {"from": prev_from, "to": prev_to},
    }
