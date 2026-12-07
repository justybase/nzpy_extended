# Hierarchy drill — region / branch / advisor

> Document type: CURRENT CONTRACT + DEMO BOUNDARIES
> Status: maintained
> Applies to: `examples/11_mis_dashboard`
> Production adaptation: required before deployment
> Owner: application architecture

## What this section is

A traditional BI drill report in a contemporary layout: **one compact table**.
`Region → Branch → Advisor` is rendered inline in the pinned entity columns on
the left; the measures sit in grouped columns on the right under a two-level
stacked header (`Entity`, `Sales`, `Activity`, `Assessment`). This follows the
Oracle BI convention of a hierarchical report where the hierarchy remains
visible while the measure body scrolls horizontally.

The UI is in `static/app.js` (`loadHierarchyDrillPage` and the `drill*`
helpers) and `static/style.css` (`.drill-report`, `.drill-toolbar`,
`.drill-row-*`, `.dgrid-*`). The backend is
`app/services/hierarchy_drill.py`, wired through
`ReportService.hierarchy_level` and `GET /api/hierarchy-drill`.

This page deliberately uses a denser, report-like density than the rest of the
dashboard: 19px rows, 9–10px headers, thin column rules and no card spacing.
The `Flat` density switches to a 21px Excel-style sheet with its own header and
row-number gutter. The dense default is a visual contract for this section, not
a global stylesheet change.

## Interaction contract

| Action | Behaviour |
|---|---|
| Expand a row | Fetch only the children of that node; cache the response; insert the child rows directly below their parent. |
| Collapse a row | Hide the cached subtree. No request, no re-render of other branches. |
| Expand all / Collapse all | Expand all loads every level in one bulk `GET /api/hierarchy-drill/tree` request derived from the cached full export (about 0.2–0.4 s on the 190k-row demo warehouse) instead of one aggregation request per region and branch; repeated clicks are free. `Collapse all` cancels a running expansion immediately (the in-flight request is aborted). Flat has no group rows, so both buttons are hidden in Flat and the toolbar uses the space for Panel and the layout picker. |
| Search | Filters loaded rows and keeps their ancestors visible; a query of two or more characters expands the tree once, then subsequent keystrokes are local. |
| Sort | Sorts siblings inside each parent; client-side re-render, no request. |
| Select cells | Click, drag or Shift-click a rectangle. Keyboard arrows extend the block with Shift; `Ctrl+A` selects all rows and columns currently in scope. In Flat, `Ctrl+Arrow` jumps to the table edge (Excel-style); add Shift to extend the selection to that edge. |
| Copy | `Ctrl+C` copies the block as TSV and HTML with one column-header row, ready to paste into Excel. Values are the same raw numbers as the API; `(€)` and `(tys)` suffixes live in the header. |
| Context menu | Copy, Select all, Expand all, Collapse all, **Export XLSB (styled)**, Find and Clear selection. |
| Export | One split **Export** button with a download icon. The primary segment downloads the styled `XLSB`; the menu offers `XLSB simple`. Both workbooks contain the complete authorized hierarchy, independent of which rows are expanded, and two visible sheets: **Hierarchy** (the complete tree) and **Flat** (leaf rows only, no total), plus a hidden `Report info` sheet. Browser-only custom columns are not part of this contract. |
| Row density | `Compact` (default), `Comfortable`, `Soft` or `Flat`. Compact/Comfortable only change padding and font size; `Soft` is the "less sharp" skin — rounded report frame, roomier rows, no vertical cell rules, zebra bands and looser header/toolbar chrome. Flat is the Excel-style sheet described below: it ignores grouping and lists only leaf rows. The choice is kept in the saved UI state (and `?density=soft` is shareable). |
| Default expansion | Region-scoped heads can start with their region open. The API returns an optional `default_expansion` policy; the browser applies it once before the first paint and offers an **Auto-expand** checkbox. The preference is remembered per browser. |

Both header rows and the entity columns (`Code`, `Name`) are sticky, so the
hierarchy and measure labels stay visible while the measure body scrolls. In
Flat density the header becomes a column-letter row plus the business labels,
and the row-number gutter is pinned as well.

