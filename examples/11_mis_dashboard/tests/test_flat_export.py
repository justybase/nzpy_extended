"""Unit tests for the browser → export Flat layout contract."""

from __future__ import annotations

import base64
import json
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from app.services.export_service import (  # noqa: E402
    apply_flat_layout,
    parse_flat_layout,
)

COLUMNS = [
    {"key": "group", "label": "Group", "fmt": "str"},
    {"key": "code", "label": "Code", "fmt": "str"},
    {"key": "name", "label": "Name", "fmt": "str"},
    {"key": "amount", "label": "Booked", "fmt": "eur"},
    {"key": "status", "label": "Status", "fmt": "status"},
]
ROWS = [
    ["Loans", "A1", "Cash loan", 100.0, "On plan"],
    ["Loans", "A2", "Mortgage loan", 250.0, "Watch"],
    ["Investments", "B1", "Fund", 50.0, "Below plan"],
]


def encode(payload: dict[str, object]) -> str:
    return base64.urlsafe_b64encode(
        json.dumps(payload).encode()).decode().rstrip("=")


def test_malformed_layout_is_ignored() -> None:
    assert parse_flat_layout(None) is None
    assert parse_flat_layout("") is None
    assert parse_flat_layout("not-base64!!") is None
    assert parse_flat_layout(encode(["not", "a", "dict"])) is None


def test_layout_validation_caps_lengths_and_control_characters() -> None:
    layout = parse_flat_layout(encode({
        "column_order": ["name"] * 300,
        "filters": {"name": "x" * 300, "bad\x00": "x"},
        "sort": {"key": "amount", "dir": 0},
        "freeze_columns": "no",
    }))
    assert layout is not None
    assert layout.column_order == []
    assert layout.filters == {}
    assert layout.sort is None
    assert layout.freeze_columns is True


def test_layout_reorders_only_known_columns_and_keeps_context() -> None:
    layout = parse_flat_layout(encode({
        "column_order": ["name", "amount", "code", "unknown"],
        "filters": {},
        "sort": None,
        "freeze_columns": True,
    }))
    columns, rows = apply_flat_layout(COLUMNS, ROWS, layout)
    # Group (never mentioned by the Flat sheet) keeps its slot; the rest follow
    # the browser order: Group, Name, Booked, Code, Status.
    assert [column["key"] for column in columns] == [
        "group", "name", "amount", "code", "status"]
    assert rows[0] == ["Loans", "Cash loan", 100.0, "A1", "On plan"]


def test_layout_filters_value_lists_and_search() -> None:
    layout = parse_flat_layout(encode({
        "column_order": ["code", "name", "amount", "group", "status"],
        "filters": {"status": json.dumps({
            "values": ["On plan", "Watch"], "blanks": False})},
        "sort": {"key": "amount", "dir": -1},
        "freeze_columns": True,
    }), search="loan")
    columns, rows = apply_flat_layout(COLUMNS, ROWS, layout)
    assert [column["key"] for column in columns] == [
        "code", "name", "amount", "group", "status"]
    assert [row[1] for row in rows] == ["Mortgage loan", "Cash loan"]
    assert rows[0][2] == 250.0


def test_layout_date_comparison_and_range() -> None:
    columns = [{"key": "date", "label": "Date", "fmt": "date"}]
    rows = [["2025-09-01"], ["2025-10-15"], ["2026-01-02"]]
    after = parse_flat_layout(encode({
        "column_order": ["date"], "filters": {"date": ">=2025-10-01"},
        "sort": None, "freeze_columns": True,
    }))
    _, filtered = apply_flat_layout(columns, rows, after)
    assert filtered == [["2025-10-15"], ["2026-01-02"]]

    span = parse_flat_layout(encode({
        "column_order": ["date"], "filters": {"date": "2025-09..2025-12"},
        "sort": None, "freeze_columns": True,
    }))
    _, ranged = apply_flat_layout(columns, rows, span)
    assert ranged == [["2025-09-01"], ["2025-10-15"]]


def test_layout_numeric_comparison_and_exact_text() -> None:
    columns = [
        {"key": "name", "label": "Name", "fmt": "str"},
        {"key": "amount", "label": "Booked", "fmt": "eur"},
    ]
    rows = [["Cash loan", 100.0], ["Mortgage loan", 250.0]]
    layout = parse_flat_layout(encode({
        "column_order": ["name", "amount"],
        "filters": {"amount": ">150", "name": "=mortgage loan"},
        "sort": None, "freeze_columns": True,
    }))
    _, filtered = apply_flat_layout(columns, rows, layout)
    assert filtered == [["Mortgage loan", 250.0]]


