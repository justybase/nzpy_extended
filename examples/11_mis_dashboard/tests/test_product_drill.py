"""Unit tests for the product drill and the organization × product matrix."""

from __future__ import annotations

import sys
from pathlib import Path
from typing import Any

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from fakes import FakeRepository  # noqa: E402
from app.core.roles import SessionUser  # noqa: E402
from app.services import product_drill  # noqa: E402
from app.services.report_service import ReportService  # noqa: E402

REGION_COLS = ["region_id", "region_code", "region_name", "area_name", "seat_city"]
REGIONS = [[1, "RCEN", "Central Region", "Dublin Area", "Dublin"],
           [2, "RNOR", "Northern Region", "Border Area", "Sligo"]]
BRANCH_COLS = ["branch_id", "branch_code", "branch_name", "region_id", "city",
               "district", "open_date", "status"]
BRANCHES = [[1, "DUB01", "Branch Dublin City Centre", 1, "Dublin", "City Centre",
             "2012-01-01", "ACTIVE"],
            [2, "BEL01", "Branch Belfast", 2, "Belfast", "North",
             "2014-01-01", "ACTIVE"]]
ADVISOR_COLS = ["advisor_id", "advisor_code", "first_name", "last_name",
                "branch_id", "role", "hire_date", "status"]
ADVISORS = [[1, "P0001", "Sean", "Murphy", 1, "Client Advisor", "2015-01-01", "ACTIVE"],
            [2, "P0002", "Aoife", "Kelly", 1, "Investment Advisor", "2016-01-01", "ACTIVE"],
            [3, "P0003", "John", "Doe", 2, "Client Advisor", "2017-01-01", "ACTIVE"]]
PRODUCT_COLS = ["product_id", "product_code", "product_name", "product_group",
                "product_subgroup", "is_balance_product"]
PRODUCTS = [[1, "KRED_GOT", "Cash loan", "Loans", "Cash loans", 0],
            [2, "KRED_HIP", "Mortgage loan", "Loans", "Mortgage loans", 0],
            [3, "INW_FUN", "Investment funds", "Investments", "Funds", 1]]
SALES_COLS = ["sale_id", "sale_date", "branch_id", "advisor_id", "product_id",
              "channel_id", "customer_id", "amount", "commission", "sale_status"]
SALES = [
    [1, "2025-08-01", 1, 1, 1, 1, 100001, 8000.0, 64.0, "BOOKED"],
    [2, "2025-09-05", 1, 1, 1, 1, 100002, 10000.0, 80.0, "BOOKED"],
    [3, "2025-09-20", 1, 2, 2, 1, 100003, 20000.0, 160.0, "BOOKED"],
    [4, "2025-10-03", 1, 1, 1, 1, 100004, 15000.0, 120.0, "BOOKED"],
    [5, "2025-10-10", 2, 3, 3, 1, 100005, 5000.0, 40.0, "BOOKED"],
    [6, "2025-10-11", 2, 3, 3, 1, 100006, 9000.0, 70.0, "CANCELLED"],
]
PERF_COLS = ["advisor_id", "perf_month", "plan_amount", "quality_score", "rating"]
PERF = [
    [1, "2025-09-01", 10000.0, 90, 5],
    [1, "2025-10-01", 10000.0, 90, 5],
    [2, "2025-09-01", 20000.0, 80, 4],
    [2, "2025-10-01", 20000.0, 80, 4],
    [3, "2025-09-01", 10000.0, 70, 3],
    [3, "2025-10-01", 10000.0, 70, 3],
]
TABLES: dict[str, tuple[list[str], list[list[Any]]]] = {
    "MIS_DIM_REGION": (REGION_COLS, REGIONS),
    "MIS_DIM_BRANCH": (BRANCH_COLS, BRANCHES),
    "MIS_DIM_ADVISOR": (ADVISOR_COLS, ADVISORS),
    "MIS_DIM_PRODUCT": (PRODUCT_COLS, PRODUCTS),
    "MIS_FACT_SALES": (SALES_COLS, SALES),
    "MIS_FACT_ADVISOR_PERF": (PERF_COLS, PERF),
}

