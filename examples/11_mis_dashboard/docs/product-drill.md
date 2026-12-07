# Product drill and product × hierarchy

> Document type: CURRENT CONTRACT + DEMO BOUNDARIES
> Status: maintained
> Applies to: `examples/11_mis_dashboard`
> Production adaptation: required before deployment
> Owner: application architecture

## What these pages are

Three complementary examples extend the organization drill without changing its
repository or authorization model.

- **Product drill** (`menu → Organization → Product drill`) walks
  `Group → Subgroup → Product`. It answers which product families and products
  sell, with booked value, deals, average ticket, commission, share and MoM.
- **Product × hierarchy** (`menu → Organization → Product × hierarchy`) keeps the
  `Region → Branch → Advisor` tree and turns the measure band into a product
  mix: one booked-value column per product group plus an **All products**
  total.
- **Nested product matrix** (`menu → Organization → Nested product matrix`)
  uses the same organization tree but expands every product group into its
  subgroups. Its three-row header reads **measure → group → subgroup**:
  `Booked value (€)` spans the band, the next row carries the product groups,
  and the leaf row carries the subgroups. `Code` and `Name` span all three
  header rows and stay frozen while the product band scrolls.

All three pages use lazy one-level loading. As in the hierarchy drill, a plain
click anywhere on a region or branch name (or on its chevron) expands or
collapses that row, while drags and Shift/Ctrl-clicks keep selecting cells.
Expanding a row fetches only its direct children; sorting,
filtering and collapsing are local. Only one level is in flight per click, and
every response is cached in RAM and on disk.

## Product hierarchy

`MIS_DIM_PRODUCT` supplies the three levels:

| Level | Identity | Parent |
|---|---|---|
| `group` | `product_group` | none |
| `subgroup` | `product_subgroup` | group code |
| `product` | `product_code` | subgroup code |

Codes are stable slugs:

- group: `LOANS`, `INVESTMENTS`, `CURRENT_ACCOUNTS_ROR`;
- subgroup: `CASH_LOANS`, `MORTGAGE_LOANS`, …;
- product: the business key from `MIS_DIM_PRODUCT` (`KRED_GOT`, `INW_FUN`).

If two groups share a subgroup name, the subgroup key is prefixed with the
group slug, so the parent/child contract stays unique.

The product drill shows:

| Column | Meaning |
|---|---|
| `Code` / `Name` | product hierarchy key and label |
| `Booked` | booked sales value after cancellations, in EUR |
| `Deals` | booked transaction count |
| `Avg ticket` | Booked ÷ Deals |
| `Commission` | commission accrued on the booked sales |
| `Share` | share of the current level total; the total row is 100% |
| `MoM` | change versus the immediately preceding period of the same length |

Plans, attainment and quality are **not** repeated at product grain: plans live
on advisor performance, so applying an advisor plan to a product would invent a
target that does not exist. Use the organization drill for plan attainment.

## Product × organization matrix

Rows are organization members and columns are product groups. The matrix API
returns:

- `code`, `name`, `total` (`All products`);
- one `grp_*` column per product group, ordered by booked value across the
  scope (ties by label).

Each cell is the booked value for that organization member and product group.
The matrix includes the full catalog, so a branch with no sales in a group shows
a meaningful zero rather than dropping the column. The total row sums every
group.

Search filters the loaded organization rows and keeps ancestors visible.
Sorting by a product column reorders siblings at every expanded level, locally.
On the matrix pages Expand all loads every level in one bulk
`GET /api/product-drill/matrix/tree` request derived from the same cached
aggregation, instead of one request per region and branch (47 on the demo
warehouse). Collapse all cancels it and aborts the pending request. The plain
product drill still expands in bounded batches.

Region-rooted product pages share the hierarchy drill's **Auto-expand**
preference. The matrix responses carry the same optional `default_expansion`
policy (resolved through the region dimension), and a regional head sees their
own region open on the first load. The checkbox is remembered per report in
`localStorage`; the product drill starts at groups, so it stays hidden there.

### Nested detail and the three-row header

`detail=subgroup` keeps the same organization rows but returns one `sg_*`
column per **product subgroup** instead of one per group. Columns are ordered by
catalog-wide group value, then subgroup value, so the layout is stable at every
branch. The response also carries `header_rows`, an explicit header grid:

| Row | Content |
|---|---|
| 1 | `Code` and `Name` (both span all three rows), `Booked value (€)` spanning the product band |
| 2 | `All products` (spans rows 2–3), then one cell per product group spanning its subgroups |
| 3 | one leaf cell per product subgroup, sortable |

