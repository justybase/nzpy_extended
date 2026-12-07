# MIS Dashboard — retail sales network (FastAPI + Netezza example)

A complete example of an MIS-style (Management Information System) reporting
dashboard for a bank's retail sales network. Built with **FastAPI**,
**nzpy_extended**, **cachetools** and **xlspy** (XLSB/XLSX export; the UI
advertises XLSB styled and XLSB simple).

Everything is in English: table names, columns, menu items, labels and the
sample data (Irish cities and names).

> Classification: CURRENT EXAMPLE + DEMO BOUNDARIES
> Production use: adaptation and security review required
> Documentation index: [`docs/index.md`](docs/index.md)

## Architecture (professional FastAPI layout)

The app follows the layered structure used in real FastAPI projects — thin
routes, business logic in services, data access behind a repository interface:

```
main.py                        app factory + lifespan wiring
app/
├── api/
│   ├── deps.py                dependency injection (services from app.state)
│   └── routes/                thin HTTP layer
│       ├── pages.py           GET / (frontend)
│       ├── meta.py            GET /api/meta
│       ├── reports.py         GET /api/report/{id}
│       ├── temporal.py        point-in-time, hierarchy, league, quality APIs
│       ├── drill.py           GET /api/drill/{id}/{target} (row drill-down)
│       ├── exports.py         GET /api/export/... (xlsx/xlsb)
│       ├── cache.py           POST /api/cache/refresh
│       ├── auth.py            JWT login/logout endpoints
│       └── status.py          GET /api/status
├── services/                  business logic
│   ├── reporting.py           report definitions + pure-Python aggregations
│   ├── cache_coordinator.py   ETL version polling + cache invalidation
│   ├── report_service.py      orchestration + report payload TTLCache
│   ├── ledger_service.py      sales ledger: server-side pagination/filtering
│   ├── people_service.py      advisor panels + cumulative personal views
│   ├── temporal_service.py    DTD/MTD/PMTD/MoM/YTD/YoY + temporal hierarchy
│   ├── session_service.py     effective persona resolution + scope metadata
│   ├── auth_service.py        JWT lifecycle and tester persona switching
│   ├── fake_ldap.py           in-process LDAP-like demo directory
│   └── export_service.py      xlspy workbook generation
├── repositories/              data access
│   ├── base.py                MISRepository interface (ABC)
│   ├── cached.py              RAM cache + durable diskcache snapshot coordination
│   ├── disk_snapshot.py     atomic diskcache generation snapshots and lazy slices
│   ├── temporal.py            as-of cut-off + current/historical attribution
│   └── scoped.py              row-level role masking (ScopedMISRepository)
├── schemas/                   Pydantic response models
├── core/                      settings, logging, role model (roles.py)
└── db/                        Netezza connection pool factory
```

Plus `tools/visual_check.py` — browser-based layout checks (Playwright).

Services depend only on the `MISRepository` interface, so the storage backend
can be swapped — the unit tests use a tiny in-memory `FakeRepository` and
never touch a database (`tests/test_report_service.py`).

## Important async boundary warning

`async def` does **not** make the code inside it non-blocking. A synchronous
diskcache call, `open()`/`Path.read_text()`, XLSX/XLSB generation, `time.sleep()` or
a large pure-Python aggregation inside an `async def` route or service still
blocks the one event loop that serves other requests. The application may look
asynchronous while concurrent requests quietly queue behind one slow report.

Use `await` for genuinely asynchronous driver operations. Move unavoidable
synchronous I/O or CPU-heavy work to a bounded worker pool, for example:

```python
async def build_report() -> dict[str, object]:
    return await asyncio.to_thread(build_report_sync)
```

For a normal synchronous FastAPI route, FastAPI can use its thread pool; that
does not happen automatically when the route is declared `async def`. Use
`await asyncio.sleep(...)` instead of `time.sleep(...)`, keep background tasks
as explicit references, and cancel **and await** them during shutdown. For
large report datasets, prefer database aggregation/pushdown or a dedicated
bounded worker rather than creating an unbounded number of threads. The full
boundary checklist and examples are in
[`docs/async-boundaries.md`](docs/async-boundaries.md).

## Developer documentation

The implementation map and extension rules are in
[`docs/implementation-guide.md`](docs/implementation-guide.md). Use it when
adding reports, endpoints, tables, roles or cache behaviour. Domain-specific
references are kept separate:

- [`docs/index.md`](docs/index.md) — documentation map and source-of-truth
  rules;
- [`docs/data_dictionary.md`](docs/data_dictionary.md) — table grain, keys,
  columns and relationships;
