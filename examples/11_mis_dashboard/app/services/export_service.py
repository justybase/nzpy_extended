"""
ExportService — XLSX / XLSB generation with xlspy.

Table payloads come from ReportService (i.e. from the cache), so exports
never query Netezza either. Every workbook gets a hidden "Report info" sheet
with generation metadata.
"""

from __future__ import annotations

import asyncio
import base64
import binascii
import datetime as dt
import json
import math
import os
import re
import tempfile
import unicodedata
from dataclasses import dataclass, field
from decimal import ROUND_HALF_UP, Decimal, InvalidOperation
from functools import cmp_to_key
from typing import Any

from xlspy import (
    Alignment,
    Border,
    Font,
    PrintSettings,
    Side,
    Style,
    XlsbWriter,
    XlsxWriter,
)

from app.core.roles import SessionUser
from app.services.report_service import ReportService

MEDIA_TYPES = {
    "xlsx": "application/vnd.openxmlformats-officedocument.spreadsheetml.sheet",
    "xlsb": "application/vnd.ms-excel.sheet.binary.macroEnabled.12",
}

LAYOUTS = ("report", "simple")

# Palette of the dense drill screen (static/style.css) reused in the workbook
# so a printed/spreadsheet copy is recognisably the same report.
_INK = "#1F2A33"
_INK_SOFT = "#34424F"
_MUTED = "#5D6B78"
_GRID_LINE = "#E1E6EA"
_RULE = "#B6C0CA"
_RULE_STRONG = "#8E9DAA"
_BAND_HEAD = "#DFE5EB"
_BAND_COLUMN = "#EEF1F4"
_BAND_SUBTITLE = "#F1F4F7"
_BAND_TOTAL = "#E5EAF0"
_BAND_REGION = "#EDF1F5"
_BAND_BRANCH = "#F6F8FA"
_NEGATIVE = "#B23B45"
_STATUS_COLORS = {
    "On plan": "#1C8760",
    "Watch": "#96680F",
    "Below plan": "#BD4550",
    "—": _MUTED,
}

_THIN_GRID = Side(style="thin", color=_GRID_LINE)
_THIN_RULE = Side(style="thin", color=_RULE)
_THIN_STRONG = Side(style="thin", color=_RULE_STRONG)


def _col_letter(index: int) -> str:
    """Zero-based column index → Excel letters (0 → A, 26 → AA)."""
    letters = ""
    index += 1
    while index:
        index, remainder = divmod(index - 1, 26)
        letters = chr(65 + remainder) + letters
    return letters


@dataclass
class FlatExportLayout:
    """Validated on-screen Flat state applied to the styled workbook."""

    column_order: list[str]
    filters: dict[str, str]
    sort: dict[str, Any] | None
    freeze_columns: bool
    search: str
    sorts: list[dict[str, Any]] = field(default_factory=list)
    column_widths: dict[str, int] = field(default_factory=dict)
    hidden_columns: list[str] = field(default_factory=list)
    freeze_count: int | None = None


_MAX_FLAT_COLUMNS = 200
_MAX_FLAT_FILTERS = 50
_MAX_FILTER_TEXT = 200
_MAX_SEARCH = 200
# Newline is a legitimate separator in an Excel-style value list, so it is not
# treated as a control character here. Everything else non-printing is.
_CONTROL = re.compile(r"[\x00-\x08\x0b\x0c\x0e-\x1f\x7f]")


def parse_flat_layout(raw: str | None,
                      search: str | None = None) -> FlatExportLayout | None:
    """Decode the base64url Flat layout query parameter.

    The browser owns the sheet layout; the export endpoint only mirrors it. A
    malformed or over-large payload is ignored rather than rejected: a download
    should still work if a saved layout predates this feature.
    """
    if not raw:
        return None
    try:
        padding = "=" * (-len(raw) % 4)
        decoded = base64.urlsafe_b64decode(raw + padding)
        payload = json.loads(decoded.decode("utf-8"))
    except (ValueError, UnicodeDecodeError, binascii.Error,
            json.JSONDecodeError):
        return None
    if not isinstance(payload, dict):
        return None

    order: list[str] = []
    raw_order = payload.get("column_order")
    if isinstance(raw_order, list) and len(raw_order) <= _MAX_FLAT_COLUMNS:
        for key in raw_order:
            value = str(key or "").strip()
            if value and len(value) <= 100 and value not in order:
                order.append(value)

    filters: dict[str, str] = {}
    raw_filters = payload.get("filters")
    if isinstance(raw_filters, dict) and len(raw_filters) <= _MAX_FLAT_FILTERS:
        for key, value in raw_filters.items():
            raw_key = str(key or "").strip()
            text = str(value or "").strip()
            if (raw_key and len(raw_key) <= 100 and text
                    and len(text) <= _MAX_FILTER_TEXT
                    and not _CONTROL.search(raw_key)
                    and not _CONTROL.search(text)):
                filters[raw_key] = text

    sort = None
    raw_sort = payload.get("sort")
    if isinstance(raw_sort, dict):
        sort_key = str(raw_sort.get("key") or "").strip()
        direction = raw_sort.get("dir")
        if sort_key and len(sort_key) <= 100 and direction in (-1, 1):
            sort = {"key": sort_key, "dir": int(direction)}

    sorts: list[dict[str, Any]] = []
    raw_sorts = payload.get("sorts")
    if isinstance(raw_sorts, list) and len(raw_sorts) <= 4:
        for entry in raw_sorts:
            if not isinstance(entry, dict):
                continue
            key = str(entry.get("key") or "").strip()
            direction = entry.get("dir")
            if key and len(key) <= 100 and direction in (-1, 1):
                item = {"key": key, "dir": int(direction)}
                if item not in sorts:
                    sorts.append(item)
    if not sorts and sort is not None:
        sorts = [sort]

    widths: dict[str, int] = {}
    raw_widths = payload.get("column_widths")
    if isinstance(raw_widths, dict) and len(raw_widths) <= _MAX_FLAT_COLUMNS:
        for key, value in raw_widths.items():
            name = str(key or "").strip()
            if (name and len(name) <= 100 and isinstance(value, int)
                    and not isinstance(value, bool) and 40 <= value <= 900):
                widths[name] = value

    hidden: list[str] = []
    raw_hidden = payload.get("hidden_columns")
    if isinstance(raw_hidden, list) and len(raw_hidden) <= _MAX_FLAT_COLUMNS:
        for key in raw_hidden:
            name = str(key or "").strip()
            if name and len(name) <= 100 and name not in hidden:
                hidden.append(name)

    raw_freeze_count = payload.get("freeze_count")
    freeze_count = (raw_freeze_count if isinstance(raw_freeze_count, int)
                    and not isinstance(raw_freeze_count, bool)
                    and 0 <= raw_freeze_count <= 50 else None)

    freeze = payload.get("freeze_columns")
    clean_search = str(search or "").strip()[:_MAX_SEARCH]
    if _CONTROL.search(clean_search):
        clean_search = ""
    return FlatExportLayout(
        column_order=order,
        filters=filters,
        sort=sort,
        freeze_columns=True if not isinstance(freeze, bool) else freeze,
        search=clean_search,
        sorts=sorts,
        column_widths=widths,
        hidden_columns=hidden,
        freeze_count=freeze_count,
    )


_NUMERIC_FORMATS = frozenset({"eur", "int", "pct", "dec"})
_STATUS_LABELS = {
    "good": "On plan",
    "warning": "Watch",
    "critical": "Below plan",
    "neutral": "—",
}
_STATUS_BY_LABEL = {label.lower(): label for label in _STATUS_LABELS.values()}
# Status keys inside a free-text comparison ("=critical", "!=warning", or a
# value-list payload) are rewritten to the label the sheet shows.
_STATUS_KEY_PATTERN = re.compile(r"\b(good|warning|critical|neutral)\b",
                                 re.IGNORECASE)