The header cells use `colspan`/`rowspan`, `numeric`, `sticky` (`code`/`name`) and
`sort` (a column key). `static/product-views.js` renders that contract
generically; a different backend could return a different header grid without
frontend changes. Group and subgroup zero columns remain visible for the same
reason as in the group matrix.

The nested page is deliberately a separate menu entry rather than a toggle:
the group matrix stays compact, while the nested matrix is the wide,
three-level-header example.

## Aggregation ownership

The frontend treats every row as an **opaque backend result**. It does not
derive a parent row from its children, and it does not reconcile the two:

- `pvRender` writes `row.cells[key]` exactly as returned by the level endpoint;
- expanding a node (`pvLoadChildren`) only appends child rows below it and
  never rewrites the parent cells;
- the total row is `root.total.cells`, not a client-side sum;
- Flat mode lists leaf rows only and creates no aggregate rows;
- the XLSB exports and clipboard copy read the same API cells.

This is intentional. A group row may execute advanced logic against a
different table or database than the children below it, and its values do not
have to equal the sum of those children. For the product drill the extension
point is `_level_metrics(cache, level, selected, from_ym, to_ym)` in
`app/services/product_drill.py`: the `level` argument lets a deployment return
group metrics from another source while keeping the row/column contract. The
matrix levels are independent `build_level` responses in the same way; a
region row can be replaced with a different aggregation without touching
`static/product-views.js`.

`tools/visual_check.py` guards this contract by intercepting a group response
with deliberately impossible parent values, expanding the group, and checking
that the parent row is still displayed verbatim and the total row is not
recalculated from the loaded children.

## API

`GET /api/product-drill?level=group|subgroup|product&parent=CODE&from=YYYY-MM&to=YYYY-MM&as_of=YYYY-MM-DD&attribution=historical|current`

`parent` is required for `subgroup` (a group code) and `product` (a subgroup
code). The response envelope matches the organization drill: `level`, `parent`,
`columns`, `groups`, `rows`, `total`, `period`, `comparison`, `freshness` and
`reporting_context`, plus `default_expansion` (disabled at product-group roots).

`GET /api/product-drill/tree?from=&to=&as_of=&attribution=`

The bulk tree reads the product dimension and booked sales once and returns
`rows` (groups) plus `levels` keyed by `group:CODE` and `subgroup:CODE`. Flat
and Expand all use it instead of issuing one request per subgroup; a 10k-product
catalogue is still a single server pass.

`GET /api/product-drill/matrix?level=region|branch|advisor&parent=CODE&detail=group|subgroup&from=&to=&as_of=&attribution=`

`parent` follows the same rules as the organization drill (`region` code for
`branch`, `branch` code for `advisor`). `detail=group` is the default and
returns `grp_*` columns. `detail=subgroup` returns `sg_*` columns plus
`header_rows` for the three-row header. Both responses carry `code`, `name` and
a `total` cell keyed `total`; the matrix never emits a foreign organization row.

The matrix tree endpoint (`GET /api/product-drill/matrix/tree`) returns the same
contract for every organization level and also carries the root `rows`.

The matrix level response also carries `default_expansion`, resolved exactly as
in the organization drill: `REGIONAL_DIRECTOR`/`AREA_MANAGER` users with a
region get `{"enabled": true, "level": "region", "codes": ["<region code>"],
"reason": "region_scope"}` on the region root; every other level, role or
scope gets `enabled: false`. The cache key includes the role/region component
because the policy is embedded before caching.

`GET /api/product-drill/export/xlsb?layout=report|simple` and
`GET /api/product-drill/matrix/export/xlsb?detail=group|subgroup&layout=report|simple`
build the complete leaf table server-side from the same cached tree. `report`
mirrors the Flat sheet (title, subtitle, frozen identity columns, number
formats, status colours); `simple` is a plain filterable table for pivoting.

The endpoints inherit the authenticated cookie dependency. The repository is
wrapped by `ScopedMISRepository` for non-analyst personas, so a branch director
only sees their branch and advisor sales; the matrix never emits a foreign
organization row.

## Caching

`ReportService` keys product payloads by:

```
("product",        version, snapshot, scope, level, parent, from, to, as_of, attribution)
("product-tree",   version, snapshot, scope, from, to, as_of, attribution)
("product-matrix", version, snapshot, scope, level, parent, detail, from, to, as_of, attribution)
("product-matrix-tree", version, snapshot, scope, detail, from, to, as_of, attribution)
```