FULL_USER = SessionUser(code="NET_HEAD01", name="Network head", role="NETWORK_HEAD")
BRANCH_USER = SessionUser(code="BR_DIR_BEL01", name="Branch director",
                          role="BRANCH_DIRECTOR", branch_id=2)
REGIONAL_USER = SessionUser(code="REG_DIR_RNOR", name="Regional director",
                            role="REGIONAL_DIRECTOR", region_id=2)


@pytest.fixture
def service() -> ReportService:
    return ReportService(FakeRepository(TABLES), ttl=60)


async def test_product_groups_roll_up_booked_and_mix(service: ReportService) -> None:
    payload = await service.product_level(
        "group", None, "2025-09", "2025-10", FULL_USER)
    assert payload["level"] == "group"
    rows = {row["code"]: row for row in payload["rows"]}
    assert set(rows) == {"LOANS", "INVESTMENTS"}
    assert rows["LOANS"]["cells"]["amount"] == 45000.0
    assert rows["LOANS"]["cells"]["deals"] == 3
    assert rows["LOANS"]["cells"]["share"] == 90.0
    assert rows["LOANS"]["child_count"] == 2
    assert rows["LOANS"]["has_children"] is True
    assert rows["INVESTMENTS"]["cells"]["amount"] == 5000.0
    assert rows["INVESTMENTS"]["cells"]["share"] == 10.0
    # Comparable Jul-Aug contains the 8,000 August booking.
    assert rows["LOANS"]["cells"]["mom"] == 462.5
    assert payload["total"]["cells"]["amount"] == 50000.0
    assert payload["total"]["cells"]["share"] == 100.0


async def test_group_level_can_use_an_independent_metrics_source(
        service: ReportService, monkeypatch: pytest.MonkeyPatch) -> None:
    original = product_drill._level_metrics

    async def fake_level_metrics(cache: Any, level: str, selected: Any,
                                 from_ym: str, to_ym: str) -> dict[str, Any]:
        if level == "group":
            # A deployment may read group rows from another table/database;
            # these values deliberately do not equal the sum of subgroups.
            return {code: {"amount": 999999.0, "deals": 1, "commission": 0.0}
                    for _, code, _ in selected}
        return await original(cache, level, selected, from_ym, to_ym)

    monkeypatch.setattr(product_drill, "_level_metrics", fake_level_metrics)
    groups = await service.product_level(
        "group", None, "2025-09", "2025-10", FULL_USER)
    subgroups = await service.product_level(
        "subgroup", "LOANS", "2025-09", "2025-10", FULL_USER)

    assert {row["cells"]["amount"] for row in groups["rows"]} == {999999.0}
    assert groups["total"]["cells"]["amount"] == 1999998.0
    assert subgroups["total"]["cells"]["amount"] == 45000.0
    assert groups["total"]["cells"]["amount"] != subgroups["total"]["cells"]["amount"]


async def test_product_subgroups_and_products_are_lazy(service: ReportService) -> None:
    subgroups = await service.product_level(
        "subgroup", "LOANS", "2025-09", "2025-10", FULL_USER)
    assert subgroups["parent"] == {"code": "LOANS", "name": "Loans", "level": "group"}
    rows = {row["code"]: row for row in subgroups["rows"]}
    assert set(rows) == {"CASH_LOANS", "MORTGAGE_LOANS"}
    assert rows["CASH_LOANS"]["cells"]["amount"] == 25000.0
    assert rows["CASH_LOANS"]["child_count"] == 1
    assert subgroups["total"]["cells"]["amount"] == 45000.0

    products = await service.product_level(
        "product", "CASH_LOANS", "2025-09", "2025-10", FULL_USER)
    assert products["parent"]["name"] == "Cash loans"
    assert [row["code"] for row in products["rows"]] == ["KRED_GOT"]
    assert products["rows"][0]["cells"]["amount"] == 25000.0
    assert products["rows"][0]["has_children"] is False
    assert products["rows"][0]["subtitle"] == "Loans · Cash loans"