def test_layout_newline_values_are_an_or_filter() -> None:
    columns = [{"key": "status", "label": "Status", "fmt": "status"}]
    rows = [["On plan"], ["Watch"], ["Below plan"]]
    layout = parse_flat_layout(encode({
        "column_order": ["status"],
        "filters": {"status": "On plan\nWatch"},
        "sort": None, "freeze_columns": True,
    }))
    _, filtered = apply_flat_layout(columns, rows, layout)
    assert filtered == [["On plan"], ["Watch"]]


def test_layout_begins_and_ends_with_match_both_engines() -> None:
    columns = [{"key": "name", "label": "Name", "fmt": "str"}]
    rows = [["Cash loan"], ["Mortgage loan"], ["Loan fee"]]
    begins = parse_flat_layout(encode({
        "column_order": ["name"], "filters": {"name": "loan*"},
        "sort": None, "freeze_columns": True,
    }))
    _, filtered = apply_flat_layout(columns, rows, begins)
    assert filtered == [["Loan fee"]]

    ends = parse_flat_layout(encode({
        "column_order": ["name"], "filters": {"name": "*loan"},
        "sort": None, "freeze_columns": True,
    }))
    _, tail = apply_flat_layout(columns, rows, ends)
    assert tail == [["Cash loan"], ["Mortgage loan"]]


def test_layout_multi_sort_is_stable_across_keys() -> None:
    columns = [
        {"key": "group", "label": "Group", "fmt": "str"},
        {"key": "amount", "label": "Booked", "fmt": "eur"},
        {"key": "name", "label": "Name", "fmt": "str"},
    ]
    rows = [
        ["Loans", 100.0, "B"],
        ["Loans", 250.0, "A"],
        ["Loans", 100.0, "A"],
        ["Investments", 50.0, "C"],
    ]
    layout = parse_flat_layout(encode({
        "column_order": ["group", "amount", "name"],
        "filters": {},
        "sorts": [
            {"key": "group", "dir": 1},
            {"key": "amount", "dir": -1},
            {"key": "name", "dir": 1},
        ],
        "freeze_columns": True,
    }))
    _, sorted_rows = apply_flat_layout(columns, rows, layout)
    assert [(row[0], row[1], row[2]) for row in sorted_rows] == [
        ("Investments", 50.0, "C"),
        ("Loans", 250.0, "A"),
        ("Loans", 100.0, "A"),
        ("Loans", 100.0, "B"),
    ]


def test_multi_sort_keeps_nulls_last_in_both_directions() -> None:
    """`flatSortRows` returns before applying `direction` for a null value.

    An empty string is a real value in the browser (it compares as ""), so it
    is not part of the blank bucket; only a null/undefined cell is.
    """
    columns = [
        {"key": "group", "label": "Group", "fmt": "str"},
        {"key": "name", "label": "Name", "fmt": "str"},
    ]
    rows = [
        ["B", "Zulu"],
        ["A", None],
        ["B", "Alpha"],
        ["", "Mike"],
    ]
    for direction in (1, -1):
        layout = parse_flat_layout(encode({
            "column_order": ["group", "name"],
            "filters": {},
            "sorts": [
                {"key": "group", "dir": direction},
                {"key": "name", "dir": direction},
            ],
            "freeze_columns": True,
        }))
        assert layout is not None
        _, sorted_rows = apply_flat_layout(columns, rows, layout)
        # A null name always trails its group, whichever way the sort runs.
        assert [row[1] for row in sorted_rows if row[0] == "A"] == [None]
        assert [row[1] for row in sorted_rows if row[0] == "B"] == (
            ["Alpha", "Zulu"] if direction == 1 else ["Zulu", "Alpha"])
        # The empty-string group is ordered as a value, not as a blank.
        assert [row[0] for row in sorted_rows] == (
            ["", "A", "B", "B"] if direction == 1 else ["B", "B", "A", ""])