def _flat_display(value: Any, fmt: str | None) -> str:
    """The value as the browser's Flat sheet shows it, minus locale grouping.

    The browser formats cells with ``Intl.NumberFormat`` (``pl-PL`` by default
    but switchable to ``en-IE``), so a saved value-list filter contains labels
    such as ``86,6%`` or ``12 345``. The server cannot know the reader's
    locale, so it renders the same number without group separators and with a
    dot decimal marker; ``_flat_filter_text`` applies the identical
    transformation to the filter itself. Status cells show their label, not
    the stored key, which is also what the workbook contains.
    """
    if value is None:
        return "—"
    if value == "":
        # Number("") is 0 in JavaScript, so an empty numeric cell renders as 0.
        return "0" if fmt in _NUMERIC_FORMATS else ""
    if isinstance(value, bool):
        return "Yes" if value else "No"
    if fmt == "status":
        return _flat_status_label(value)
    if fmt in _NUMERIC_FORMATS:
        number = _flat_number(value)
        if number is not None:
            places = 1 if fmt in ("pct", "dec") else 0
            return _flat_quantized(number, places) + ("%" if fmt == "pct" else "")
    return str(value)


def _flat_status_label(value: Any) -> str:
    text = str(value or "").strip()
    if text in _STATUS_LABELS:
        return _STATUS_LABELS[text]
    return _STATUS_BY_LABEL.get(text.lower(), text)


def _flat_number(value: Any) -> Decimal | None:
    if isinstance(value, bool):
        return None
    if isinstance(value, int):
        return Decimal(value)
    if isinstance(value, float):
        return Decimal(repr(value)) if math.isfinite(value) else None
    return _flat_label_number(str(value), None)


def _flat_label_number(text: str, fmt: str | None) -> Decimal | None:
    """Parse a displayed number back to a Decimal, whichever locale wrote it.

    A one-decimal column (``pct``/``dec``) treats a single separator as the
    decimal marker; an integer column treats it as grouping. When both appear
    the right-most one is the decimal marker, as in ``1.234,5`` or ``1,234.5``.
    """
    raw = str(text).strip().replace("\u00a0", "").replace("\u202f", "")
    raw = raw.replace(" ", "")
    if raw.endswith("%"):
        raw = raw[:-1].strip()
    if raw in ("", "-", "—"):
        return None
    if "," in raw and "." in raw:
        if raw.rfind(",") > raw.rfind("."):
            raw = raw.replace(".", "").replace(",", ".")
        else:
            raw = raw.replace(",", "")
    elif "," in raw:
        raw = raw.replace(",", "") if fmt not in ("pct", "dec") \
            else raw.replace(",", ".")
    elif "." in raw and fmt not in ("pct", "dec"):
        head, _, tail = raw.partition(".")
        if len(tail) == 3 and head.lstrip("+-").isdigit():
            raw = head + tail
    try:
        return Decimal(raw)
    except InvalidOperation:
        return None


def _flat_quantized(number: Decimal, places: int) -> str:
    try:
        rounded = number.quantize(Decimal(1).scaleb(-places),
                                  rounding=ROUND_HALF_UP)
    except InvalidOperation:
        return format(number, "f")
    # ``format`` keeps the sign of a value that rounds to zero ("-0"), which is
    # exactly what Intl.NumberFormat prints for small negative amounts.
    return format(rounded, "f")


def _flat_filter_text(query: str, column: dict[str, Any]) -> str:
    """Rewrite a browser label into the canonical form ``_flat_display`` uses."""
    fmt = column.get("fmt")
    if fmt == "status":
        return _flat_status_label(query)
    if fmt in _NUMERIC_FORMATS:
        number = _flat_label_number(query, fmt)
        if number is not None:
            places = 1 if fmt in ("pct", "dec") else 0
            return _flat_quantized(number, places) + ("%" if fmt == "pct" else "")
    return query


def _flat_matches(value: Any, column: dict[str, Any], text: str) -> bool:
    """The server twin of FlatColumnTools.matches for the active layout."""
    query = text.strip()
    if not query:
        return True
    display = _flat_display(value, column.get("fmt"))
    blank = not display.strip()
    if query.startswith("{"):
        try:
            payload = json.loads(query)
        except json.JSONDecodeError:
            payload = None
        if isinstance(payload, dict):
            values = {
                _flat_filter_text(str(item), column).lower()
                for item in payload.get("values") or []
            }
            blanks = bool(payload.get("blanks"))
            return (blanks and blank) or display.lower() in values
    if "\n" in query:
        values = {
            _flat_filter_text(item.strip(), column).lower()
            for item in query.split("\n")
        }
        return (("(blanks)" in values and blank)
                or display.lower() in values)
    if column.get("fmt") == "status":
        # The sheet paints a pill with the label ("Below plan") while older
        # layouts store the key ("critical"); both spellings must match, and a
        # comparison such as "!=critical" keeps its operator.
        query = _STATUS_KEY_PATTERN.sub(
            lambda match: _flat_status_label(match.group(0)), query)
    # A single value typed in the simple box stays a substring match, exactly
    # like the browser; only a newline list is a strict OR-set.
    fmt = column.get("fmt")
    if fmt in ("date", "datetime"):
        comparison = re.fullmatch(
            r"(>=|<=|!=|>|<|=)\s*(\d{4}-\d{2}(?:-\d{2})?)", query)
        if comparison and isinstance(value, str):
            left, right = value[:19], comparison.group(2)
            op = comparison.group(1)
            if op == ">":
                return left > right
            if op == ">=":
                return left >= right
            if op == "<":
                return left < right
            if op == "<=":
                return left <= right
            if op == "!=":
                return left != right
            return left == right
        span = re.fullmatch(
            r"(\d{4}-\d{2}(?:-\d{2})?)\.\.(\d{4}-\d{2}(?:-\d{2})?)",
            query)
        if span and isinstance(value, str):
            return span.group(1) <= value[:19] <= span.group(2)
    numeric_range = re.fullmatch(
        r"(-?[\d.,\s]+)\.\.(-?[\d.,\s]+)", query)
    if numeric_range and isinstance(value, (int, float)) and not isinstance(
            value, bool):
        try:
            low = float(
                numeric_range.group(1).replace(" ", "").replace(",", "."))
            high = float(
                numeric_range.group(2).replace(" ", "").replace(",", "."))
        except ValueError:
            low = high = None
        if low is not None and high is not None:
            return min(low, high) <= value <= max(low, high)
    comparison = re.fullmatch(r"(>=|<=|!=|>|<|=)\s*(-?[\d.,\s]+)", query)
    if comparison and isinstance(value, (int, float)) and not isinstance(
            value, bool):
        try:
            target = float(
                comparison.group(2).replace(" ", "").replace(",", "."))
        except ValueError:
            return True
        op = comparison.group(1)
        if op == ">":
            return value > target
        if op == ">=":
            return value >= target
        if op == "<":
            return value < target
        if op == "<=":
            return value <= target
        if op == "!=":
            return value != target
        return value == target
    # Everything below is a text comparison against the rendered cell, so the
    # query is normalised the same way the cell was (one locale-neutral form).
    query = _flat_filter_text(query, column)
    lower = display.lower()
    if query.startswith("="):
        return lower == query[1:].strip().lower()
    if query.startswith("!="):
        return lower != query[2:].strip().lower()
    # Excel "Begins with" / "Ends with" are stored as "text*" and "*text";
    # the browser writes the same shape, so both engines agree.
    if len(query) > 1 and query.endswith("*") and not query.endswith("**"):
        return lower.startswith(query[:-1].lower())
    if len(query) > 1 and query.startswith("*") and not query.startswith("**"):
        return lower.endswith(query[1:].lower())
    return query.lower() in lower