The bottom rule of each sticky header row is painted with an absolutely
positioned pseudo-element, not a cell border. Chromium pins a sticky cell's
border to its original table position, so a border scrolls away and the first
body row appears to touch the labels. The pseudo-element belongs to the sticky
cell, moves with it and keeps the header/body boundary visible at every scroll
offset. The same rule covers Compact, Comfortable, Soft, Flat and the nested
product matrix headers.

## Default expansion for region heads

The backend can tell the browser which node to open on first load without
hard-coding the role in JavaScript. `GET /api/hierarchy-drill` includes:

```json
"default_expansion": {
  "enabled": true,
  "level": "region",
  "codes": ["RWES"],
  "reason": "region_scope"
}
```

The node rows carry an `id` so the policy can match the effective user's
`region_id`. `hierarchy_drill.default_expansion` is the policy function; the
role set is `DEFAULT_EXPANSION_ROLES` (`REGIONAL_DIRECTOR`, `AREA_MANAGER`).
Set it to an empty set, replace the function, or gate it per tenant to make the
behaviour optional for a deployment. The payload cache stores only the
aggregation; the policy is injected after the cache read, so it can change
without invalidating the data.

The demo account `regional.west` / `Demo-West-2026!` is the West Region
Director and starts with **West Region** expanded to its seven branches. The
existing `regional.director` account does the same for North. Other roles see
no Auto-expand control and start collapsed.

The **Auto-expand** checkbox is shown only when the response contains an
enabled policy. Its state is stored in `localStorage` under
`mis.drillAutoExpand.v1`; clearing it keeps the hierarchy collapsed on the next
visit, and checking it again fetches and expands the target immediately. Flat
density hides the control because the sheet has no group rows.

## Reading the grid

Column and group header hover tooltips come from the server-side
`ColumnSpec.description` / `HierarchyGroup.description`, so the explanation of
each measure is never duplicated in the client. The quiet legend below the grid
spells out the status bands (`On plan` ≥ 100%, `Watch` 95–99.9%, `Below plan`
< 95%), the Share/MoM definitions, and the **Progress** gauge.

`Progress` is a UI-only column: a number plus a battery gauge built from
`attainment`. It repeats the status signal without relying on colour and does
not change the API or workbook shape. The separate **Progress gallery**
page demonstrates the same signal with twelve interchangeable treatments; the
contract is in [`progress-gallery.md`](progress-gallery.md).

## Clipboard and context menu

Selection is a rectangular cell range (`Compact`/`Comfortable`) or the same
range plus whole-row and whole-column markers (`Flat`). The clipboard payload is
built from the display rows rather than from mounted DOM cells, so `Select all`
and copying a virtualised Flat table still include rows that are scrolled out of
the window. The first pasted line is always the header row for the selected
columns.

The context menu is available on any cell and on the Flat row-number/column-
letter headers. `Export XLSB (styled)` downloads the `report` layout with its
`Hierarchy` and `Flat` sheets; the toolbar exposes the same choice as one split
**Export** control (`XLSB` primary, `XLSB simple` in the menu).

## Flat density and virtualisation

`Flat` targets spreadsheet habits: a `42px` row-number gutter, Excel-style
column letters (`A`, `B`, … `Z`, `AA`…), a two-row sticky header (`18px` letters
+ `20px` labels), `21px` body rows and fixed column widths. `Code` and `Name` stay
frozen, with an inset rule at the frozen edge that follows the sticky cells at
any horizontal offset.

Flat **ignores the hierarchy grouping**. There are no region or branch rows and
no total row: the sheet is every leaf row (advisors in the demo). Entering
Flat calls `GET /api/hierarchy-drill/flat`, which reuses the full export cache
and returns all leaves in one request; the client fallback loads the cached
one-level API only if that endpoint is unavailable. `Expand all` / `Collapse
all` are hidden in Flat (there are no groups to expand), and search matches a
leaf through its own name/code or any ancestor (so searching `Dublin` returns
the Dublin advisors).