async def test_product_drill_respects_user_scope(service: ReportService) -> None:
    payload = await service.product_level(
        "group", None, "2025-09", "2025-10", BRANCH_USER)
    rows = {row["code"]: row for row in payload["rows"]}
    assert rows["LOANS"]["cells"]["amount"] == 0.0
    assert rows["INVESTMENTS"]["cells"]["amount"] == 5000.0
    assert payload["total"]["cells"]["amount"] == 5000.0


async def test_product_matrix_columns_and_values(service: ReportService) -> None:
    payload = await service.product_matrix_level(
        "region", None, "2025-09", "2025-10", FULL_USER)
    keys = [column["key"] for column in payload["columns"]]
    assert keys == ["code", "name", "total", "grp_loans", "grp_investments"]
    assert payload["groups"][1]["label"] == "Booked by product group"
    rows = {row["code"]: row for row in payload["rows"]}
    assert rows["RCEN"]["cells"]["total"] == 45000.0
    assert rows["RCEN"]["cells"]["grp_loans"] == 45000.0
    assert rows["RCEN"]["cells"]["grp_investments"] == 0.0
    assert rows["RNOR"]["cells"]["total"] == 5000.0
    assert rows["RNOR"]["cells"]["grp_investments"] == 5000.0
    assert payload["total"]["cells"]["total"] == 50000.0

    branches = await service.product_matrix_level(
        "branch", "RCEN", "2025-09", "2025-10", FULL_USER)
    assert [row["code"] for row in branches["rows"]] == ["DUB01"]
    advisors = await service.product_matrix_level(
        "advisor", "DUB01", "2025-09", "2025-10", FULL_USER)
    assert {row["code"] for row in advisors["rows"]} == {"P0001", "P0002"}


async def test_matrix_region_head_gets_default_expansion(
        service: ReportService) -> None:
    payload = await service.product_matrix_level(
        "region", None, "2025-09", "2025-10", REGIONAL_USER)

    assert [row["code"] for row in payload["rows"]] == ["RNOR"]
    assert payload["default_expansion"] == {
        "enabled": True,
        "level": "region",
        "codes": ["RNOR"],
        "reason": "region_scope",
    }
    # Cached payloads keep the same presentation metadata.
    cached = await service.product_matrix_level(
        "region", None, "2025-09", "2025-10", REGIONAL_USER)
    assert cached["default_expansion"]["codes"] == ["RNOR"]


async def test_product_default_expansion_is_disabled_where_it_has_no_root(
        service: ReportService) -> None:
    matrix = await service.product_matrix_level(
        "region", None, "2025-09", "2025-10", FULL_USER)
    branch = await service.product_matrix_level(
        "branch", "RNOR", "2025-09", "2025-10", REGIONAL_USER)
    product = await service.product_level(
        "group", None, "2025-09", "2025-10", REGIONAL_USER)

    assert matrix["default_expansion"]["enabled"] is False
    assert branch["default_expansion"]["enabled"] is False
    assert product["default_expansion"]["enabled"] is False


async def test_product_matrix_tree_loads_each_source_table_once() -> None:
    """Expand all must not re-aggregate the fact table for every branch."""
    repo = FakeRepository(TABLES)
    service = ReportService(repo, ttl=60)
    tree = await service.product_matrix_tree(
        "2025-09", "2025-10", FULL_USER, detail="subgroup")
    assert set(tree["levels"]) == {
        "region:RCEN", "region:RNOR", "branch:DUB01", "branch:BEL01",
    }
    assert [row["code"] for row in tree["levels"]["region:RCEN"]["rows"]] \
        == ["DUB01"]
    advisors = {row["code"]: row for row in
                tree["levels"]["branch:DUB01"]["rows"]}
    assert set(advisors) == {"P0001", "P0002"}
    assert advisors["P0001"]["cells"]["sg_loans_cash_loans"] == 25000.0
    assert tree["levels"]["branch:DUB01"]["parent"]["code"] == "DUB01"
    assert repo.load_count == 6


