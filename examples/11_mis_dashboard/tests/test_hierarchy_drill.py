"""Unit tests for the lazy hierarchy drill and its disk-backed derived cache."""

from __future__ import annotations

import sys
from pathlib import Path
from typing import Any
from zipfile import ZipFile

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from fakes import FakeRepository  # noqa: E402
from app.core.roles import SessionUser  # noqa: E402
from app.services.export_service import ExportService  # noqa: E402
from app.services.hierarchy_drill import HierarchyKeyNotFound  # noqa: E402
from app.services.report_service import ReportService  # noqa: E402

REGION_COLS = ["region_id", "region_code", "region_name", "area_name", "seat_city"]
REGIONS = [[1, "RCEN", "Central Region", "Dublin Area", "Dublin"],
           [2, "RNOR", "Northern Region", "Border Area", "Sligo"]]
BRANCH_COLS = ["branch_id", "branch_code", "branch_name", "region_id", "city",
               "district", "open_date", "status"]
BRANCHES = [[1, "DUB01", "Branch Dublin City Centre", 1, "Dublin", "City Centre", "2012-01-01", "ACTIVE"],
            [2, "BEL01", "Branch Belfast", 2, "Belfast", "North", "2014-01-01", "ACTIVE"]]
ADVISOR_COLS = ["advisor_id", "advisor_code", "first_name", "last_name",
                "branch_id", "role", "hire_date", "status"]
ADVISORS = [[1, "P0001", "Sean", "Murphy", 1, "Client Advisor", "2015-01-01", "ACTIVE"],
            [2, "P0002", "Aoife", "Kelly", 1, "Investment Advisor", "2016-01-01", "ACTIVE"],
            [3, "P0003", "John", "Doe", 2, "Client Advisor", "2017-01-01", "ACTIVE"]]
SALES_COLS = ["sale_id", "sale_date", "branch_id", "advisor_id", "product_id",
              "channel_id", "customer_id", "amount", "commission", "sale_status"]