The Flat header controls are shared with every product sheet through
`GridSelectionController` / `FlatColumnTools`: drag the `⋮⋮` grip to reorder
columns, or focus it and press `Alt+←/→` (Shift for five columns) for a
keyboard move. Clicking the funnel opens the Excel-style AutoFilter value list:
a search box, a tri-state `(Select all)` row, `Deselect all`, `Clear filter`,
`Custom filter…`, a checkbox per distinct value with its row count, and
`Apply`/`Cancel`. A type badge (`DT`, `#`, `%`, `S`) and an active-filter marker
sit in the same 20px header. Selection, `Ctrl+Arrow` edge jumps and
`Ctrl+Shift+Arrow` extension use the same controller as the product pages.

The Flat toolbar also has a layout picker. The signed-in user can save several
named combinations of column order, width, filters, multi-key sort, hidden
columns, frozen prefix, panel mode and the current search, switch between them,
and mark one as the report default so it opens automatically. `Clean` restores
the original order, no filters, frozen `Code`/`Name` and the report's default
sort. `Link` copies a URL that reopens this exact view for another signed-in
user; `JSON` downloads the layout and `Import` loads one without saving it until
the user chooses `Save as…`. Layouts are stored per user and report in
`var/cache/mis_preferences`; see [`flat-preferences.md`](flat-preferences.md).

The `⋮` menu in every Flat header (or a right-click on the header) offers
`Sort ascending`, `Sort descending`, `Add to current sort` (Shift-click the
header does the same), `Filter…`, `Hide column`, `Freeze up to this column`,
`Autofit width` and `Reset width`. Dragging the right edge of a header resizes
that column; double-clicking the grip autofits. `Freeze up to this column` pins
every leading display column up to and including the chosen one, at any count;
`left` offsets are computed from the rendered widths, so resize and freeze work
together.

The export and Flat payloads are built by `_HierarchyContext`. It loads the
dimensions, sales and advisor-performance tables once, filters the current and
comparison periods once, and aggregates by advisor, branch and region in a
single pass. `build_export` then only rolls those small maps up; it never
rescans the fact table for each region or branch. On the 190k-row demo
warehouse a cold Flat request is about 0.2 s (about 0.4 s from click to first
paint) and a warm request about 5 ms. The regression test
`test_export_reads_each_source_table_once` asserts exactly five source reads
for a full export.

The body is windowed rather than fully mounted. `renderDrillFlatBody` keeps only
the visible rows plus ten rows of overscan, with spacer rows preserving the
native scrollbar and scroll height. Header and row geometry are owned by
`grid-mechanics.js` (`FLAT_ROW_HEIGHT`/`FLAT_HEADER_HEIGHT`) and measured from
the DOM after the first paint, so a font change cannot silently drift the
window. A `ResizeObserver` re-windows when the grid gains a scrollbar, expands
after a filter, or changes layout. Search is debounced by 140 ms before it
filters 10k leaves; scrolling only replaces the mounted window. Row and column
selectors highlight the current range without materialising the full table,
and the data-level clipboard makes off-window selection exact.

The styled `report` export carries the active Flat layout: column order,
widths, hidden columns, AutoFilter value lists, multi-key sort, the frozen
prefix and the current search text arrive as a validated base64url
`flat`/`flat_q` query pair (`parse_flat_layout`) and are applied to the
workbook's `Flat` sheet. Hidden columns are dropped from that sheet and the
saved pixel widths become Excel column widths. The `Hierarchy` sheet stays the
complete tree; only `Flat` mirrors the screen.
`XLSB simple` remains a plain, unfiltered table for pivoting.

The filter and sort twin lives in `apply_flat_layout`. Because a value list
stores the rendered label, the engine formats each cell the same way the sheet
does before comparing (`86,6%`, `527 404 580`, `-0` for a small negative amount,
`Below plan` for the status key), accepts both locales (a non-breaking-space or
comma grouping), treats blanks as the `(Blanks)` bucket rather than the em dash,
keeps blanks last in both sort directions, and orders text the way
`localeCompare('pl-PL')` does (`lama`, `Lublin`, `Łódź`, `Łukasz`). Search uses
the identity text plus the parent region/branch path, which is where the sheet's
search box looks. These rules are covered by `tests/test_flat_export.py` and
were checked end to end against a real download.