- [`docs/erd.md`](docs/erd.md) — entity relationship diagram;
- [`docs/cache.md`](docs/cache.md) — ETL publication, cache lifecycle and
  operational runbook;
- [`docs/authentication.md`](docs/authentication.md) — login flow, roles and
  authorization contract;
- [`docs/contracts/README.md`](docs/contracts/README.md) — generated API and
  data contracts;
- [`docs/adr/README.md`](docs/adr/README.md) — architecture decision records;
- [`docs/production-adaptation.md`](docs/production-adaptation.md) — bank
  environment decisions and required evidence;
- [`docs/async-boundaries.md`](docs/async-boundaries.md) — async/sync boundary
  warning and implementation checklist;
- [`docs/hierarchy-drill.md`](docs/hierarchy-drill.md) — the drill report,
  its one-level API and the diskcache layer;
- [`docs/progress-gallery.md`](docs/progress-gallery.md) — the twelve progress
  treatments, their accessibility rules and the extension recipe;
- [`docs/operations.md`](docs/operations.md) — startup, failure and recovery
  runbook.

This repository contains a runnable example, not a production approval. Demo
identity, credentials, seed data, default secrets, local diskcache persistence and
single-process assumptions are explicitly marked in the linked documentation.

## Features

| Area | Reports |
|---|---|
| Sales | Loans, Investments, Insurance, Current accounts (ROR), Savings accounts, Term deposits |
| Balances | ROR balances, savings/deposit/portfolio balances (month-end snapshots) |
| Clients | Acquisition & churn, product penetration (cross-sell) |
| Marketing | Campaign effectiveness (reach, response, conversion, ROI) |
| Sales force | Advisor performance panels (person picker + vertical profile, scores, ratings) |
| Daily MIS | **Point-in-time performance** with DTD, MTD, PMTD, MoM, YTD and YoY |
| Organization | **Hierarchy drill** — a persistent Region → Branch → Advisor tree beside a stacked-header measure grid, with lazy one-level loading, Compact/Comfortable/Excel-style Flat densities, browser-side custom columns, optional default expansion for region heads and a disk-backed derived cache |
| Organization | **Product drill** — lazy Group → Subgroup → Product tree with booked value, deals, average ticket, commission, share and MoM |
| Organization | **Product × hierarchy** — the organization tree with one booked-value column per product group, for cross-tab product-mix analysis |
| Organization | **Nested product matrix** — the same organization tree with a three-level header (measure → group → subgroup), one booked-value column per product subgroup, and frozen Code/Name columns |
| Motivation | Guardrailed **Champions League** for advisors and branches |
| Governance | Data freshness, reconciliation, continuity, uniqueness and integrity checks |
| Personal | **My branch** (branch manager) and **My results** (advisor) — cumulative sales within the month vs plan and vs previous month |
| Personal | **Daily brief** — your results + top network KPIs on one print-ready A4 page |
| Access | **JWT login + fake LDAP** — role-based scope enforced on the backend, with a tester-only persona switcher |
| Detail | **Sales ledger** — the full sales list with server-side pagination, free-text search, filters and sorting |
| Examples | **Progress gallery** — twelve treatments for plan attainment: battery, bars, segments, dots, signal, ring, gauge, bullet, heat, threshold band, status chip and thermometer |
| Overview | KPI cards, plan attainment, decision insights and charts across the whole network |

Each report page offers:

- **Synthetic summary** — monthly aggregates with MoM (month-over-month) deltas
- **Analytic breakdown** — drill-down by branch / region / advisor / product / channel / campaign
- **Row-level drill-through** — click any row of the analytic table to dig in:
  region → its branches, branch → its advisors, advisor → its individual sales
  (each drill view is also downloadable as XLSB)
- **Charts** - trends, shares (doughnut), regional comparisons, top-N rankings (Chart.js)
- **Downloads** - every table as **XLSB**, in the styled `report` layout or the
  plain filterable `XLSB simple` layout (generated on the backend with `xlspy`,
  including a hidden "Report info" sheet), and every chart as **PNG or PDF**
  (generated client-side straight from the rendered Chart.js canvas, including
  an "All charts (PDF)" pack in the toolbar). The toolbar exposes one **Export**
  button with a download icon; the split menu appears only when both layouts
  are available.
- **Cell selection** - every table is a spreadsheet surface: drag a rectangle,
  Shift-click to extend, use arrows (including `Ctrl+Arrow` edge jumps in Flat),
  `Ctrl+A`, `Ctrl+C` with headers, Escape, or the right-click Copy/Select
  all/Clear menu. The same mechanics drive the ordinary report tables, the
  ledger and the dense drill grids.