async def test_product_matrix_subgroup_detail_builds_three_level_header(
        service: ReportService) -> None:
    payload = await service.product_matrix_level(
        "region", None, "2025-09", "2025-10", FULL_USER, detail="subgroup")
    keys = [column["key"] for column in payload["columns"]]
    assert keys == [
        "code", "name", "total",
        "sg_loans_cash_loans", "sg_loans_mortgage_loans",
        "sg_investments_funds",
    ]
    assert payload["groups"][1]["label"] == "Booked by group and subgroup"

    header = payload["header_rows"]
    assert len(header) == 3
    assert header[0][2] == {
        "label": "Booked value (€)", "colspan": 4, "align": "left",
        "description": "Booked sales value in EUR. The header reads measure, "
                       "then product group, then subgroup.",
    }
    assert header[1][0]["label"] == "All products"
    assert header[1][0]["rowspan"] == 2
    assert [(cell["label"], cell["colspan"]) for cell in header[1][1:]] == [
        ("Loans", 2), ("Investments", 1)]
    assert all(cell["group_start"] for cell in header[1][1:])
    assert [cell["label"] for cell in header[2]] == [
        "Cash loans", "Mortgage loans", "Funds"]
    assert [cell["group_start"] for cell in header[2]] == [True, False, True]

    rows = {row["code"]: row for row in payload["rows"]}
    assert rows["RCEN"]["cells"]["total"] == 45000.0
    assert rows["RCEN"]["cells"]["sg_loans_cash_loans"] == 25000.0
    assert rows["RCEN"]["cells"]["sg_loans_mortgage_loans"] == 20000.0
    assert rows["RCEN"]["cells"]["sg_investments_funds"] == 0.0
    assert rows["RNOR"]["cells"]["total"] == 5000.0
    assert rows["RNOR"]["cells"]["sg_investments_funds"] == 5000.0
    assert payload["total"]["cells"]["sg_loans_cash_loans"] == 25000.0
    assert payload["total"]["cells"]["total"] == 50000.0


async def test_product_matrix_respects_user_scope(service: ReportService) -> None:
    payload = await service.product_matrix_level(
        "region", None, "2025-09", "2025-10", BRANCH_USER)
    assert [row["code"] for row in payload["rows"]] == ["RNOR"]
    assert payload["rows"][0]["cells"]["grp_investments"] == 5000.0
    assert payload["total"]["cells"]["total"] == 5000.0

    detailed = await service.product_matrix_level(
        "region", None, "2025-09", "2025-10", BRANCH_USER, detail="subgroup")
    assert [row["code"] for row in detailed["rows"]] == ["RNOR"]
    assert detailed["rows"][0]["cells"]["sg_investments_funds"] == 5000.0
    assert detailed["rows"][0]["cells"]["sg_loans_cash_loans"] == 0.0
    assert detailed["total"]["cells"]["total"] == 5000.0

async def test_product_tree_bulk_contains_every_level(service: ReportService) -> None:
    tree = await service.product_tree("2025-09", "2025-10", FULL_USER)
    assert tree["level"] == "tree"
    assert [row["code"] for row in tree["rows"]] == ["LOANS", "INVESTMENTS"]
    assert tree["total"]["cells"]["amount"] == 50000.0

    loans = tree["levels"]["group:LOANS"]
    assert loans["level"] == "subgroup"
    assert {row["code"] for row in loans["rows"]} == {
        "CASH_LOANS", "MORTGAGE_LOANS"}
    cash = tree["levels"]["subgroup:CASH_LOANS"]
    assert cash["level"] == "product"
    assert [row["code"] for row in cash["rows"]] == ["KRED_GOT"]
    assert cash["rows"][0]["cells"]["amount"] == 25000.0
    assert cash["rows"][0]["cells"]["share"] == 100.0
    assert cash["rows"][0]["subtitle"] == "Loans · Cash loans"

    funds = tree["levels"]["subgroup:FUNDS"]
    assert [row["code"] for row in funds["rows"]] == ["INW_FUN"]


async def test_product_tree_respects_user_scope(service: ReportService) -> None:
    tree = await service.product_tree("2025-09", "2025-10", BRANCH_USER)
    rows = {row["code"]: row for row in tree["rows"]}
    assert rows["LOANS"]["cells"]["amount"] == 0.0
    assert rows["INVESTMENTS"]["cells"]["amount"] == 5000.0
    assert tree["total"]["cells"]["amount"] == 5000.0


