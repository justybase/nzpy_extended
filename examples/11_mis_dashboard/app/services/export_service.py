"""
ExportService — XLSX / XLSB generation with xlspy.

Table payloads come from ReportService (i.e. from the cache), so exports
never query Netezza either. Every workbook gets a hidden "Report info" sheet
with generation metadata.
"""

from __future__ import annotations

import asyncio
import datetime as dt
import os
import tempfile
from dataclasses import dataclass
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
            list[dict[str, str]], list[list[Any]]]:
        """Leaf products with their group and subgroup context.

        The Flat product sheet is one row per product; the group and subgroup
        columns preserve the path that the on-screen name cell shows as a grey
        suffix, so the workbook can be filtered or pivoted without losing it.
        """
        columns = [
            {"key": "group", "label": "Group", "fmt": "str"},
            {"key": "subgroup", "label": "Subgroup", "fmt": "str"},
            *tree["columns"],
        ]
        keys = [column["key"] for column in tree["columns"]]
        levels = tree.get("levels", {})
        rows: list[list[Any]] = []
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
        return columns, rows

    @staticmethod
    def _matrix_leaf_table(tree: dict[str, Any]) -> tuple[
            list[dict[str, str]], list[list[Any]]]:
        """Leaf advisors with their region and branch context."""
        columns = [
            {"key": "region", "label": "Region", "fmt": "str"},
            {"key": "branch", "label": "Branch", "fmt": "str"},
            *tree["columns"],
        ]
        keys = [column["key"] for column in tree["columns"]]
        levels = tree.get("levels", {})
        rows: list[list[Any]] = []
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
        return columns, rows

    async def export_product(self, view: str, fmt: str,
                             from_: str | None, to: str | None,
                             user: SessionUser | None = None,
                             as_of: str | None = None,
                             attribution: str = "historical",
                             *, layout: str = "report") -> ExportResult:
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
            columns, rows = self._product_leaf_table(tree)
            title = "Product drill"
            sheet_name = "Products"
            freeze_columns = 4
        else:
            detail = "subgroup" if view == "product_nested" else "group"
            tree = await self._report_service.product_matrix_tree(
                from_, to, user, as_of, attribution, detail=detail)
            columns, rows = self._matrix_leaf_table(tree)
            title = ("Nested product matrix" if view == "product_nested"
                     else "Product mix by organization")
            sheet_name = "Products by organization"
            freeze_columns = 4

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
                freeze_columns=freeze_columns)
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
                               layout: str = "report") -> ExportResult:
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
                    writer, payload["columns"], payload["rows"])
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
                              rows: list[list[Any]]) -> None:
        """Leaf-only sheet matching the Excel-style Flat density.

        The hierarchy sheet keeps the tree and the total; this second sheet is
        the flat working table a user gets in the browser: Code, Name and the
        measures, one row per advisor, no Level/Detail columns and no total.
        """
        hidden = {"level", "detail"}
        indexes = [index for index, column in enumerate(columns)
                   if column["key"] not in hidden]
        flat_columns = [columns[index] for index in indexes]
        flat_rows = [[row[index] for index in indexes] for row in rows
                     if row and row[0] == "Advisor"]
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
            freeze_panes="C2",
            tab_color="#2F6F7E",
            column_widths={
                _col_letter(index): widths.get(column["key"], 12)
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
    ) -> str:
        return await asyncio.to_thread(
            self.write_table_workbook, fmt, sheet_name, columns, rows,
            meta_lines, layout=layout, title=title, subtitle=subtitle,
            freeze_columns=freeze_columns)

    def write_table_workbook(
        self, fmt: str, sheet_name: str, columns: list[dict[str, Any]],
        rows: list[list[Any]], meta_lines: list[list[Any]], *,
        layout: str = "report", title: str = "", subtitle: str = "",
        freeze_columns: int = 2,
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
                        title or sheet_name, subtitle, freeze_columns)
                writer.add_sheet("Report info", hidden=True)
                writer.write_sheet(meta_lines)
        except BaseException:
            if os.path.exists(path):
                os.unlink(path)
            raise
        return path

    def _write_report_table(self, writer: Any, columns: list[dict[str, Any]],
                            rows: list[list[Any]], title: str,
                            subtitle: str, freeze_columns: int) -> None:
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
                _col_letter(index): widths.get(column["key"], 13)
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