Report KPIs also expose a comparable previous period, optional target and
status (`good`, `warning`, `critical`), while the Overview adds a short,
deterministic action-oriented insight list. The period toolbar supports
presets (last 3 months, last 12 months and year to date) and report context is
kept in the URL.

## Point-in-time reporting: what `as_of` means

The canonical open-period example is **2026-08-15**. It contains activity from
1–15 August and never silently includes 16–31 August. The exact snapshot,
source watermark, load id, reconciliation status and hierarchy attribution are
visible in the UI and returned by the API.

| Code | Definition |
|---|---|
| DTD | selected day's activity versus the immediately preceding snapshot day |
| MTD | 1st calendar day of the month through `as_of` |
| PMTD | the matching day range in the preceding month |
| MoM | last fully closed month versus the preceding fully closed month |
| YTD | 1 January through `as_of` versus the matching prior-year range |
| YoY | current MTD versus the matching month/day one year earlier |

Monthly plans are independent of the result they measure: demo targets use
preceding-month history, seasonality and deterministic noise. Plan pacing and
the month-end forecast use business days; MTD itself remains a calendar range.

### Temporal organization

`MIS_DIM_ORG_ASSIGNMENT` is a type-2 slowly changing dimension at advisor
assignment grain. The seed includes several transfers, including `P0037` on
2026-08-08. The structure switch demonstrates two legitimate reporting views:

- **Historical** keeps an event in the branch/region valid on its activity date.
- **Current at snapshot** restates the selected history to the assignment valid
  on `as_of`.

Attribution happens before row-level authorization. A manager therefore sees
only the reporting units in their permitted scope after the chosen attribution.
Network totals remain equal between the two modes; organizational subtotals may
differ.

### Champions League with guardrails

The league score is deliberately explainable: plan attainment 50%, PMTD
momentum 20%, quality 15% and activity 15%. Attainment is capped at 120% for
scoring. Qualification requires at least 10 booked sales and quality of at
least 80/100. The UI exposes the formula, qualification and badges rather than
turning a single large transaction into an opaque contest. Advisors see their
scoped rows and position; managers and analysts can inspect their full
authorized table. No public "worst performer" board is produced.

### Sales ledger — very large analytics with pagination

`Sales ledger` (menu → Detail) pages through the **full sales list** (192k+
rows) with server-side pagination, free-text search (customer, branch,
advisor, product, channel, status), exact filters (product group, channel,
status) and column sorting. The backend joins the cached tables once (keyed on
the cache snapshot) and filters/sorts/paginates in memory — a page loads in
~40 ms after the first join. The filtered set (up to 100k rows) is
downloadable as styled or plain XLSB.

### Advisor performance panels

`Advisor performance` (menu → Sales force) offers a person picker with an
"active only" toggle and a vertical layout per advisor: profile card (avatar
initials, role, branch/region/city, hire date, tenure, status), a rating badge
(1–5), score cards (sales, conversion, quality, activity), plan-attainment
and score trend charts, and a monthly ratings table (plan vs achieved,
attendance %, rating, note) - downloadable as styled or plain XLSB. The selected
`as_of` snapshot cuts current-month achieved sales and hides future rating
months. Data comes from the new `MIS_FACT_ADVISOR_PERF` table.

### Daily brief — one printable A4 page

`Daily brief` (menu → My views) combines **My results / My branch** (scope
toggle) with the top **network KPIs** (sales in period, loan volume, clients
acquired, campaign ROI) into a single page: header, KPI cards (MTD, plan,
attainment, vs previous month, daily average, run-rate to plan), the
cumulative chart and the day-by-day table, with a generated/footer strip.
The **Print / PDF** button uses `@media print` CSS (A4 portrait, sidebar and
controls hidden) — exactly what prints is what you see.

### Hierarchy drill — the classic drill, kept warm on disk

`Hierarchy drill` (menu → Organization) presents Region → Branch → Advisor
inline in one compact table: the hierarchy columns stay pinned on the left, the
measure columns are grouped under a two-level stacked header, and rows
expand/collapse in place - the familiar BI drill path without the heavy client.
One click fetches exactly one level: child rows appear directly below their
parent, while sorting, search and expand/collapse stay local. The table carries
booked value, plan, attainment, MoM, activity and quality at every grain, with a
total row in the grouped densities. A `Compact` / `Comfortable` / `Soft` / `Flat` switch changes
presentation without leaving the report, and the choice is remembered: `Soft`
is the softer, roomier skin for the same grouped table (rounded frame, no
vertical rules, zebra rows), while `Flat`
is an Excel-style sheet with row numbers, column letters and a virtualised body
so only the visible window of a long hierarchy is in the DOM. Flat ignores the
tree: it shows every leaf (advisor) with no region, branch or total rows, loaded
in one bulk request.