SALES = [
    [1, "2025-09-05", 1, 1, 1, 1, 100001, 10000.0, 80.0, "BOOKED"],
    [2, "2025-09-20", 1, 2, 1, 1, 100002, 20000.0, 160.0, "BOOKED"],
    [3, "2025-10-03", 1, 1, 1, 1, 100003, 15000.0, 120.0, "BOOKED"],
    [4, "2025-10-10", 2, 3, 1, 1, 100004, 5000.0, 40.0, "BOOKED"],
    [5, "2025-10-11", 2, 3, 1, 1, 100005, 9000.0, 70.0, "CANCELLED"],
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


async def _level(service: ReportService, level: str, parent: str | None = None,
                 user: SessionUser | None = FULL_USER) -> dict[str, Any]:
    return await service.hierarchy_level(level, parent, "2025-09", "2025-10", user)


# ---------------------------------------------------------------------------
# Aggregation and level navigation
# ---------------------------------------------------------------------------

async def test_region_level_rolls_up_sales_and_plans(service: ReportService) -> None:
    payload = await _level(service, "region")
    assert payload["level"] == "region"
    assert [row["code"] for row in payload["rows"]] == ["RCEN", "RNOR"]
    central, northern = payload["rows"]
    assert central["cells"]["amount"] == 45000.0
    assert central["cells"]["plan"] == 60000.0
    assert central["cells"]["deals"] == 3
    assert central["child_count"] == 1
    assert northern["cells"]["amount"] == 5000.0  # cancelled sale excluded
    assert payload["total"]["cells"]["amount"] == 50000.0
    assert payload["total"]["cells"]["share"] == 100.0
    assert payload["columns"][0]["key"] == "code"
    assert [group["label"] for group in payload["groups"]] == [
        "Entity", "Sales", "Activity", "Assessment"]


async def test_region_head_receives_an_optional_default_expansion(
        service: ReportService) -> None:
    payload = await _level(service, "region", user=REGIONAL_USER)

    assert [row["code"] for row in payload["rows"]] == ["RNOR"]
    assert payload["rows"][0]["id"] == 2
    assert payload["default_expansion"] == {
        "enabled": True,
        "level": "region",
        "codes": ["RNOR"],
        "reason": "region_scope",
    }
    # The policy is presentation metadata, but it must survive a cached
    # aggregation payload just like it survives the initial response.
    cached = await _level(service, "region", user=REGIONAL_USER)
    assert cached["default_expansion"]["codes"] == ["RNOR"]


async def test_default_expansion_is_disabled_for_other_roles(
        service: ReportService) -> None:
    full = await _level(service, "region", user=FULL_USER)
    branch = await _level(service, "region", user=BRANCH_USER)
    child = await _level(service, "branch", "RNOR", user=REGIONAL_USER)

    assert full["default_expansion"]["enabled"] is False
    assert branch["default_expansion"]["enabled"] is False
    assert child["default_expansion"]["enabled"] is False


async def test_branch_level_respects_parent(service: ReportService) -> None:
    payload = await _level(service, "branch", "RCEN")
    assert payload["parent"]["code"] == "RCEN"
    assert [row["code"] for row in payload["rows"]] == ["DUB01"]
    assert payload["rows"][0]["cells"]["amount"] == 45000.0
    assert payload["rows"][0]["child_count"] == 2


async def test_advisor_level_carries_quality_and_status(service: ReportService) -> None:
    payload = await _level(service, "advisor", "DUB01")
    rows = {row["code"]: row for row in payload["rows"]}
    assert set(rows) == {"P0001", "P0002"}
    assert rows["P0001"]["cells"]["amount"] == 25000.0
    assert rows["P0001"]["cells"]["quality"] == 90.0
    assert rows["P0001"]["cells"]["rating"] == 5.0
    assert rows["P0001"]["cells"]["attainment"] == 125.0
    assert rows["P0001"]["cells"]["status"] == "good"
    assert rows["P0002"]["cells"]["status"] == "critical"
    assert rows["P0001"]["child_count"] == 0
    assert rows["P0001"]["has_children"] is False


async def test_flat_returns_only_leaf_rows(service: ReportService) -> None:
    payload = await service.hierarchy_flat(
        "2025-09", "2025-10", FULL_USER)
    assert payload["level"] == "flat"
    rows = {row["code"]: row for row in payload["rows"]}
    assert set(rows) == {"P0001", "P0002", "P0003"}
    assert all(row["has_children"] is False for row in payload["rows"])
    assert all(row["level"] == "advisor" for row in payload["rows"])
    assert payload["columns"][0]["key"] == "code"
    assert payload["rows"][0]["cells"]["amount"] == 25000.0
    # The export path is converted back to the UI status key, not a label.
    assert payload["rows"][0]["cells"]["status"] == "good"
    assert payload["rows"][0]["path"] == (
        "Central Region Branch Dublin City Centre")
    assert payload["total"]["cells"]["amount"] == 50000.0
    assert payload["period"]["from"] == "2025-09"


async def test_flat_respects_user_scope(service: ReportService) -> None:
    payload = await service.hierarchy_flat(
        "2025-09", "2025-10", BRANCH_USER)
    rows = {row["code"]: row for row in payload["rows"]}
    assert set(rows) == {"P0003"}
    assert payload["total"]["cells"]["amount"] == 5000.0


async def test_unknown_parent_and_invalid_level(service: ReportService) -> None:
    with pytest.raises(HierarchyKeyNotFound):
        await _level(service, "branch", "NOPE")
    with pytest.raises(ValueError):
        await _level(service, "product")


async def test_tree_payload_contains_all_levels_in_one_read() -> None:
    """Expand all must not issue one aggregation request per branch."""
    repo = FakeRepository(TABLES)
    service = ReportService(repo, ttl=60)
    payload = await service.hierarchy_tree("2025-09", "2025-10", FULL_USER)
    assert set(payload["levels"]) == {
        "region:RCEN", "region:RNOR", "branch:DUB01", "branch:BEL01"}
    assert [row["code"] for row in payload["levels"]["branch:DUB01"]["rows"]] \
        == ["P0001", "P0002"]
    assert payload["levels"]["branch:DUB01"]["rows"][0]["cells"]["amount"] \
        == 25000.0
    assert repo.load_count == 5


async def test_export_reads_each_source_table_once() -> None:
    """A full export must not rescan the fact tables once per branch.

    The previous implementation called build_level() for every region and
    branch (48 times for the demo data), copying and filtering all 190k sales
    rows on each call. The one-pass context reads each source exactly once.
    """
    repo = FakeRepository(TABLES)
    service = ReportService(repo, ttl=60)
    payload = await service.hierarchy_export("2025-09", "2025-10", FULL_USER)
    assert len(payload["rows"]) == 8  # total + 2 regions + 2 branches + 3 advisors
    assert repo.load_count == 5


# ---------------------------------------------------------------------------
# Role scoping
# ---------------------------------------------------------------------------

async def test_branch_scoped_user_only_sees_own_branch(service: ReportService) -> None:
    regions = await _level(service, "region", user=BRANCH_USER)
    assert [row["code"] for row in regions["rows"]] == ["RNOR"]
    branches = await _level(service, "branch", "RNOR", BRANCH_USER)
    assert [row["code"] for row in branches["rows"]] == ["BEL01"]
    with pytest.raises(HierarchyKeyNotFound):
        await _level(service, "branch", "RCEN", BRANCH_USER)


# ---------------------------------------------------------------------------
# Derived diskcache
# ---------------------------------------------------------------------------

async def test_disk_cache_serves_new_service_without_reloading(tmp_path: Path) -> None:
    service = ReportService(FakeRepository(TABLES), ttl=60,
                            derived_disk_path=tmp_path / "derived")
    await _level(service, "region")
    service.close()

    repo = FakeRepository(TABLES)
    warm = ReportService(repo, ttl=60, derived_disk_path=tmp_path / "derived")
    payload = await _level(warm, "region")
    warm.close()
    assert payload["rows"][0]["cells"]["amount"] == 45000.0
    assert repo.load_count == 0  # not a single get_table() on the warm path


async def test_disk_cache_is_scope_specific(tmp_path: Path) -> None:
    service = ReportService(FakeRepository(TABLES), ttl=60,
                            derived_disk_path=tmp_path / "derived")
    full = await _level(service, "region", user=FULL_USER)
    scoped = await _level(service, "region", user=BRANCH_USER)
    service.close()
    assert len(full["rows"]) == 2
    assert len(scoped["rows"]) == 1


async def test_xlsb_report_export_contains_all_levels() -> None:
    from xlspy import ExcelReader

    export_service = ExportService(ReportService(FakeRepository(TABLES), ttl=60))
    result = await export_service.export_hierarchy(
        "xlsb", "2025-09", "2025-10", FULL_USER)
    try:
        with ExcelReader(result.path) as reader:
            sheets = reader.get_sheet_names()
            rows = reader.read_all(sheets[0])
            flat_rows = reader.read_all("Flat")
        assert result.filename == "hierarchy_2025-09_2025-10_report.xlsb"
        assert sheets[:2] == ["Hierarchy", "Flat"]
        assert sheets[-1] == "Report info"
        assert rows[0][0] == "Hierarchy — region / branch / advisor"
        assert rows[2][:4] == ["ENTITY", "", "", ""]
        assert rows[3][:4] == ["Level", "Code", "Name", "Detail"]
        data = rows[4:]
        levels = [row[0] for row in data]
        assert levels.count("Region") == 2
        assert levels.count("Branch") == 2
        assert levels.count("Advisor") == 3
        advisor_rows = [row for row in data if row[0] == "Advisor"]
        assert {row[1] for row in advisor_rows} == {"P0001", "P0002", "P0003"}
        assert advisor_rows[0][4] == 25000.0
        assert advisor_rows[0][-1] in {"On plan", "Watch", "Below plan", "—"}
        # The Flat sheet holds leaves only: no Level/Detail and no total row.
        assert flat_rows[0][:4] == ["Code", "Name", "Booked", "Plan"]
        assert len(flat_rows) == 4
        assert {row[0] for row in flat_rows[1:]} == {"P0001", "P0002", "P0003"}
        assert all(row[0] != "Total" for row in flat_rows)
        assert flat_rows[1][2] == 25000.0
    finally:
        Path(result.path).unlink()


async def test_flat_layout_mirrors_order_filters_and_freeze_in_export() -> None:
    """The Flat sheet must follow the browser layout, not just the period."""
    import base64
    import json
    from xlspy import ExcelReader
    from app.services.export_service import parse_flat_layout

    payload = {
        # The browser sends only the columns it shows; Level/Detail are hidden
        # there and the server keeps them in their original slots.
        "column_order": ["name", "amount", "code", "plan", "attainment",
                         "mom", "deals", "avg_ticket", "share", "commission",
                         "quality", "rating", "status"],
        "filters": {"name": "Sean"},
        "sort": {"key": "amount", "dir": -1},
        "freeze_columns": False,
        # Hidden columns disappear from the Flat sheet; widths become Excel
        # column widths scaled from the browser pixels.
        "hidden_columns": ["quality"],
        "column_widths": {"name": 320},
    }
    encoded = base64.urlsafe_b64encode(
        json.dumps(payload).encode()).decode().rstrip("=")
    export_service = ExportService(ReportService(FakeRepository(TABLES), ttl=60))
    # xlsx so the worksheet XML can be inspected for the freeze pane; the
    # workbook code path is shared with xlsb.
    result = await export_service.export_hierarchy(
        "xlsx", "2025-09", "2025-10", FULL_USER,
        flat_layout=parse_flat_layout(encoded))
    try:
        with ExcelReader(result.path) as reader:
            flat_rows = reader.read_all("Flat")
        with ZipFile(result.path) as archive:
            xml = archive.read("xl/worksheets/sheet2.xml").decode()
    finally:
        Path(result.path).unlink()
    assert flat_rows[0][:3] == ["Name", "Booked", "Code"]
    assert "Quality" not in flat_rows[0]
    assert [row[0] for row in flat_rows[1:]] == ["Sean Murphy"]
    # Freeze off: the Flat sheet keeps only the header row frozen.
    assert 'ySplit="1" topLeftCell="A2"' in xml
    assert 'xSplit="2"' not in xml


async def test_xlsb_simple_export_is_a_flat_filterable_table() -> None:
    from xlspy import ExcelReader

    export_service = ExportService(ReportService(FakeRepository(TABLES), ttl=60))
    result = await export_service.export_hierarchy(
        "xlsb", "2025-09", "2025-10", FULL_USER, layout="simple")
    try:
        with ExcelReader(result.path) as reader:
            sheets = reader.get_sheet_names()
            rows = reader.read_all(sheets[0])
        assert result.filename == "hierarchy_2025-09_2025-10_simple.xlsb"
        assert sheets[:2] == ["Hierarchy", "Flat"]
        assert rows[0][:4] == ["Level", "Code", "Name", "Detail"]
        assert [row[0] for row in rows[1:]].count("Advisor") == 3
        assert rows[1][0] == "Total"
    finally:
        Path(result.path).unlink()


def _sheet_xml(path: str) -> str:
    import zipfile

    with zipfile.ZipFile(path) as archive:
        return archive.read("xl/worksheets/sheet1.xml").decode()


async def test_report_layout_has_stacked_header_and_frozen_identity() -> None:
    export_service = ExportService(ReportService(FakeRepository(TABLES), ttl=60))
    result = await export_service.export_hierarchy(
        "xlsx", "2025-09", "2025-10", FULL_USER)
    try:
        xml = _sheet_xml(result.path)
    finally:
        Path(result.path).unlink()
    assert '<mergeCell ref="A1:O1"/>' in xml
    assert '<mergeCell ref="A3:D3"/>' in xml
    assert '<mergeCell ref="E3:H3"/>' in xml
    assert '<autoFilter ref="A4:O' in xml
    assert 'xSplit="4" ySplit="4" topLeftCell="E5"' in xml
    assert 'state="frozen"' in xml
    assert 'showGridLines="0"' in xml


async def test_simple_layout_has_filter_and_autosized_columns() -> None:
    export_service = ExportService(ReportService(FakeRepository(TABLES), ttl=60))
    result = await export_service.export_hierarchy(
        "xlsx", "2025-09", "2025-10", FULL_USER, layout="simple")
    try:
        xml = _sheet_xml(result.path)
    finally:
        Path(result.path).unlink()
    assert "<mergeCell" not in xml
    assert '<autoFilter ref="A1:O' in xml
    assert 'ySplit="1" topLeftCell="A2"' in xml
    assert 'state="frozen"' in xml
    assert 'bestFit="1"' in xml


async def test_clear_cache_empties_disk(tmp_path: Path) -> None:
    service = ReportService(FakeRepository(TABLES), ttl=60,
                            derived_disk_path=tmp_path / "derived")
    await _level(service, "region")
    assert service.cache_info()["derived_disk_entries"] == 1
    await service.clear_cache()
    assert service.cache_info()["derived_disk_entries"] == 0
    service.close()