## Browser-side custom columns

The `+ Column` button opens a formula builder over the numeric business columns.
It is deliberately client-side: the formula is evaluated against the already
loaded `cells` for every row, so the API, authorization and workbook shapes are
unchanged.

- Formula grammar: numbers, column names in brackets, `+`, `-`, `*`, `/`,
  parentheses and unary signs. `[` opens an autocomplete picker; the `Insert
  column` dropdown is an alternative. `Booked`/`amount` and the other header
  labels/keys are both accepted.
- Formats: Number, Percent (the value is used as percentage points), EUR,
  Integer, and Thousands (`tys`, divides by 1000; the header gets a `(tys)`
  suffix unless the label already contains it).
- Empty or non-numeric inputs evaluate to a blank cell; division by zero is
  blank rather than an error.
- Up to eight custom columns are kept in `mis.ui.state.v1`, alongside the density
  and the other UI preferences. They survive reloads but never leave the browser.
- Every product report (`product_drill`, `product_matrix`, `product_nested`)
  has the same `+ Column` control. Its columns are stored per report under
  `mis.flatCustom.v1:<report>`, so a formula added to the product drill does not
  appear in the matrices. The shared engine lives in `static/grid-mechanics.js`.
- Custom values are display and copy only; filters, value lists and Flat sorting
  read the same computed number. Saved Flat layouts, share links and XLSB export
  links skip custom keys, so the server layout contract stays valid.
- XLSB exports keep the standard server columns; custom columns are a
  browser-only aid. Removing a custom column uses the `×` next to its header label.

## One-level API

`GET /api/hierarchy-drill?level=region|branch|advisor&parent=CODE&from=YYYY-MM&to=YYYY-MM&as_of=YYYY-MM-DD&attribution=historical|current`

`parent` is required for `branch` (a region code) and `advisor` (a branch code).
For the Excel-style Flat density, `GET /api/hierarchy-drill/flat` accepts the
same temporal parameters without `level`/`parent` and returns the same response
envelope with `level: "flat"` and only leaf rows (no region/branch group rows).
It reuses the full export cache, so the sheet can load in one request; `path`
on each row carries the ancestor names used by the search filter.
The level response contains:

```json
{
  "level": "branch",
  "parent": {"code": "RCEN", "name": "Central Region", "level": "region"},
  "columns": [{"key": "amount", "label": "Booked", "fmt": "eur"}],
  "groups": [{"label": "Sales", "start": 2, "span": 4}],
  "rows": [{"code": "DUB01", "name": "Branch Dublin City Centre",
            "level": "branch", "has_children": true, "child_count": 2,
            "status": "critical",
            "cells": {"amount": 45000.0, "plan": 60000.0, "attainment": 75.0}}],
  "total": {"cells": {"amount": 45000.0}},
  "period": {"from": "2025-09", "to": "2025-10"},
  "comparison": {"from": "2025-07", "to": "2025-08"}
}
```

Measures are booked sales, advisor-level plans rolled up to the requested
grain, MoM against the immediately preceding period with the same month count,
activity measures, and quality/rating from `MIS_FACT_ADVISOR_PERF`. Zero-activity
members stay in the grid so attainment cannot be inflated by dropping their
targets. Cancelled sales are excluded at every level.

## Spreadsheet export

`GET /api/hierarchy-drill/export/{xlsx|xlsb}?from=&to=&as_of=&attribution=&layout=report|simple`
renders the **complete authorized hierarchy** on the `Hierarchy` sheet — total,
every region, every branch, every advisor — regardless of which rows are
expanded in the browser. The sheet columns are `Level`, `Code`, `Name`, `Detail`,
then the same measures as the screen (`Booked`, `Plan`, `Attainment`, `MoM`,
`Deals`, `Avg ticket`, `Share`, `Commission`, `Quality`, `Rating`, `Status`). The
status is written as a readable label, not as an internal key. The second
visible `Flat` sheet has `Code`, `Name` and the measures, one row per advisor,
no `Level`/`Detail` and no total row. It freezes `Code`/`Name`, keeps an
autofilter and fixed widths. A hidden `Report info` sheet records the layout,
period, snapshot, attribution, load id and row count.