Cells, whole rows and whole columns can be selected; `Ctrl+C` copies the block
with its column headers, and the context menu offers copy, expand/collapse,
find, clear selection and **Export XLSB (styled)**. Header
tooltips explain each business measure, and a quiet legend below the grid spells
out the status bands and the Progress gauge.

An **+ Column** builder adds browser-side formulas over the numeric columns
(`[Booked] / [Plan] * 100`, subtraction, brackets, parentheses). Typing `[`
opens a column picker, and Number / Percent / EUR / Integer / Thousands (÷1000)
formats cover the common ad-hoc views. These columns never reach the backend
and are not part of the XLSB exports; they are saved with the UI state. The
**Export** split button offers two XLSB downloads that render the complete
authorized hierarchy (including collapsed nodes) server-side with `xlspy`: the
styled report clones the screen (stacked header, level banding, frozen identity
columns, coloured status), while `XLSB simple` is one filterable table with
autosized columns. Both workbooks add a second **Flat** sheet with advisor rows
only, plus a hidden "Report info" sheet with the load context.

For region-scoped heads, the initial hierarchy can open automatically. The
backend returns an optional `default_expansion` policy (`region` + code), and
the browser fetches that first level before painting, so the page never flashes
a collapsed tree. The demo login `regional.west` / `Demo-West-2026!` opens
**West Region** with its branches; `regional.director` does the same for North.
An **Auto-expand** checkbox appears only when the policy is enabled and is
remembered in `localStorage`; clearing it keeps the next visit collapsed.
Other roles see no control. The policy and extension points are documented in
[`docs/hierarchy-drill.md`](docs/hierarchy-drill.md).

Each slice is cached in RAM and persisted with `diskcache`, keyed by the active
data generation and the effective user scope. A restart therefore needs no
Netezza query and no recomputation to serve the first drill click. The full
contract is in [`docs/hierarchy-drill.md`](docs/hierarchy-drill.md).

### Product drill and product matrices

Three complementary pages live next to the organization drill:

- **Product drill** walks Group → Subgroup → Product with the same lazy
  one-level API and dense table language. It shows Booked, Deals, Avg ticket,
  Commission, Share and MoM, supports local search/sort and Expand all/Collapse
  all, and exports the complete leaf table to **XLSB** or **XLSB simple**.
- **Product × hierarchy** keeps the Region → Branch → Advisor tree but replaces
  the standard measure band with one booked-value column per product group plus
  an **All products** total. Every cell is scoped to the signed-in
  organization; sorting any product column reorders siblings locally.
- **Nested product matrix** uses the same scoped organization tree and splits
  every product group into its subgroups. Its three-row header reads
  **measure → product group → product subgroup**; Code and Name span the header
  and stay frozen while the product band scrolls. The header is delivered as a
  `header_rows` grid (`colspan`/`rowspan`/`sort`/`sticky` cells), so the
  frontend renderer is not tied to a fixed column count.

All three pages use the same disk-backed derived-cache pattern as the hierarchy
drill and inherit role scoping from the masked repository. The contract is in
[`docs/product-drill.md`](docs/product-drill.md).

The shared toolbar is rendered by one template for the drill and all product
pages: search, hint, `+ Column`, density switch, saved-layout picker (Flat) and
Expand/Collapse. Region-rooted product matrices also show **Auto-expand** when
the API returns a `default_expansion` policy for the signed-in user (the product
drill starts at groups, so the control stays hidden there). `+ Column` opens the
same browser-only formula builder as the hierarchy drill; product formulas are
stored per report, and calculated columns are visible in both grouped and Flat
densities but excluded from saved layouts and XLSB links.

Each product page also offers `Compact`, `Comfortable`, `Soft` and `Flat` density.
`Soft` is the same grouped table in a roomier, rounder skin (no vertical rules,
zebra rows); Flat loads every level in one bulk `GET /api/product-drill/tree` (or the matrix
`/tree`) request, lists only leaf rows (products or advisors) in an Excel-style
sheet with row numbers and column letters, and disables Expand/Collapse. The
body is virtualised: a 10k-row sheet keeps only the visible window in the DOM.
Product tables support spreadsheet cell selection: drag a range, Shift-click,
use arrow keys, Ctrl+A/Ctrl+C with headers, Escape, or the right-click
Copy/Select all/Clear menu. All Flat sheets share one mechanics module with the
hierarchy drill, including Ctrl+Arrow edge jumps, drag-to-reorder column grips
and per-column funnel filters. The shared **Export** control downloads the
complete leaf table as styled `XLSB` or plain `XLSB simple`.