def _flat_sort_text(value: Any) -> str:
    """Approximate ``String.prototype.localeCompare`` in Polish for the export.

    The workbook must keep the on-screen order, and ``localeCompare`` orders by
    base letter first and only then by diacritic (``lama``, ``Lublin``,
    ``Łódź``, ``Łukasz``). A raw code-point comparison would put every accented
    name after ``z`` and a plain accent fold would put ``Łódź`` before
    ``Lublin``. Each character therefore becomes a base letter plus an accent
    rank digit, which reproduces the Polish alphabet order.
    """
    text = str(value).casefold().translate(_FLAT_SORT_FOLD)
    return "".join(_flat_sort_token(char) for char in text)


# Polish letters sort after their base letter (a, ą, b, c, ć, ... l, ł, ...).
_FLAT_SORT_RANK = {
    "a": "a0", "ą": "a1",
    "c": "c0", "ć": "c1",
    "e": "e0", "ę": "e1",
    "l": "l0", "ł": "l1",
    "n": "n0", "ń": "n1",
    "o": "o0", "ó": "o1",
    "s": "s0", "ś": "s1",
    "z": "z0", "ź": "z1", "ż": "z2",
}
# Letters that carry no canonical decomposition in Unicode.
_FLAT_SORT_FOLD = str.maketrans({
    "ø": "o", "đ": "d", "ð": "d", "ħ": "h", "ı": "i",
    "œ": "oe", "æ": "ae", "þ": "th", "ß": "ss",
})


def _flat_sort_token(char: str) -> str:
    ranked = _FLAT_SORT_RANK.get(char)
    if ranked:
        return ranked
    decomposed = unicodedata.normalize("NFKD", char)
    base = "".join(
        item for item in decomposed if not unicodedata.combining(item))
    return (base or char) + "0"


def _flat_sort_compare(left: Any, right: Any, direction: int) -> int:
    """One sort key, mirroring ``flatSortRows`` in grid-mechanics.js.

    Blanks sort last in both directions (the browser returns before applying
    the direction), numbers compare numerically and everything else compares
    as text, so the workbook keeps the on-screen order exactly. Only ``None``
    is blank: an empty string is a real value in the browser too.
    """
    left_blank = left is None
    right_blank = right is None
    if left_blank or right_blank:
        if left_blank and right_blank:
            return 0
        return 1 if left_blank else -1
    if (isinstance(left, (int, float)) and not isinstance(left, bool)
            and isinstance(right, (int, float)) and not isinstance(right, bool)):
        delta = float(left) - float(right)
        if delta == 0:
            return 0
        return (1 if delta > 0 else -1) * direction
    left_text, right_text = _flat_sort_text(left), _flat_sort_text(right)
    if left_text == right_text:
        return 0
    return (1 if left_text > right_text else -1) * direction


def _flat_sort(rows: list[list[Any]], sorts: list[dict[str, Any]]) -> list[
        list[Any]]:
    """Stable multi-key sort: apply the least significant key first.

    Each entry is ``{"position": int, "dir": 1 | -1}``; the caller resolves
    column keys (including browser-only aliases) to positions first.
    """
    for entry in reversed(sorts):
        position = int(entry["position"])
        direction = 1 if int(entry["dir"]) == 1 else -1
        rows.sort(key=cmp_to_key(
            lambda left, right, p=position, d=direction:
            _flat_sort_compare(left[p], right[p], d)))
    return rows


def _flat_search(row: list[Any], columns: list[dict[str, Any]],
                 needle: str) -> bool:
    """Search the same text the browser's search box looks at.

    The sheet's search only walks identity text (name, code, path); the
    workbook must not match a measure, or a query such as "300" would export
    rows the screen hides. Blank cells are skipped, as in the browser.
    """
    for value, column in zip(row, columns):
        key = str(column.get("key"))
        # "level" is an export-only helper that the browser search never sees.
        if column.get("fmt") != "str" or key == "level" or value is None:
            continue
        if needle in str(value).lower():
            return True
    return False


_FLAT_COLUMN_ALIASES = {
    # The Progress gauge is a browser-only presentation column that reuses the
    # attainment value; its filters and sorts must follow the real column.
    "progress": "attainment",
}


def _flat_position(position_of: dict[str, int],
                   key: str) -> int | None:
    position = position_of.get(key)
    if position is None:
        position = position_of.get(_FLAT_COLUMN_ALIASES.get(key, ""))
    return position


def apply_flat_layout(columns: list[dict[str, Any]],
                      rows: list[list[Any]],
                      layout: FlatExportLayout,
                      *,
                      extra_search: list[str] | None = None) -> tuple[
                          list[dict[str, Any]], list[list[Any]]]:
    """Reorder/filter/sort the leaf table exactly as the Flat sheet shows it.

    ``extra_search`` carries text that the browser search matches but the
    workbook does not print (the hierarchy's parent path, for example). It is
    aligned with ``rows`` and only participates in the search filter.
    """
    by_key = {str(column.get("key")): index
              for index, column in enumerate(columns)}
    column_keys = set(layout.column_order)
    movable = [index for index in range(len(columns))
               if str(columns[index].get("key")) in column_keys
               and str(columns[index].get("key")) not in layout.hidden_columns]
    fixed = [index for index in range(len(columns))
             if index not in movable
             and str(columns[index].get("key")) not in layout.hidden_columns]
    movable_order: list[int] = []
    for key in layout.column_order:
        index = by_key.get(key)
        if index is not None and index in movable and index not in movable_order:
            movable_order.append(index)
    movable_order.extend(index for index in movable
                         if index not in movable_order)
    # Columns the browser did not mention stay pinned in their original slots
    # (the export prepends Group/Subgroup context shown inline on screen).
    slots: list[int | None] = [None] * len(columns)
    for index in fixed:
        slots[index] = index
    pending = iter(movable_order)
    for slot in range(len(slots)):
        if slots[slot] is None:
            slots[slot] = next(pending, None)
    order = [index for index in slots if index is not None]
    selected_columns = [columns[index] for index in order]
    selected_rows = [[row[index] if index < len(row) else None
                      for index in order] for row in rows]
    # Keep a parallel list through filtering so `extra_search` stays aligned.
    selected_extra = list(extra_search or [])[:len(rows)]
    selected_extra += [""] * (len(rows) - len(selected_extra))
    position_of = {str(column.get("key")): position
                   for position, column in enumerate(selected_columns)}

    for key, text in layout.filters.items():
        position = _flat_position(position_of, key)
        if position is None:
            continue
        column = selected_columns[position]
        kept = [(row, extra) for row, extra in zip(selected_rows, selected_extra)
                if _flat_matches(row[position], column, text)]
        selected_rows = [row for row, _ in kept]
        selected_extra = [extra for _, extra in kept]
    if layout.search:
        needle = layout.search.lower()
        kept = [(row, extra) for row, extra in zip(selected_rows, selected_extra)
                if _flat_search(row, selected_columns, needle)
                or (extra and needle in extra.lower())]
        selected_rows = [row for row, _ in kept]

    sorts: list[dict[str, Any]] = []
    for entry in layout.sorts:
        position = _flat_position(position_of, str(entry.get("key")))
        if position is None:
            continue
        sorts.append({
            "position": position,
            "dir": 1 if int(entry.get("dir") or -1) == 1 else -1,
        })
    if sorts:
        selected_rows = _flat_sort(selected_rows, sorts)
    return selected_columns, selected_rows