def test_text_sort_matches_polish_collation() -> None:
    """`localeCompare('pl-PL')` orders base letters first, accents after."""
    columns = [{"key": "name", "label": "Name", "fmt": "str"}]
    names = ["Łódź", "Lublin", "lama", "Łukasz", "Zebra", "Źle", "Żaba",
             "Ćma", "Cma", "ąka", "aka", "Debica", "Dębica"]
    rows = [[name] for name in names]
    layout = parse_flat_layout(encode({
        "column_order": ["name"], "filters": {},
        "sorts": [{"key": "name", "dir": 1}], "freeze_columns": True,
    }))
    assert layout is not None
    _, sorted_rows = apply_flat_layout(columns, rows, layout)
    assert [row[0] for row in sorted_rows] == [
        "aka", "ąka", "Cma", "Ćma", "Debica", "Dębica", "lama", "Lublin",
        "Łódź", "Łukasz", "Zebra", "Źle", "Żaba",
    ]


def test_search_only_looks_at_identity_text() -> None:
    """The browser search box never matches a measure, so the export must not."""
    columns = [
        {"key": "code", "label": "Code", "fmt": "str"},
        {"key": "name", "label": "Name", "fmt": "str"},
        {"key": "amount", "label": "Booked", "fmt": "eur"},
    ]
    rows = [
        ["A1", "Cash loan", 300.0],
        ["A2", "Mortgage loan", 900.0],
    ]
    by_measure = parse_flat_layout(encode({
        "column_order": ["code", "name", "amount"], "filters": {},
        "sort": None, "freeze_columns": True,
    }), search="300")
    assert by_measure is not None
    _, filtered = apply_flat_layout(columns, rows, by_measure)
    assert filtered == []

    by_name = parse_flat_layout(encode({
        "column_order": ["code", "name", "amount"], "filters": {},
        "sort": None, "freeze_columns": True,
    }), search="cash")
    assert by_name is not None
    _, named = apply_flat_layout(columns, rows, by_name)
    assert named == [["A1", "Cash loan", 300.0]]


def test_search_can_match_text_that_is_not_printed() -> None:
    """The hierarchy search matches the parent path; the Flat sheet hides it."""
    columns = [
        {"key": "code", "label": "Code", "fmt": "str"},
        {"key": "name", "label": "Name", "fmt": "str"},
    ]
    rows = [["A1", "Sean Murphy"], ["A2", "Aoife Byrne"]]
    layout = parse_flat_layout(encode({
        "column_order": ["code", "name"], "filters": {},
        "sort": None, "freeze_columns": True,
    }), search="dublin")
    assert layout is not None
    _, filtered = apply_flat_layout(
        columns, rows, layout,
        extra_search=["Central Dublin Centre", "West Galway Centre"])
    assert filtered == [["A1", "Sean Murphy"]]

    # A shorter extra list must not shift the alignment.
    _, padded = apply_flat_layout(
        columns, rows, layout, extra_search=["Central Dublin Centre"])
    assert padded == [["A1", "Sean Murphy"]]


def test_progress_alias_follows_the_attainment_column() -> None:
    """The browser-only Progress gauge sorts and filters by `attainment`."""
    columns = [
        {"key": "code", "label": "Code", "fmt": "str"},
        {"key": "attainment", "label": "Attainment", "fmt": "pct"},
    ]
    rows = [["A1", 80.0], ["A2", 120.0], ["A3", 95.0]]
    layout = parse_flat_layout(encode({
        "column_order": ["code", "attainment"],
        "filters": {"progress": ">=90"},
        "sorts": [{"key": "progress", "dir": 1}],
        "freeze_columns": True,
    }))
    assert layout is not None
    _, filtered = apply_flat_layout(columns, rows, layout)
    assert filtered == [["A3", 95.0], ["A2", 120.0]]


def test_layout_hides_columns_and_carries_widths_and_freeze_count() -> None:
    layout = parse_flat_layout(encode({
        "column_order": ["name", "code", "group"],
        "filters": {},
        "sort": None,
        "hidden_columns": ["status"],
        "column_widths": {"name": 320, "amount": 90, "code": 10},
        "freeze_count": 1,
        "freeze_columns": True,
    }))
    columns, rows = apply_flat_layout(COLUMNS, ROWS, layout)
    assert [column["key"] for column in columns] == [
        "name", "code", "group", "amount"]
    # Widths are validated at the boundary: 10px is below the 40px floor.
    assert layout.column_widths == {"name": 320, "amount": 90}
    assert layout.freeze_count == 1
    assert len(rows) == len(ROWS)