In Flat, the toolbar's **Panel** toggle switches from the table to a
newspaper-style record view: one row at a time, with every column shown as a
label/value pair arranged in several columns. **First / Prev / Next / Last**
and the left/right arrow keys (Home/End jump to the ends) walk the same
filtered, sorted and reordered Flat snapshot. The funnel in each field edits
that column's filter, the label above it sorts, and switching back to
**Table** returns to the Excel-style sheet. The choice is remembered per
browser.

Flat layouts are durable and personal: column order, funnel filters, sort and
the `Freeze` choice for `Code`/`Name` can be saved under several names for each
report. One saved layout can be marked as the report default so it opens
automatically, while the built-in `Clean`/`Default` always returns to the
original order with no filters and frozen columns. Layouts are stored per
signed-in user and report in `var/cache/mis_preferences` (diskcache), not in
Netezza. See [`docs/flat-preferences.md`](docs/flat-preferences.md).

Every row is backend-owned. The frontend never sums children into a parent, so
a group row can use another table/database and does not need to reconcile with
its descendants. `_level_metrics` in `app/services/product_drill.py` is the
level-aware extension point; matrix levels are independent responses too.

### Progress gallery — twelve ways to show the same signal

`Progress gallery` (menu → Examples) is a compact visual reference for plan
attainment. The **Live preview** table loads the same scoped Region-level
attainment as the hierarchy drill for the selected period, and the **Method**
selector switches only the presentation: battery, solid bar, segmented bar, dot
matrix, signal bars, ring, gauge, bullet with a 100% target tick, heat tile,
threshold band, status chip or thermometer. The choice is kept in
`localStorage` under `mis.progressMethod.v1`.

Every treatment follows the hierarchy-drill thresholds (`Below plan` < 95%,
`Watch` 95–99.9%, `On plan` ≥ 100%) and keeps the numeric percentage visible,
so colour and shape are never the only signal. The gallery cards use
illustrative values (82.6%, 97.4%, 104.8%) to show all three bands at once; the
preview table uses live data. The graphics are plain CSS and inline SVG, so the
page needs no chart library, API change or export change.

The method registry is `PROGRESS_METHODS` in `static/app.js`; each entry owns
one small DOM renderer. Adding a treatment is a registry entry plus a CSS
block — both the live preview and the gallery pick it up automatically. The
contract and accessibility notes are in
[`docs/progress-gallery.md`](docs/progress-gallery.md).

### Number formatting (Polish / English)

Tables, KPI cards, custom columns and chart labels use `Intl.NumberFormat`.
The project default is **Polish**: non-breaking-space thousands and comma
decimals (`1 234 567,89`). Change `NUMBER_LOCALE_DEFAULT` at the top of
`static/app.js` to another locale if a deployment needs a different default.

The topbar **Format** selector offers:

- **Polski** — `1 234 567,89`, `95,2%`;
- **English** — `1,234,567.89`, `95.2%`;
- **Auto (browser)** — `pl*` browser languages map to `pl-PL`, `en*` to
  `en-IE`, anything else falls back to `NUMBER_LOCALE_DEFAULT`.

The choice is stored in `localStorage` under `mis.numberLocale.v1` and applies
to the next rendered page immediately. XLSB exports keep locale-neutral raw
numbers so Excel can apply its own regional settings; the display format is a
browser concern.

### Authentication and role-based access

The dashboard uses JWT authentication backed by a deterministic, in-process
fake LDAP service. The JWT is stored in an `HttpOnly`, `SameSite=Lax` cookie;
the browser never receives the token in JSON. Data endpoints return **401**
without a valid token. The root page and static assets remain public so the
login screen can load.

The complete role matrix, demo credentials and security notes are in
[`docs/authentication.md`](docs/authentication.md). The short version is:

| Role | Access |
|---|---|
| MIS SQL developer | full MIS read access, global quality and cache refresh |
| Network head | full business-data read access and global quality view |
| Regional director | one region and its branches/advisors |
| Branch director | one branch and its advisors |
| Customer advisor | own results and own branch aggregates |
| HQ full access | full application access, including quality and cache refresh |
| Application developer / tester | demo access plus switching to any seeded persona |

The scope is enforced in the service and repository layers, not just hidden in
the UI. The tester's source identity stays in the signed token while the
selected effective persona controls business-data visibility.