def _freeze_count(layout: FlatExportLayout,
                  columns: list[dict[str, Any]]) -> int:
    """How many leading columns the browser froze, clamped to the sheet."""
    if layout.freeze_count is not None:
        return max(0, min(int(layout.freeze_count), len(columns)))
    return 2 if layout.freeze_columns and len(columns) >= 2 else 0


@dataclass
class ExportResult:
    path: str
    filename: str
    media_type: str


class ExportService:
    def __init__(self, report_service: ReportService) -> None:
        self._report_service = report_service

    # -- report tables ------------------------------------------------------

    async def _report_table(self, report_id: str, kind: str, from_: str | None,
                            to: str | None, dim: str | None,
                            user: SessionUser | None = None,
                            as_of: str | None = None,
                            attribution: str = "historical") -> dict[str, Any]:
        """Payload table prepared for Excel (internal 'ym' key column dropped)."""
        payload = await self._report_service.build(report_id, from_, to, dim, user,
                                                   as_of, attribution)
        table_def = payload.get(kind)
        # 'None' or empty columns mark a table that is not part of this report
        # (e.g. overview has no analytic); a real table keeps its columns even
        # when the period contains no data.
        if table_def is None or not table_def["columns"]:
            raise ValueError(
                f"Report '{report_id}' has no {kind} table"
                f" (dimensions: {payload.get('dims') or '-'})"
            )
        columns = table_def["columns"]
        rows = table_def["rows"]
        if columns and columns[0].get("key") == "ym":
            columns = columns[1:]
            rows = [row[1:] for row in rows]
        return {
            "title": payload["title"],
            "kind": "Synthetic" if kind == "synthetic" else "Analytic",
            "dim": payload.get("dim"),
            "columns": columns,
            "rows": rows,
            "period": payload["period"],
            "reporting_context": payload.get("reporting_context", {}),
        }

    async def export_report(self, report_id: str, kind: str, fmt: str,
                            from_: str | None, to: str | None,
                            dim: str | None,
                            user: SessionUser | None = None,
                            as_of: str | None = None,
                            attribution: str = "historical",
                            *, layout: str = "simple") -> ExportResult:
        if kind not in ("synthetic", "analytic"):
            raise ValueError("kind must be 'synthetic' or 'analytic'")
        if fmt not in MEDIA_TYPES:
            raise ValueError("fmt must be 'xlsx' or 'xlsb'")
        if layout not in LAYOUTS:
            raise ValueError("layout must be 'report' or 'simple'")

        export = await self._report_table(report_id, kind, from_, to, dim, user,
                                          as_of, attribution)
        period = export["period"]
        sheet_name = self._safe_sheet_name(f"{export['kind']} - {export['title']}")
        if export["dim"] and kind == "analytic":
            sheet_name += f" by {self._safe_sheet_name(export['dim'])}"
        sheet_name = sheet_name[:31]

        meta_lines: list[list[Any]] = [
            ["Report", report_id],
            ["Title", export["title"]],
            ["Kind", export["kind"]],
            ["Dimension", export["dim"] or "-"],
            ["Period from", period["from"]],
            ["Period to", period["to"]],
            ["Rows", len(export["rows"])],
            ["Generated", dt.datetime.now().isoformat(timespec="seconds")],
            ["Data source", "cached ordinary MIS_* tables (ETL-versioned)"],
        ]
        context = export["reporting_context"]
        if context:
            meta_lines[6:6] = [
                ["As of", context.get("as_of")],
                ["Data through", context.get("data_through")],
                ["Load ID", context.get("load_id")],
                ["Attribution", context.get("attribution")],
                ["Reconciled", context.get("complete")],
            ]
        if layout == "report":
            path = await self.write_table_workbook_async(
                fmt, sheet_name, export["columns"], export["rows"], meta_lines,
                layout=layout,
                title=f"{export['kind']} — {export['title']}",
                subtitle=self._table_subtitle(
                    period, len(export["rows"]), context, export["dim"]),
                freeze_columns=2,
            )
        else:
            path = await self.write_workbook_async(
                fmt, sheet_name, export["columns"], export["rows"], meta_lines
            )
        suffix = "" if layout == "simple" else f"_{layout}"
        filename = (f"{report_id}_{kind}_{period['from']}_{period['to']}"
                    f"{suffix}.{fmt}")
        if export["dim"]:
            filename = (f"{report_id}_{kind}_{export['dim']}_{period['from']}"
                        f"_{period['to']}{suffix}.{fmt}")
        return ExportResult(path=path, filename=filename, media_type=MEDIA_TYPES[fmt])

    # -- drill tables -------------------------------------------------------

    async def export_drill(self, report_id: str, target: str, key: str, fmt: str,
                           from_: str | None, to: str | None,
                           user: SessionUser | None = None,
                           as_of: str | None = None,
                           attribution: str = "historical",
                           *, layout: str = "simple") -> ExportResult:
        if fmt not in MEDIA_TYPES:
            raise ValueError("fmt must be 'xlsx' or 'xlsb'")
        if layout not in LAYOUTS:
            raise ValueError("layout must be 'report' or 'simple'")
        payload = await self._report_service.drill(report_id, target, key,
                                                   from_, to, user, as_of, attribution)
        period = payload["period"]
        sheet_name = self._safe_sheet_name(f"Drill - {payload['title']}")[:31]
        meta_lines: list[list[Any]] = [
            ["Report", report_id],
            ["Drill target", target],
            ["Key", key],
            ["Period from", period["from"]],
            ["Period to", period["to"]],
            ["Rows", len(payload["rows"])],
            ["Generated", dt.datetime.now().isoformat(timespec="seconds")],
        ]
        context = payload.get("reporting_context", {})
        if context:
            meta_lines[5:5] = [
                ["As of", context.get("as_of")],
                ["Data through", context.get("data_through")],
                ["Load ID", context.get("load_id")],
                ["Attribution", context.get("attribution")],
                ["Reconciled", context.get("complete")],
            ]
        if layout == "report":
            path = await self.write_table_workbook_async(
                fmt, sheet_name, payload["columns"], payload["rows"], meta_lines,
                layout=layout,
                title=f"Drill — {payload['title']} · {key}",
                subtitle=self._table_subtitle(
                    period, len(payload["rows"]), context),
                freeze_columns=2,
            )
        else:
            path = await self.write_workbook_async(
                fmt, sheet_name, payload["columns"], payload["rows"], meta_lines
            )
        suffix = "" if layout == "simple" else f"_{layout}"
        filename = (f"drill_{report_id}_{target}_{key}_{period['from']}"
                    f"_{period['to']}{suffix}.{fmt}")
        return ExportResult(path=path, filename=filename, media_type=MEDIA_TYPES[fmt])

    # -- product drill / product mix ---------------------------------------

    @staticmethod
    def _product_leaf_table(tree: dict[str, Any]) -> tuple[
            list[dict[str, str]], list[list[Any]], list[str]]:
        """Leaf products with their group and subgroup context.

        The Flat product sheet is one row per product; the group and subgroup
        columns preserve the path that the on-screen name cell shows as a grey
        suffix, so the workbook can be filtered or pivoted without losing it.
        The third value is the extra identity text the browser search sees but
        the sheet does not print.
        """
        columns = [
            {"key": "group", "label": "Group", "fmt": "str"},
            {"key": "subgroup", "label": "Subgroup", "fmt": "str"},
            *tree["columns"],
        ]
        keys = [column["key"] for column in tree["columns"]]
        levels = tree.get("levels", {})
        rows: list[list[Any]] = []
        search_text: list[str] = []
        for group in tree.get("rows", []):
            group_payload = levels.get(f"group:{group['code']}", {})
            for subgroup in group_payload.get("rows", []):
                subgroup_payload = levels.get(
                    f"subgroup:{subgroup['code']}", {})
                for product in subgroup_payload.get("rows", []):
                    rows.append([
                        group["name"], subgroup["name"],
                        *[product.get("cells", {}).get(key) for key in keys],
                    ])
                    search_text.append(" ".join(str(value or "") for value in (
                        product.get("name"), product.get("code"),
                        product.get("subtitle"), group.get("name"),
                        subgroup.get("name"))))
        return columns, rows, search_text

    @staticmethod
    def _matrix_leaf_table(tree: dict[str, Any]) -> tuple[
            list[dict[str, str]], list[list[Any]], list[str]]:
        """Leaf advisors with their region and branch context."""
        columns = [
            {"key": "region", "label": "Region", "fmt": "str"},
            {"key": "branch", "label": "Branch", "fmt": "str"},
            *tree["columns"],
        ]
        keys = [column["key"] for column in tree["columns"]]
        levels = tree.get("levels", {})
        rows: list[list[Any]] = []
        search_text: list[str] = []
        for region in tree.get("rows", []):
            region_payload = levels.get(f"region:{region['code']}", {})
            for branch in region_payload.get("rows", []):
                branch_payload = levels.get(
                    f"branch:{branch['code']}", {})
                for advisor in branch_payload.get("rows", []):
                    rows.append([
                        region["name"], branch["name"],
                        *[advisor.get("cells", {}).get(key) for key in keys],
                    ])
                    search_text.append(" ".join(str(value or "") for value in (
                        advisor.get("name"), advisor.get("code"),
                        advisor.get("subtitle"), region.get("name"),
                        branch.get("name"))))
        return columns, rows, search_text

    async def export_product(self, view: str, fmt: str,
                             from_: str | None, to: str | None,
                             user: SessionUser | None = None,
                             as_of: str | None = None,
                             attribution: str = "historical",
                             *, layout: str = "report",
                             flat_layout: FlatExportLayout | None = None
                             ) -> ExportResult:
        """Complete leaf table for one of the product Flat reports.

        The browser's Flat sheet is virtualised, so the download is built from
        the same cached bulk tree rather than from what happens to be mounted.
        ``report`` mirrors the Excel-style sheet (title, stacked header, frozen
        identity columns, number formats); ``simple`` is a plain filterable
        table for users who want to pivot immediately.
        """
        if fmt not in MEDIA_TYPES:
            raise ValueError("fmt must be 'xlsx' or 'xlsb'")
        if layout not in LAYOUTS:
            raise ValueError("layout must be 'report' or 'simple'")
        if view not in ("product_drill", "product_matrix", "product_nested"):
            raise ValueError(
                "view must be 'product_drill', 'product_matrix' or "
                "'product_nested'")

        if view == "product_drill":
            tree = await self._report_service.product_tree(
                from_, to, user, as_of, attribution)
            columns, rows, search_text = self._product_leaf_table(tree)
            title = "Product drill"
            sheet_name = "Products"
            freeze_columns = 4
        else:
            detail = "subgroup" if view == "product_nested" else "group"
            tree = await self._report_service.product_matrix_tree(
                from_, to, user, as_of, attribution, detail=detail)
            columns, rows, search_text = self._matrix_leaf_table(tree)
            title = ("Nested product matrix" if view == "product_nested"
                     else "Product mix by organization")
            sheet_name = "Products by organization"
            freeze_columns = 4

        flat_widths: dict[str, int] = {}
        if layout == "report" and flat_layout is not None:
            columns, rows = apply_flat_layout(
                columns, rows, flat_layout, extra_search=search_text)
            freeze_columns = _freeze_count(flat_layout, columns)
            flat_widths = {
                str(column.get("key")): flat_layout.column_widths[
                    str(column.get("key"))]
                for column in columns
                if str(column.get("key")) in flat_layout.column_widths
            }

        period = tree["period"]
        context = tree.get("reporting_context", {})
        meta_lines: list[list[Any]] = [
            ["Report", view],
            ["Title", title],
            ["Layout", "Report (styled view)" if layout == "report"
                       else "Simple (filter + autosize)"],
            ["Rows", len(rows)],
            ["Period from", period["from"]],
            ["Period to", period["to"]],
        ]
        if context:
            meta_lines += [
                ["As of", context.get("as_of")],
                ["Data through", context.get("data_through")],
                ["Load ID", context.get("load_id")],
                ["Attribution", context.get("attribution")],
                ["Reconciled", context.get("complete")],
            ]
        meta_lines += [
            ["Generated", dt.datetime.now().isoformat(timespec="seconds")],
            ["Data source", "cached ordinary MIS_* tables (ETL-versioned)"],
        ]
        subtitle = self._table_subtitle(period, len(rows), context)
        if layout == "report":
            path = await self.write_table_workbook_async(
                fmt, sheet_name, columns, rows, meta_lines, layout=layout,
                title=title, subtitle=subtitle,
                freeze_columns=freeze_columns, column_widths=flat_widths)
        else:
            path = await self.write_workbook_async(
                fmt, sheet_name, columns, rows, meta_lines)
        suffix = "" if layout == "simple" else f"_{layout}"
        filename = (f"{view}_{period['from']}_{period['to']}"
                    f"{suffix}.{fmt}")
        return ExportResult(
            path=path, filename=filename, media_type=MEDIA_TYPES[fmt])

    # -- hierarchy drill ----------------------------------------------------

    async def export_hierarchy(self, fmt: str, from_: str | None, to: str | None,
                               user: SessionUser | None = None,
                               as_of: str | None = None,
                               attribution: str = "historical", *,
                               layout: str = "report",
                               flat_layout: FlatExportLayout | None = None
                               ) -> ExportResult:
        """Full Region → Branch → Advisor table as XLSX/XLSB.

        Two layouts are offered: ``report`` clones the dense BI view (stacked
        header, level banding, frozen identity columns) while ``simple`` is a
        plain filterable table with autosized columns.  Either workbook also
        carries a second ``Flat`` sheet with the leaf rows only.  The screen is
        lazy; the workbook is deliberately complete so a manager can hand over
        or pivot the whole authorized hierarchy.
        """
        if fmt not in MEDIA_TYPES:
            raise ValueError("fmt must be 'xlsx' or 'xlsb'")
        if layout not in LAYOUTS:
            raise ValueError("layout must be 'report' or 'simple'")
        payload = await self._report_service.hierarchy_export(
            from_, to, user, as_of, attribution)
        if layout == "report" and flat_layout is not None:
            payload = self._apply_flat_hierarchy(payload, flat_layout)
        period = payload["period"]
        context = payload.get("reporting_context", {})
        meta_lines: list[list[Any]] = [
            ["Export", payload["title"]],
            ["Layout", "Report (styled view)" if layout == "report"
                       else "Simple (filter + autosize)"],
            ["Rows", len(payload["rows"])],
            ["Period from", period["from"]],
            ["Period to", period["to"]],
        ]
        if context:
            meta_lines += [
                ["As of", context.get("as_of")],
                ["Data through", context.get("data_through")],
                ["Load ID", context.get("load_id")],
                ["Attribution", context.get("attribution")],
                ["Reconciled", context.get("complete")],
            ]
        meta_lines += [
            ["Generated", dt.datetime.now().isoformat(timespec="seconds")],
            ["Data source", "cached ordinary MIS_* tables (ETL-versioned)"],
        ]
        path = await self.write_hierarchy_workbook_async(
            fmt, layout, payload, meta_lines)
        filename = (f"hierarchy_{period['from']}_{period['to']}"
                    f"_{layout}.{fmt}")
        return ExportResult(path=path, filename=filename, media_type=MEDIA_TYPES[fmt])

    @staticmethod
    def _apply_flat_hierarchy(payload: dict[str, Any],
                              layout: FlatExportLayout) -> dict[str, Any]:
        """Mirror the on-screen Flat sheet on the workbook's Flat sheet.

        The Hierarchy sheet keeps the complete tree (that is its purpose);
        only the leaf-only Flat sheet follows the user's order/filters/sort.
        Applying the layout to the tree would hide the very drill-down the
        first sheet exists to provide.
        """
        columns = payload["columns"]
        leaf_rows = [row for row in payload["rows"]
                     if row and row[0] == "Advisor"]
        hidden = {"level", "detail"}
        indexes = [index for index, column in enumerate(columns)
                   if column["key"] not in hidden]
        flat_columns = [columns[index] for index in indexes]
        flat_rows = [[row[index] for index in indexes] for row in leaf_rows]
        # The browser search also matches the parent region and branch names
        # shown as the grey path, plus the advisor subtitle. The workbook
        # prints only the drill columns, so that text travels beside the rows.
        paths: list[str] = []
        region = branch = ""
        for row in payload["rows"]:
            if not row:
                continue
            if row[0] == "Region":
                region, branch = f"{row[2]} {row[1]}", ""
            elif row[0] == "Branch":
                branch = f"{row[2]} {row[1]}"
            elif row[0] == "Advisor":
                detail = row[3] if len(row) > 3 else ""
                paths.append(f"{region} {branch} {detail}")
        flat_columns, flat_rows = apply_flat_layout(
            flat_columns, flat_rows, layout, extra_search=paths)
        return {
            **payload,
            "flat_columns": flat_columns,
            "flat_rows": flat_rows,
            "flat_freeze": _freeze_count(layout, flat_columns),
            "flat_widths": {str(column.get("key")): layout.column_widths[
                str(column.get("key"))]
                for column in flat_columns
                if str(column.get("key")) in layout.column_widths},
        }

    # -- hierarchy workbooks ------------------------------------------------

    async def write_hierarchy_workbook_async(
        self, fmt: str, layout: str, payload: dict[str, Any],
        meta_lines: list[list[Any]],
    ) -> str:
        return await asyncio.to_thread(
            self.write_hierarchy_workbook, fmt, layout, payload, meta_lines
        )

    def write_hierarchy_workbook(self, fmt: str, layout: str,
                                 payload: dict[str, Any],
                                 meta_lines: list[list[Any]]) -> str:
        fd, path = tempfile.mkstemp(suffix=f".{fmt}")
        os.close(fd)
        writer_cls = XlsbWriter if fmt == "xlsb" else XlsxWriter
        try:
            with writer_cls(path) as writer:
                writer.add_sheet(self._safe_sheet_name("Hierarchy")[:31])
                if layout == "simple":
                    self._write_simple_hierarchy(
                        writer, payload["columns"], payload["rows"])
                else:
                    self._write_report_hierarchy(
                        writer, payload["columns"], payload["groups"],
                        payload["rows"], payload["title"],
                        self._hierarchy_subtitle(payload))
                writer.add_sheet("Flat")
                self._write_flat_hierarchy(
                    writer,
                    payload.get("flat_columns", payload["columns"]),
                    payload.get("flat_rows", payload["rows"]),
                    freeze_columns=payload.get("flat_freeze", 2),
                    column_widths=payload.get("flat_widths", {}))
                writer.add_sheet("Report info", hidden=True)
                writer.write_sheet(meta_lines)
        except BaseException:
            if os.path.exists(path):
                os.unlink(path)
            raise
        return path

    def _write_simple_hierarchy(self, writer: Any, columns: list[dict[str, str]],
                                rows: list[list[Any]]) -> None:
        """Plain, analytic table: one header row, filter, autosized columns."""
        header = Style(
            bold=True,
            font_color="#FFFFFF",
            fill=_INK_SOFT,
            vertical="center",
            border=Border(bottom=_THIN_STRONG),
        )
        writer.write_sheet(
            self._rows_with_headers(columns, rows),
            header_style=header,
            auto_filter=True,
            freeze_panes="A2",
            autofit_rows=None,
            autofit_padding=2,
            row_heights={0: 20},
        )

    def _write_flat_hierarchy(self, writer: Any,
                              columns: list[dict[str, str]],
                              rows: list[list[Any]], *,
                              freeze_columns: int = 2,
                              column_widths: dict[str, int] | None = None
                              ) -> None:
        """Leaf-only sheet matching the Excel-style Flat density.

        The hierarchy sheet keeps the tree and the total; this second sheet is
        the flat working table a user gets in the browser: Code, Name and the
        measures, one row per advisor, no Level/Detail columns and no total.
        When the browser sends an active Flat layout the rows are already
        reordered/filtered and ``columns`` carries the same order.
        """
        hidden = {"level", "detail"}
        if any(column.get("key") in hidden for column in columns):
            indexes = [index for index, column in enumerate(columns)
                       if column["key"] not in hidden]
            flat_columns = [columns[index] for index in indexes]
            flat_rows = [[row[index] for index in indexes] for row in rows
                         if row and row[0] == "Advisor"]
        else:
            # Pre-shaped by _apply_flat_hierarchy: leaf rows only, layout order.
            flat_columns = columns
            flat_rows = rows
        header = Style(
            bold=True,
            font_color="#FFFFFF",
            fill=_INK_SOFT,
            vertical="center",
            border=Border(bottom=_THIN_STRONG),
        )
        widths = {
            "code": 10, "name": 28, "amount": 13, "plan": 13,
            "attainment": 11, "mom": 9, "deals": 8, "avg_ticket": 12,
            "share": 9, "commission": 13, "quality": 10, "rating": 9,
            "status": 11,
        }
        styles: dict[str, Style] = {}
        for index, column in enumerate(flat_columns):
            if column["key"] != "status":
                continue
            styles[f"{_col_letter(index)}1"] = Style(
                bold=True,
                font_color="#FFFFFF",
                fill=_INK_SOFT,
                vertical="center",
                alignment=Alignment(horizontal="center"),
                border=Border(bottom=_THIN_STRONG),
            )
        writer.write_sheet(
            self._rows_with_headers(flat_columns, flat_rows),
            header_style=header,
            styles=styles,
            auto_filter=True,
            freeze_panes=f"{_col_letter(max(0, freeze_columns))}2",
            tab_color="#2F6F7E",
            column_widths={
                _col_letter(index): max(0.1, (column_widths or {}).get(
                    column["key"], widths.get(column["key"], 12) * 7) / 7)
                for index, column in enumerate(flat_columns)
            },
            row_heights={0: 20},
            print_settings=PrintSettings(
                orientation="landscape", fit_to_width=1, fit_to_height=0,
                repeat_rows="1:1",
            ),
        )

    def _write_report_hierarchy(self, writer: Any,
                                columns: list[dict[str, str]],
                                groups: list[dict[str, Any]],
                                rows: list[list[Any]], title: str,
                                subtitle: str) -> None:
        """Workbook that mirrors the dense on-screen BI report."""
        last_column = _col_letter(len(columns) - 1)
        header: list[Any] = ["" for _ in columns]
        merges = [f"A1:{last_column}1", f"A2:{last_column}2"]
        for group in groups:
            start, span = group["start"], group["span"]
            header[start] = str(group["label"]).upper()
            merges.append(
                f"{_col_letter(start)}3:{_col_letter(start + span - 1)}3")

        data = [
            [title, *([""] * (len(columns) - 1))],
            [subtitle, *([""] * (len(columns) - 1))],
            header,
            [column["label"] for column in columns],
            *rows,
        ]
        styles = self._hierarchy_styles(columns, rows)
        writer.write_sheet(
            data,
            header_rows=4,
            header_style=Style(bold=True, font=Font(size=9.5), vertical="center"),
            styles=styles,
            merges=merges,
            freeze_panes="E5",
            auto_filter=True,
            show_grid_lines=False,
            zoom=90,
            tab_color="#2F6F7E",
            column_widths={
                "A": 10, "B": 9, "C": 28, "D": 15,
                "E": 13, "F": 13, "G": 13, "H": 9,
                "I": 8, "J": 13, "K": 9, "L": 13,
                "M": 10, "N": 9, "O": 11,
            },
            autofit_rows=0,
            row_heights={0: 25, 1: 17, 2: 18, 3: 17},
            print_settings=PrintSettings(
                orientation="landscape", fit_to_width=1, fit_to_height=0,
                repeat_rows="1:4",
            ),
        )

    @classmethod
    def _hierarchy_styles(cls, columns: list[dict[str, str]],
                          rows: list[list[Any]]) -> dict[str, Style]:
        """Every style/merge cell range of the report sheet, in overlay order.

        Later ranges win for the attributes they set, so the sequence runs from
        broad (fonts, number formats, banding) to narrow (status colour and
        negative values).
        """
        last_column = _col_letter(len(columns) - 1)
        last_row = len(rows) + 4
        styles: dict[str, Style] = {
            f"A1:{last_column}1": Style(
                font=Font(size=13, bold=True), font_color=_INK,
                fill="#FFFFFF", vertical="center",
                border=Border(bottom=_THIN_GRID),
            ),
            f"A2:{last_column}2": Style(
                font=Font(size=9), font_color=_MUTED,
                fill=_BAND_SUBTITLE, vertical="center",
                border=Border(bottom=_THIN_RULE),
            ),
            f"A3:{last_column}3": Style(
                font=Font(size=9, bold=True), font_color=_INK_SOFT,
                fill=_BAND_HEAD, horizontal="center", vertical="center",
                border=Border(bottom=_THIN_STRONG, left=_THIN_RULE),
            ),
            f"A4:{last_column}4": Style(
                font=Font(size=9, bold=True), font_color=_INK_SOFT,
                fill=_BAND_COLUMN, vertical="center",
                border=Border(bottom=_THIN_STRONG),
            ),
            f"A5:{last_column}{last_row}": Style(
                font=Font(size=10), vertical="center",
                border=Border(bottom=_THIN_GRID),
            ),
        }

        number_formats = {
            "eur": "#,##0",
            "int": "#,##0",
            "pct": '0.0"%"',
            "dec": "0.0",
        }
        for index, column in enumerate(columns):
            letter = _col_letter(index)
            fmt = column["fmt"]
            if fmt in number_formats:
                styles[f"{letter}5:{letter}{last_row}"] = Style(
                    number_format=number_formats[fmt], horizontal="right")
            elif fmt == "status":
                styles[f"{letter}4:{letter}4"] = Style(horizontal="center")
                styles[f"{letter}5:{letter}{last_row}"] = Style(
                    horizontal="center")
            # Other headers stay left-aligned: the filter drop-down sits at
            # the right edge, so a right-aligned label loses its last letters.

        # Continue the group rules through the column-label row.
        for index in (4, 8, 12):
            letter = _col_letter(index)
            styles[f"{letter}4:{letter}4"] = Style(
                border=Border(left=_THIN_RULE, bottom=_THIN_STRONG))

        styles[f"B5:B{last_row}"] = Style(
            font=Font(name="Consolas", size=9), font_color="#4D5B68")
        styles[f"D5:D{last_row}"] = Style(
            font_color="#7A8894", font=Font(size=9))

        band_styles = {
            "Total": Style(
                fill=_BAND_TOTAL, bold=True,
                border=Border(top=Side(style="medium", color=_RULE_STRONG),
                              bottom=_THIN_STRONG),
            ),
            "Region": Style(fill=_BAND_REGION, bold=True),
            "Branch": Style(fill=_BAND_BRANCH, bold=True),
            "Advisor": Style(fill="#FFFFFF"),
        }
        runs = cls._row_runs(rows)
        for start, end, label in runs:
            style = band_styles.get(label)
            if style is not None:
                styles[f"A{start}:{last_column}{end}"] = style

        # Vertical rules between the Sales / Activity / Assessment bands.  A
        # border Style replaces the whole side set, so each run repeats the
        # bottom rule instead of erasing it in the three separator columns.
        for start, end, label in runs:
            if label == "Total":
                border = Border(left=_THIN_RULE,
                                top=Side(style="medium", color=_RULE_STRONG),
                                bottom=_THIN_STRONG)
            else:
                border = Border(left=_THIN_RULE, bottom=_THIN_GRID)
            for index in (4, 8, 12):
                letter = _col_letter(index)
                styles[f"{letter}{start}:{letter}{end}"] = Style(border=border)

        status_index = len(columns) - 1
        status_column = _col_letter(status_index)
        numeric_columns = [
            index for index, column in enumerate(columns)
            if column["fmt"] in number_formats
        ]
        for offset, row in enumerate(rows):
            excel_row = offset + 5
            color = _STATUS_COLORS.get(str(row[status_index]))
            if color is not None:
                styles[f"{status_column}{excel_row}:{status_column}{excel_row}"] = \
                    Style(font_color=color, bold=True)
            for index in numeric_columns:
                value = row[index]
                if isinstance(value, (int, float)) and not isinstance(value, bool) \
                        and value < 0:
                    letter = _col_letter(index)
                    styles[f"{letter}{excel_row}:{letter}{excel_row}"] = Style(
                        font_color=_NEGATIVE)
        return styles

    @staticmethod
    def _row_runs(rows: list[list[Any]]) -> list[tuple[int, int, str]]:
        """Excel rows sharing a level label, so banding costs one range per run."""
        runs: list[tuple[int, int, str]] = []
        start = 0
        for index in range(1, len(rows) + 1):
            if index == len(rows) or rows[index][0] != rows[start][0]:
                runs.append((start + 5, index + 4, str(rows[start][0])))
                start = index
        return runs

    @staticmethod
    def _hierarchy_subtitle(payload: dict[str, Any]) -> str:
        period = payload["period"]
        context = payload.get("reporting_context", {})
        parts = [f"Period {period['from']} – {period['to']}"]
        if context.get("as_of"):
            parts.append(f"as of {context['as_of']}")
        if context.get("attribution"):
            parts.append(str(context["attribution"]))
        parts.append(f"{len(payload['rows'])} rows")
        return "   ·   ".join(parts)

    @staticmethod
    def _table_subtitle(period: dict[str, Any], row_count: int,
                        context: dict[str, Any],
                        dim: str | None = None) -> str:
        parts = [f"Period {period['from']} – {period['to']}"]
        if dim:
            parts.append(f"by {dim}")
        if context.get("as_of"):
            parts.append(f"as of {context['as_of']}")
        if context.get("attribution"):
            parts.append(str(context["attribution"]))
        parts.append(f"{row_count} rows")
        return "   ·   ".join(parts)

    # -- generic styled table ----------------------------------------------

    async def write_table_workbook_async(
        self, fmt: str, sheet_name: str, columns: list[dict[str, Any]],
        rows: list[list[Any]], meta_lines: list[list[Any]], *,
        layout: str = "report", title: str = "", subtitle: str = "",
        freeze_columns: int = 2,
        column_widths: dict[str, int] | None = None,
    ) -> str:
        return await asyncio.to_thread(
            self.write_table_workbook, fmt, sheet_name, columns, rows,
            meta_lines, layout=layout, title=title, subtitle=subtitle,
            freeze_columns=freeze_columns, column_widths=column_widths)

    def write_table_workbook(
        self, fmt: str, sheet_name: str, columns: list[dict[str, Any]],
        rows: list[list[Any]], meta_lines: list[list[Any]], *,
        layout: str = "report", title: str = "", subtitle: str = "",
        freeze_columns: int = 2,
        column_widths: dict[str, int] | None = None,
    ) -> str:
        """Write the same table in a styled report or a plain simple layout."""
        fd, path = tempfile.mkstemp(suffix=f".{fmt}")
        os.close(fd)
        writer_cls = XlsbWriter if fmt == "xlsb" else XlsxWriter
        try:
            with writer_cls(path) as writer:
                writer.add_sheet(self._safe_sheet_name(sheet_name)[:31])
                if layout == "simple":
                    self._write_simple_hierarchy(writer, columns, rows)
                else:
                    self._write_report_table(
                        writer, columns, rows,
                        title or sheet_name, subtitle, freeze_columns,
                        column_widths)
                writer.add_sheet("Report info", hidden=True)
                writer.write_sheet(meta_lines)
        except BaseException:
            if os.path.exists(path):
                os.unlink(path)
            raise
        return path

    def _write_report_table(self, writer: Any, columns: list[dict[str, Any]],
                            rows: list[list[Any]], title: str,
                            subtitle: str, freeze_columns: int,
                            pixel_widths: dict[str, int] | None = None
                            ) -> None:
        last_column = _col_letter(len(columns) - 1)
        last_row = len(rows) + 3
        data = [
            [title, *([""] * (len(columns) - 1))],
            [subtitle, *([""] * (len(columns) - 1))],
            [column["label"] for column in columns],
            *rows,
        ]
        freeze_column = max(0, min(int(freeze_columns), len(columns)))
        freeze_cell = f"{_col_letter(freeze_column)}4"
        widths = {
            "code": 10, "name": 28, "group": 22, "subgroup": 22,
            "region": 20, "branch": 20, "total": 13,
            "amount": 13, "plan": 13, "attainment": 11, "mom": 9,
            "deals": 8, "avg_ticket": 12, "share": 9, "commission": 13,
            "quality": 10, "rating": 9, "status": 11, "month": 10,
            "level": 11, "detail": 22,
        }
        writer.write_sheet(
            data,
            header_rows=3,
            header_style=Style(bold=True, font=Font(size=9.5),
                               vertical="center"),
            styles=self._table_styles(columns, rows),
            merges=[f"A1:{last_column}1", f"A2:{last_column}2"],
            freeze_panes=freeze_cell,
            auto_filter=True,
            show_grid_lines=False,
            zoom=90,
            tab_color="#2F6F7E",
            column_widths={
                # A browser pixel is roughly 7 Excel width units; a saved
                # width therefore previews at the same size as the sheet.
                _col_letter(index): (
                    max(4, round(pixel_widths[column["key"]] / 7))
                    if pixel_widths and column["key"] in pixel_widths
                    else widths.get(column["key"], 13))
                for index, column in enumerate(columns)
            },
            autofit_rows=0,
            row_heights={0: 25, 1: 17, 2: 18},
            print_settings=PrintSettings(
                orientation="landscape", fit_to_width=1, fit_to_height=0,
                repeat_rows="1:3",
            ),
        )

    @classmethod
    def _table_styles(cls, columns: list[dict[str, Any]],
                      rows: list[list[Any]]) -> dict[str, Style]:
        last_column = _col_letter(len(columns) - 1)
        last_row = max(4, len(rows) + 3)
        styles: dict[str, Style] = {
            f"A1:{last_column}1": Style(
                font=Font(size=13, bold=True), font_color=_INK,
                fill="#FFFFFF", vertical="center",
                border=Border(bottom=_THIN_GRID),
            ),
            f"A2:{last_column}2": Style(
                font=Font(size=9), font_color=_MUTED,
                fill=_BAND_SUBTITLE, vertical="center",
                border=Border(bottom=_THIN_RULE),
            ),
            f"A3:{last_column}3": Style(
                font=Font(size=9, bold=True), font_color=_INK_SOFT,
                fill=_BAND_COLUMN, vertical="center",
                border=Border(bottom=_THIN_STRONG),
            ),
            f"A4:{last_column}{last_row}": Style(
                font=Font(size=10), vertical="center",
                border=Border(bottom=_THIN_GRID),
            ),
        }
        number_formats = {
            "eur": "#,##0", "tys": "#,##0", "int": "#,##0",
            "pct": '0.0"%"', "dec": "0.0",
        }
        status_indexes: list[int] = []
        numeric_indexes: list[int] = []
        for index, column in enumerate(columns):
            letter = _col_letter(index)
            fmt = column.get("fmt")
            if fmt in number_formats:
                numeric_indexes.append(index)
                styles[f"{letter}4:{letter}{last_row}"] = Style(
                    number_format=number_formats[fmt], horizontal="right")
            elif fmt == "status":
                status_indexes.append(index)
                styles[f"{letter}4:{letter}{last_row}"] = Style(
                    horizontal="center")
        # Per-cell styles are cheap for the 10k-row Flat sheets, but a 100k-row
        # ledger would create tens of thousands of ranges. Keep the header and
        # number formats there, and skip only the optional red/status colouring.
        if len(rows) > 20_000:
            return styles
        for offset, row in enumerate(rows):
            excel_row = offset + 4
            for index in status_indexes:
                if index >= len(row):
                    continue
                color = _STATUS_COLORS.get(str(row[index]))
                if color is not None:
                    letter = _col_letter(index)
                    styles[f"{letter}{excel_row}:{letter}{excel_row}"] = Style(
                        font_color=color, bold=True)
            for index in numeric_indexes:
                if index >= len(row):
                    continue
                value = row[index]
                if isinstance(value, (int, float)) and not isinstance(value, bool) \
                        and value < 0:
                    letter = _col_letter(index)
                    styles[f"{letter}{excel_row}:{letter}{excel_row}"] = Style(
                        font_color=_NEGATIVE)
        return styles

    # -- low-level ----------------------------------------------------------

    async def write_workbook_async(
        self,
        fmt: str,
        sheet_name: str,
        columns: list[dict[str, str]],
        rows: list[list[Any]],
        meta_lines: list[list[Any]],
    ) -> str:
        """Create an export without blocking the FastAPI event loop."""
        return await asyncio.to_thread(
            self.write_workbook, fmt, sheet_name, columns, rows, meta_lines
        )

    def write_workbook(self, fmt: str, sheet_name: str, columns: list[dict[str, str]],
                       rows: list[list[Any]], meta_lines: list[list[Any]]) -> str:
        fd, path = tempfile.mkstemp(suffix=f".{fmt}")
        os.close(fd)
        writer_cls = XlsbWriter if fmt == "xlsb" else XlsxWriter
        with writer_cls(path) as writer:
            writer.add_sheet(sheet_name)
            writer.write_sheet(self._rows_with_headers(columns, rows))
            writer.add_sheet("Report info", hidden=True)
            writer.write_sheet(meta_lines)
        return path

    @staticmethod
    def _rows_with_headers(columns: list[dict[str, str]], rows: list[list[Any]]) -> Any:
        yield [c["label"] for c in columns]
        for row in rows:
            yield row

    @staticmethod
    def _safe_sheet_name(name: str) -> str:
        """Sheet names must be valid Excel identifiers and well-formed XML.

        xlspy escapes sheet names in the <sheets> block but not in the
        _FilterDatabase definedName, so characters like '&' would produce an
        invalid workbook. Excel also forbids: \\ / ? * [ ] :
        """
        for bad, good in (("&", "and"), ("<", "-"), (">", "-"),
                          ('"', "'"), (":", "-"), ("*", "-"), ("?", "-"),
                          ("/", "-"), ("\\", "-"), ("[", "("), ("]", ")")):
            name = name.replace(bad, good)
        return name.strip() or "Sheet"