@pytest.mark.parametrize("view", ["product_drill", "product_matrix", "product_nested"])
@pytest.mark.parametrize("layout", ["report", "simple"])
async def test_product_export_contains_every_leaf(
        view: str, layout: str, service: ReportService) -> None:
    import os
    from pathlib import Path
    from xlspy import ExcelReader
    from app.services.export_service import ExportService

    export_service = ExportService(service)
    result = await export_service.export_product(
        view, "xlsb", "2025-09", "2025-10", FULL_USER, layout=layout)
    try:
        with ExcelReader(result.path) as reader:
            names = reader.get_sheet_names()
            rows = reader.read_all(names[0])
        assert names[-1] == "Report info"
        if layout == "report":
            assert rows[2][:4] == (["Group", "Subgroup", "Code", "Name"]
                                   if view == "product_drill"
                                   else ["Region", "Branch", "Code", "Name"])
            data = rows[3:]
        else:
            assert rows[0][:4] == (["Group", "Subgroup", "Code", "Name"]
                                   if view == "product_drill"
                                   else ["Region", "Branch", "Code", "Name"])
            data = rows[1:]
        if view == "product_drill":
            assert {row[2] for row in data} == {"KRED_GOT", "KRED_HIP", "INW_FUN"}
        else:
            assert {row[2] for row in data} == {"P0001", "P0002", "P0003"}
    finally:
        Path(result.path).unlink(missing_ok=True)

async def test_product_export_applies_flat_layout(service: ReportService) -> None:
    """Hidden columns, widths and the freeze prefix reach the workbook."""
    import base64
    import json
    import zipfile
    from pathlib import Path

    from xlspy import ExcelReader

    from app.services.export_service import ExportService, parse_flat_layout

    payload = {
        "column_order": ["name", "code", "group", "subgroup"],
        "filters": {},
        "sorts": [{"key": "amount", "dir": -1}, {"key": "name", "dir": 1}],
        "hidden_columns": ["deals"],
        "column_widths": {"name": 320},
        "freeze_count": 2,
        "freeze_columns": True,
    }
    encoded = base64.urlsafe_b64encode(
        json.dumps(payload).encode()).decode().rstrip("=")
    export_service = ExportService(service)
    result = await export_service.export_product(
        "product_drill", "xlsx", "2025-09", "2025-10", FULL_USER,
        flat_layout=parse_flat_layout(encoded))
    try:
        with ExcelReader(result.path) as reader:
            rows = reader.read_all(reader.get_sheet_names()[0])
        with zipfile.ZipFile(result.path) as archive:
            xml = archive.read("xl/worksheets/sheet1.xml").decode()
    finally:
        Path(result.path).unlink(missing_ok=True)
    header = rows[2]
    assert header[:3] == ["Name", "Code", "Group"]
    assert "Deals" not in header
    # Two frozen columns (Name, Code) after the title/subtitle rows.
    assert 'xSplit="2" ySplit="3"' in xml


    """The bulk tree must stay one pass for a 10k-product catalogue."""
    products = [
        [index, f"P{index:05d}", f"Product {index}", f"Group {index % 10}",
         f"Subgroup {index % 50}", 0]
        for index in range(1, 10_001)
    ]
    sales = [
        [index, "2025-09-01", 1, 1, index, 1, 100_000 + index, 100.0, 1.0,
         "BOOKED"]
        for index in range(1, 10_001)
    ]
    tables = dict(TABLES)
    tables["MIS_DIM_PRODUCT"] = (PRODUCT_COLS, products)
    tables["MIS_FACT_SALES"] = (SALES_COLS, sales)
    service = ReportService(FakeRepository(tables), ttl=60)
    tree = await service.product_tree("2025-09", "2025-09", FULL_USER)
    leaves = sum(
        len(payload["rows"]) for key, payload in tree["levels"].items()
        if key.startswith("subgroup:"))
    assert leaves == 10_000
    assert tree["total"]["cells"]["amount"] == sum(
        row[7] for row in sales)