The same `TTLCache` and `DerivedDiskCache` used by the hierarchy drill persist
the slices, and `CacheCoordinator` clears both when a new generation is
published. A warm restart serves the first click without querying Netezza.

## Frontend notes

- `static/product-views.js` contains all three views. They share the lazy tree,
  sorting, filtering, cell selection, export and expand/collapse code; the
  difference is the API endpoint, level map, columns and — for the nested
  matrix — the `header_rows` grid.
- The dense table reuses `.drill-report`, `.dgrid-*` and `.drill-row-*`, so the
  page stays visually identical to the hierarchy drill. Product tables also
  support spreadsheet-style selection: drag a range, Shift-click to extend,
  use arrow keys, Ctrl+A, Ctrl+C with headers, Escape to clear, or the
  right-click Copy/Select all/Clear menu.
- `Compact`, `Comfortable`, `Soft` and `Flat` are available on every product page.
  Compact/Comfortable keep the lazy tree; `Soft` is the same grouped tree in a
  roomier, rounded skin with zebra rows and no vertical cell rules; Flat expands
  the tree once, lists only leaf rows (products or advisors) with a row-number
  gutter and column letters, and hides Expand/Collapse. The choice is saved in
  `localStorage`.
  The Flat sheet uses the same `GridSelectionController` and `FlatColumnTools`
  as the hierarchy drill: Ctrl+Arrow edge jumps, drag grips (or `Alt+←/→` on
  the focused grip) to reorder columns, and per-column type badges. The funnel
  opens an Excel-style AutoFilter value list — search, tri-state
  `(Select all)`, `Deselect all`, `Clear filter`, `Custom filter…`, per-value
  checkboxes with row counts, `Apply`/`Cancel`. `Custom filter…` has an operator
  menu (contains, equals, does not equal, begins/ends with, greater/less than,
  between) instead of requiring typed syntax; numeric and date columns also get
  `Number filters…`/`Date filters…` with Between, Today, This month, This
  quarter and Last 12 months. Right-clicking a cell offers `Filter by “value”`
  and `Exclude “value”`. The `⋮` header menu sorts, filters, hides, freezes up
  to that column and autofits; the header edge resizes columns. Every product
  report has its own saved layouts (column order, widths, filters, multi-key
  sort, hidden columns, frozen prefix, panel mode and search). The toolbar
  picker switches between named layouts, can mark one as the report default,
  and always offers the built-in `Default`/`Clean`; `Link` copies a shareable
  URL and `JSON`/`Import` exchange a layout file. See
  [`flat-preferences.md`](flat-preferences.md).
- The nested matrix fixes each header row at 21px so the sticky offsets match
  the three `rowspan`/`colspan` levels. `Code` and `Name` remain frozen; the
  measure band, group row and subgroup row scroll together. Group starts carry
  a heavier rule than subgroup boundaries, so the vertical grid mirrors the
  grouping depth.
- The shared **Export** control downloads the complete leaf table as styled
  `XLSB` or plain `XLSB simple`; the workbook adds `Group`/`Subgroup` (product
  drill) or `Region`/`Branch` (matrix) context columns so the Flat path is not
  lost. Numbers stay raw and column labels include the full
  `Group · Subgroup` context. In Flat, the styled download mirrors the active
  layout: column order, widths, hidden columns, value filters, multi-key sort,
  frozen prefix and search are sent as a validated `flat`/`flat_q` query pair
  and applied to the sheet. The engine compares the same rendered labels the
  sheet's value list stores (`2 216 953`, `86,6%`), keeps blanks last in both
  directions, follows Polish collation for text and limits search to identity
  text plus the group/subgroup (or region/branch) path. `XLSB simple` remains
  the complete, unfiltered table.
- Flat loads all levels once through `/api/product-drill/tree` (product drill)
  or `/api/product-drill/matrix/tree` (matrices), then virtualises the body:
  only the visible window of rows is in the DOM, so a 10k-row sheet scrolls and
  filters without mounting 10k × column cells. Older deployments without the
  tree endpoint fall back to batches of four. Collapse all cancels an expansion
  immediately.

## Demo boundaries

- Product plans and product-level targets are out of scope; the hierarchy drill
  remains the plan/attainment view.
- The matrix measures booked value only. Deals or commission by product group
  would need an additional column family and a wider export contract.
- Product groups with zero sales remain in the matrix header by design; a
  production deployment may prefer a period-specific catalog instead.