Two layouts are generated for the `Hierarchy` sheet:

| Layout | Workbook |
|---|---|
| `report` (default) | Clone of the dense screen: a title/context band, a stacked two-row header with merged `Entity / Sales / Activity / Assessment` groups, banded and bold level rows, a ruled total row, coloured status and negative values, frozen header and identity columns (`A:D`), an autofilter on the column labels, landscape print setup and hidden gridlines. Header labels are left-aligned (Status stays centred) and every column width reserves room for the Excel/Calc autofilter button, so no filter chevron covers a label. |
| `simple` | One bold header row, autofilter, frozen header, and columns measured to their content (`autofit_rows=None`) with padding. No merged cells, colours or number formats, so it is easy to pivot. |

The workbook keeps the raw API values: money and counts are written as numbers,
attainment/MoM/share as percentage points (`95.2`), and the report layout only
changes how they are displayed (`#,##0`, `0.0"%"`, `0.0`).

Generation uses `xlspy` (`XlsbWriter`/`XlsxWriter`) in a worker thread, the same
pattern as the other workbook downloads. The drill toolbar exposes one split
**Export** control: `XLSB` (styled) is primary and `XLSB simple` (plain) is in
the menu. The API accepts `xlsx` as well for parity, but no page advertises it.
The grid context menu's **Export XLSB (styled)** entry downloads the styled
workbook.

## Cache behaviour — why Netezza stays idle

Three layers, each with an explicit invalidation boundary:

1. **Table cache** — `CachedMISRepository` holds the seeded `MIS_*` tables in
   RAM with a durable diskcache snapshot (`var/cache/mis_tables`). This
   is unchanged by the drill section.
2. **Derived RAM cache** — `ReportService` keeps hierarchy slices in a
   `TTLCache`, keyed by snapshot id, effective user scope, level, parent,
   period, `as_of` and attribution.
3. **Derived disk cache** — the same slices are persisted with `diskcache`
   (`FanoutCache`, LRU eviction, default 256 MB) under
   `var/cache/mis_derived`. A warm process answers a drill click without
   touching the tables or recomputing aggregates.

Keys include the in-memory snapshot id, so a published ETL generation can
never be mixed with older derived data. A successful refresh clears both
derived caches (`CacheCoordinator._clear_derived_caches`), and empty
`NZ_CACHE_DERIVED_DISK_PATH` disables the disk layer entirely.

| Variable | Default | Meaning |
|---|---|---|
| `NZ_CACHE_DERIVED_DISK_PATH` | `var/cache/mis_derived` | diskcache directory; empty disables persistence |
| `NZ_CACHE_DERIVED_DISK_SIZE_MB` | `256` | size limit of the derived cache |

The `/api/status` and `/api/meta` cache objects expose
`derived_disk_enabled`, `derived_disk_entries`, `derived_disk_size_bytes` and
`derived_disk_path`.

## Authorization

Scope is enforced before aggregation, never in the browser. `ReportService`
wraps the repository in `AsOfMISRepository` (when `as_of` is supplied) and
`ScopedMISRepository`. The eligible member set is derived from the masked
`MIS_FACT_ADVISOR_PERF` rows, so an out-of-scope region or branch resolves to
404 and a foreign advisor never appears even as an empty node. Report payloads
are cached per effective persona.

## Demo boundaries

- `diskcache` stores keyed values in local directories: suitable for one
  process, not a shared multi-node cache. A bank deployment should replace it
  with a shared, access-controlled cache and review persistence of scoped
  payloads.
- The structure comes from the organization dimensions at the selected
  reporting date; `as_of` clips sales to the snapshot month. A full SCD2
  restatement of every measure is intentionally left to the point-in-time
  performance API.
- The 256 MB limit and default TTL-free retention are demo values; retention
  must follow the bank's data-retention policy.