def test_layout_rejects_oversized_sorts_and_bad_freeze_count() -> None:
    layout = parse_flat_layout(encode({
        "column_order": ["name"],
        "filters": {},
        "sorts": [{"key": f"k{index}", "dir": 1} for index in range(6)],
        "freeze_count": 99,
        "freeze_columns": True,
    }))
    assert layout is not None
    assert layout.sorts == []
    assert layout.freeze_count is None


def test_value_list_labels_match_their_rendered_numbers() -> None:
    """A value list stores the browser label, not the raw number.

    `pl-PL` groups thousands with a non-breaking space and uses a comma as the
    decimal marker, so the filter for "527 404 580" or "86,6%" must still keep
    the same rows in the workbook as it does on screen. `en-IE` labels
    ("527,404,580", "86.6%") must work too, because the locale is a per-user
    setting in the browser.
    """
    columns = [
        {"key": "amount", "label": "Booked", "fmt": "eur"},
        {"key": "attainment", "label": "Attainment", "fmt": "pct"},
        {"key": "quality", "label": "Quality", "fmt": "dec"},
    ]
    rows = [
        [527404580, 86.55, 99.9],
        [12345, 100.0, 0.049],
        [-0.05, 2.25, 8.965],
    ]

    def keep(column_key: str, value: str) -> list[list[object]]:
        layout = parse_flat_layout(encode({
            "column_order": [column_key],
            "filters": {column_key: json.dumps({
                "values": [value], "blanks": False})},
            "sort": None, "freeze_columns": True,
        }))
        assert layout is not None
        _, filtered = apply_flat_layout(columns, rows, layout)
        assert len(filtered) == 1, (column_key, value, filtered)
        return filtered

    assert keep("amount", "527\u00a0404\u00a0580") == [[527404580, 86.55, 99.9]]
    assert keep("amount", "527,404,580") == [[527404580, 86.55, 99.9]]
    assert keep("amount", "12\u00a0345") == [[12345, 100.0, 0.049]]
    # "-0" is how Intl prints a negative amount that rounds to zero.
    assert keep("amount", "-0") == [[-0.05, 2.25, 8.965]]
    assert keep("attainment", "86,6%") == [[527404580, 86.55, 99.9]]
    assert keep("attainment", "86.6%") == [[527404580, 86.55, 99.9]]
    assert keep("attainment", "2,3%") == [[-0.05, 2.25, 8.965]]
    assert keep("quality", "0,0") == [[12345, 100.0, 0.049]]
    assert keep("quality", "9,0") == [[-0.05, 2.25, 8.965]]


def test_status_value_list_matches_both_key_and_label() -> None:
    """The list shows the label; old layouts stored the API key."""
    columns = [{"key": "status", "label": "Status", "fmt": "status"}]
    rows = [["good"], ["warning"], ["critical"], ["neutral"], [None]]
    for value in ("critical", "Below plan"):
        layout = parse_flat_layout(encode({
            "column_order": ["status"],
            "filters": {"status": json.dumps({
                "values": [value], "blanks": False})},
            "sort": None, "freeze_columns": True,
        }))
        assert layout is not None
        _, filtered = apply_flat_layout(columns, rows, layout)
        assert filtered == [["critical"]], value

    # A typed comparison keeps its operator while the key becomes the label.
    # A null status renders as an em dash, so "!=critical" keeps it too, exactly
    # like the sheet.
    for text, expected in (("=critical", [["critical"]]),
                           ("!=critical", [["good"], ["warning"], ["neutral"],
                                           [None]])):
        layout = parse_flat_layout(encode({
            "column_order": ["status"], "filters": {"status": text},
            "sort": None, "freeze_columns": True,
        }))
        assert layout is not None
        _, filtered = apply_flat_layout(columns, rows, layout)
        assert filtered == expected, text


def test_dash_cell_matches_a_missing_value() -> None:
    """Null cells render as an em dash in the browser, so the list offers it."""
    columns = [{"key": "name", "label": "Name", "fmt": "str"}]
    rows = [["Fund"], [None]]
    layout = parse_flat_layout(encode({
        "column_order": ["name"],
        "filters": {"name": json.dumps({"values": ["—"], "blanks": False})},
        "sort": None, "freeze_columns": True,
    }))
    assert layout is not None
    _, filtered = apply_flat_layout(columns, rows, layout)
    assert filtered == [[None]]