**The MIS report pages are masked too.** A `ScopedMISRepository` wraps the
cached tables and filters the fact rows (sales, balances, client movement,
campaign results, plans, advisor performance) by the signed-in user's scope —
so overview, all sales reports, the sales ledger, drill-downs and every
XLSB export show only that user's data (report payloads are cached per
user). A branch manager's Loans report contains just their branch; an
advisor's ledger only their own sales; drilling into a foreign branch returns
no rows. The report subtitle notes "data scoped to your …" when masking is
active.

### My branch / My results — cumulative within the month

Two role-oriented views (menu → My views) for a branch manager and an
individual advisor. Pick your branch/advisor and a month: day-by-day
**cumulative** sales within the month, a prorated cumulative **plan** line
(business-day pacing when `as_of` is supplied) and the **previous month's** cumulative at the
same point — as KPIs (MTD, plan, attainment %, vs previous month), a three-
series line chart and a day table. Plans come from `MIS_FACT_BRANCH_PLAN`
(branch plan = sum of its advisors' plans) and `MIS_FACT_ADVISOR_PERF`.

## Caching — why Netezza is barely queried

The user-facing requirement is: *do not query Netezza for every click*. The
application keeps ordinary MIS tables in a bounded process-local LRU cache,
with a durable diskcache snapshot used to survive process restarts, and uses the
ordinary `MIS_CONTROL_DATASET_LOAD` table only as a freshness signal.
The larger `MIS_FACT_PERFORMANCE_SNAPSHOT` remains lazy: an equality predicate
on `snapshot_date` is pushed to Netezza and only that slice is cached.

At startup the application first validates and restores the latest complete
diskcache snapshot into RAM. If its `PUBLISHED` `version_no` and `load_id` match
the control table, no dataset table is read. If the snapshot is missing, older
or invalid, all eager tables are loaded into a new keyed generation and written
to `diskcache`; the small `tables:active` pointer is moved only after the whole
generation is present. Lazy slices and all derived report/people/ledger/temporal
caches are then cleared. The existing **Reload data** button uses the same path.

Derived hierarchy-drill slices get a second durable layer (`diskcache` under
`var/cache/mis_derived`), keyed by the active generation and effective persona,
so a warm process serves the first drill click from local files. The refresh
path clears it together with the other derived caches.

If the control table or a refresh is unavailable, the last complete dataset
continues to serve and the API/sidebar mark it as `stale`. After 24 hours
without any successful freshness confirmation, the same warning is also
raised. If diskcache cannot be written, the fresh RAM generation remains usable
and the persistent-cache error is exposed in status. The default snapshot path is
`var/cache/mis_tables`; it can be changed or disabled with
`NZ_CACHE_DISK_PATH`.

Tunables (environment variables):

| Variable | Default | Meaning |
|---|---|---|
| `NZ_CACHE_TTL_TABLES` | `86400` | cache retention/status window in seconds |
| `NZ_CACHE_TTL_REPORTS` | `120` | report payload cache TTL in seconds |
| `NZ_CACHE_CONTROL_POLL_SECONDS` | `300` | polling interval for the small control table |
| `NZ_CACHE_MAX_UNCONFIRMED_SECONDS` | `86400` | stale-warning threshold |
| `NZ_CACHE_DATASET_NAME` | `MIS_DASHBOARD` | logical ETL dataset name |
| `NZ_CACHE_CONTROL_TABLE` | `MIS_CONTROL_DATASET_LOAD` | ordinary control table name |
| `NZ_CACHE_DISK_PATH` | `var/cache/mis_tables` | durable local snapshot; empty disables it |
| `NZ_CACHE_DERIVED_DISK_PATH` | `var/cache/mis_derived` | diskcache directory for hierarchy-drill slices; empty disables it |
| `NZ_CACHE_DERIVED_DISK_SIZE_MB` | `256` | size limit of the derived disk cache |
| `NZ_CACHE_PREFERENCES_DISK_PATH` | `var/cache/mis_preferences` | per-user Flat layouts; empty disables saves but keeps `Clean` |
| `NZ_CACHE_PREFERENCES_DISK_SIZE_MB` | `16` | size limit of the Flat layout store |

## Setup

Connection uses the standard `NZ_DEV_*` variables (same as the driver tests):

```bash
export NZ_DEV_HOST=127.0.0.1
export NZ_DEV_PORT=5480
export NZ_DEV_DATABASE=JUST_DATA
export NZ_DEV_USER=admin
export NZ_DEV_PASSWORD=password
```

Install dependencies:

```bash
pip install -r requirements.txt
```

Create and seed the tables in JUST_DATA (drops and recreates all `MIS_*` tables):

```bash
python seed.py            # full dataset (~190k sales rows, ~20 s)
python seed.py --rows 10  # scaled-down dataset for quick tests
```

Start the dashboard:

```bash
python main.py            # http://0.0.0.0:8481
```

Open <http://localhost:8481>.

Run the unit tests (no database needed — fake repository):

```bash
python -m pytest tests/ -q
```

Browser-based visual checks (Playwright + headless Chromium) — screenshots
land in `tools/screenshots/`, any layout regression fails the run:

```bash
pip install playwright && python -m playwright install chromium
python tools/visual_check.py           # needs the server running
```

It checks the login flow, overview, point-in-time performance, Champions
League, data-quality gate, daily brief (including print emulation), responsive
layouts and the tester role switcher.

## Data model (JUST_DATA)

Star schema, all names in English:

- `MIS_DIM_REGION` / `MIS_DIM_BRANCH` / `MIS_DIM_ADVISOR` — the sales network
  (6 regions, 41 branches across Ireland, ~260 advisors)
- `MIS_DIM_PRODUCT` — 21 products in 6 groups: Loans, Investments, Insurance,
  Current accounts (ROR), Savings accounts, Term deposits
- `MIS_DIM_CHANNEL` — Branch, Mobile app, Internet banking, Call center,
  Telemarketing, External agent
- `MIS_DIM_CAMPAIGN` — 40 marketing campaigns
- `MIS_FACT_SALES` — the sales list (booked/cancelled, amount, commission,
  advisor, channel, anonymised customer)
- `MIS_FACT_BALANCES` — month-end balance snapshots per branch/product
- `MIS_FACT_CUSTOMER_MOVEMENT` — monthly acquisition / churn / penetration
- `MIS_FACT_CAMPAIGN_RESULTS` — campaign contacts / responses / conversions / cost
- `MIS_FACT_ADVISOR_PERF` — monthly advisor plans, KPI scores (0–100) and 1–5 ratings
- `MIS_FACT_BRANCH_PLAN` — monthly branch plans (sum of its advisors' plans)
- `MIS_DIM_USER` — legacy scoped users plus seven named authentication personas for role-based access
- `MIS_DIM_DATE` — reporting calendar with calendar/business-day attributes
- `MIS_DIM_ORG_ASSIGNMENT` — temporal advisor → branch → region history (SCD2)
- `MIS_FACT_PERFORMANCE_SNAPSHOT` — daily activity and accumulating MTD mart
- `MIS_AUDIT_SNAPSHOT_LOAD` — source watermark, row count and reconciliation gate
- `MIS_CONTROL_DATASET_LOAD` — published ETL version and freshness contract

The production-style Netezza CTAS/window-function pattern is documented in
`sql/reporting_mart.sql`. `seed.py` loads a Python reference implementation of
the same mart so database-free tests and the Netezza demo share one deterministic
expected result. This also makes it possible to compare SQL output against an
independent oracle in integration tests.

The complete table-level documentation is in
[`docs/data_dictionary.md`](docs/data_dictionary.md), with the relationships
visualized in [`docs/erd.md`](docs/erd.md). The ETL publication and cache
contract is in [`docs/cache.md`](docs/cache.md).

Data is generated deterministically (fixed RNG seeds), so every `seed.py` run
produces identical numbers.

## API

| Endpoint | Description |
|---|---|
| `GET /` | dashboard UI |
| `POST /api/auth/login` | authenticate against fake LDAP and set the JWT cookie |
| `POST /api/auth/logout` | clear the JWT cookie |
| `GET /api/auth/me` | current authenticated/effective persona |
| `GET /api/meta` | available months, exact snapshot dates + cache status |
| `GET /api/report/{id}?from=YYYY-MM&to=YYYY-MM&dim=branch&as_of=YYYY-MM-DD&attribution=historical` | existing report with exact cut-off and attribution |
| `GET /api/performance?as_of=&attribution=&dim=region\|branch\|advisor` | daily MIS cockpit and all standard comparisons |
| `GET /api/hierarchy-drill?level=region\|branch\|advisor&parent=&from=&to=&as_of=&attribution=` | one hierarchy level with scoped measures, groups and total |
| `GET /api/hierarchy-drill/flat?from=&to=&as_of=&attribution=` | all leaf rows for the Excel-style Flat density in one response; no region/branch group rows |
| `GET /api/product-drill?level=group\|subgroup\|product&parent=&from=&to=&as_of=&attribution=` | one product-hierarchy level with booked value, deals, average ticket, commission, share and MoM |
| `GET /api/product-drill/tree?from=&to=&as_of=&attribution=` | every product level in one payload for Flat/Expand all; one pass over the product dimension and booked sales |
| `GET /api/product-drill/matrix?level=region\|branch\|advisor&parent=&detail=group\|subgroup&from=&to=&as_of=&attribution=` | organization level with booked value per product group, or per subgroup with a three-row `header_rows` grid, plus an all-products total |
| `GET /api/product-drill/export/xlsb?...&layout=report\|simple` | complete leaf product table as a styled or plain workbook |
| `GET /api/product-drill/matrix/export/xlsb?detail=group\|subgroup&...&layout=report\|simple` | complete leaf organization table (product mix or nested detail) as a styled or plain workbook |
| `GET /api/hierarchy-drill/export/{xlsx\|xlsb}?from=&to=&as_of=&attribution=&layout=report\|simple` | complete authorized hierarchy workbook (xlspy) in the styled `report` or plain `simple` layout; visible `Hierarchy` and `Flat` sheets plus hidden Report info |
| `GET /api/league?as_of=&attribution=&level=advisor\|branch` | role-scoped league and its scoring rules |
| `GET /api/quality?as_of=` | reporting gate and individual quality checks |
| `GET /api/drill/{id}/{branches\|advisors\|sales}?key=CODE&from=&to=&as_of=&attribution=` | row-level drill-down |
| `GET /api/drill/{id}/{target}?key=CODE&fmt=xlsb&layout=report\|simple&as_of=&attribution=` | drill view as spreadsheet |
| `GET /api/export/{id}/{synthetic\|analytic}/{xlsx\|xlsb}?from=&to=&dim=&as_of=&attribution=&layout=report\|simple` | spreadsheet download |
| `GET /api/ledger?from=&to=&as_of=&attribution=&q=&group=&channel=&status=&sort=&dir=&page=&page_size=` | paginated, filtered and temporally attributed sales detail |
| `GET /api/ledger/export/{xlsx\|xlsb}?filters...&layout=report\|simple` | filtered ledger as spreadsheet |
| `GET /api/people/advisors` / `GET /api/people/branches` | picker lists |
| `GET /api/people/advisors/{code}?as_of=` | advisor profile + ratings panel, cut at an exact snapshot (role-scoped, 403 outside scope) |
| `GET /api/people/cumulative?scope=branch\|advisor&code=&month=&as_of=` | cumulative vs plan vs matching previous-month day (role-scoped) |
| `GET /api/people/advisors/{code}/export/{fmt}?layout=report\|simple` / `.../cumulative/export/{fmt}?layout=report\|simple` | panel / cumulative spreadsheets (role-scoped) |
| `GET /api/session/me` | compatibility alias for the authenticated session |
| `POST /api/session/user` / `GET /api/session/users` | tester-only effective-persona switch and directory |
| `POST /api/cache/refresh` | force full table reload and clear derived caches (technical roles) |
| `GET/PUT/DELETE /api/preferences/flat` plus `/activate`, `/default`, `/reset` | per-user Flat layouts: order, filters, sort, frozen columns and report default |
| `GET /api/status` | DB + pool + cache stats (authenticated users) |

Report ids: `overview, loans, investments, insurance, current_accounts,
ror_balances, savings_accounts, term_deposits, clients, penetration, campaigns`.

Exports: the UI offers **XLSB** (styled `report` layout) and **XLSB simple**
(plain filterable table) through one split **Export** control. The API keeps
`xlsx` for backward compatibility, but no page advertises it. Reports that
declare no analytic table (e.g. `overview`) answer
`/api/export/{id}/analytic/...` with **400**; the UI hides those buttons.
Sheet names are sanitized for Excel/XML (e.g. `&` → `and`), because xlspy does
not escape them in the workbook's filter definitions.

## Scale test — ledger paging at ~1M rows

The pagination design was validated against a **scale-500 seed** (~966k sales
rows, ~984k rows cached in memory):

| Operation | Time at 192k rows | Time at ~1M rows |
|---|---|---|
| First page (one-time join) | ~0.4 s | 1.5 s |
| Any paged request (cached join) | ~45 ms | 0.16–0.27 s |
| Deep page (page 9,999 of 19,330) | — | 0.21 s |
| Filtered (group + channel + status) | — | 0.16 s |
| Free-text search (`q=`) | — | 1.15 s (full scan) |
| Sort by amount | — | 0.27 s |
| Cumulative view (1M-row scan) | — | 0.19 s |
| XLSX export (185k rows) | — | 1.06 s, 3.3 MB |

Page loads stay in the ~0.2 s range at 1M rows because the backend joins the
cached tables once and only transfers the requested 50-row slice — Netezza is
never queried per request. Run it yourself: `python seed.py --rows 500`, start
the app, then `python seed.py` to restore the demo dataset.
