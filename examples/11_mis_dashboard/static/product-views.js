/* Product drill + product × organization matrices.
 *
 * The views use the same lazy tree contract as the organization drill:
 * one level is fetched per click, the client caches the slices, and sorting,
 * filtering and expand/collapse stay local. The product view walks
 * group -> subgroup -> product; the matrix views walk region -> branch ->
 * advisor and show booked-value columns by product group or subgroup.
 */
"use strict";

const PV_CLASS = {
  group: "region", subgroup: "branch", product: "advisor",
  region: "region", branch: "branch", advisor: "advisor",
};
const PV_LEVEL = {
  group: "Group", subgroup: "Subgroup", product: "Product",
  region: "Region", branch: "Branch", advisor: "Advisor",
};
const PV_DENSITY_KEY = "mis.productDensity.v1";
const PV_DENSITIES = new Set(["compact", "comfortable", "flat"]);

function pvReadDensity() {
  try {
    const saved = localStorage.getItem(PV_DENSITY_KEY);
    if (PV_DENSITIES.has(saved)) return saved;
  } catch { /* private mode */ }
  return "compact";
}

let pvDensityPreference = pvReadDensity();

function pvDensitySwitch() {
  return `<div class="density-switch" role="group" aria-label="Row density"
      title="Table row density">
      <button class="density-option" type="button" data-density="compact"
        aria-pressed="true" title="Compact rows">Compact</button>
      <button class="density-option" type="button" data-density="comfortable"
        aria-pressed="false" title="Slightly looser rows">Comfortable</button>
      <button class="density-option" type="button" data-density="flat"
        aria-pressed="false"
        title="Excel-style sheet with row numbers, column letters and leaf rows">Flat</button>
    </div>`;
}

// Spreadsheet-style cell selection is shared by all product views. The
// hierarchy drill has its own implementation because Flat mode is virtualised;
// these tables are small enough to walk the rendered cells directly.
const pvSelection = {
  anchor: null, focus: null, dragging: false, dragged: false,
};
let pvActiveView = null;
let pvMenu = null;
let pvDocWired = false;

function pvNodeKey(level, code) {
  return `${level}:${code}`;
}

function pvParams(view, level, parent) {
  const params = new URLSearchParams();
  params.set("level", level);
  if (parent) params.set("parent", parent);
  if (view.detail) params.set("detail", view.detail);
  if (state.from) params.set("from", state.from);
  if (state.to) params.set("to", state.to);
  if (state.asOf) params.set("as_of", state.asOf);
  params.set("attribution", state.attribution);
  return params;
}

async function pvRequest(view, level, parent, signal = null) {
  return fetchJSON(`${view.endpoint}?${pvParams(view, level, parent)}`,
    signal ? { signal } : {});
}

function pvReset(view) {
  view.root = null;
  view.children = new Map();
  view.expanded = new Set();
  view.loading = new Set();
  view.query = "";
  view.queryExpanded = false;
  view.sort = { key: view.defaultSort, dir: -1 };
  view.expanding = false;
  view.flatLoaded = false;
  view.flatLoading = false;
  view.flatError = null;
  view.flatPriorExpanded = null;
  view.run = (view.run || 0) + 1;
  view.controller?.abort();
  view.controller = null;
}

function pvSortValue(row, key) {
  return row.cells ? row.cells[key] : null;
}

function pvArrange(view, nodes) {
  const sort = view.sort;
  if (!sort.key) return [...nodes];
  return [...nodes].sort((a, b) => {
    const va = pvSortValue(a, sort.key);
    const vb = pvSortValue(b, sort.key);
    if (va === null || va === undefined) return 1;
    if (vb === null || vb === undefined) return -1;
    if (typeof va === "number" && typeof vb === "number") {
      return (va - vb) * sort.dir;
    }
    return String(va).localeCompare(String(vb)) * sort.dir;
  });
}

function pvFlatten(view) {
  if (!view.root) return [];
  const rows = [];
  const walk = (nodes, depth, parentKey) => {
    for (const node of pvArrange(view, nodes)) {
      const key = pvNodeKey(node.level, node.code);
      rows.push({ ...node, depth, parentKey });
      if (view.expanded.has(key)) {
        const child = view.children.get(key);
        if (child) walk(child.rows || [], depth + 1, key);
      }
    }
  };
  walk(view.root.rows || [], 0, "root");
  return rows;
}

function pvFilter(view, rows) {
  const query = view.query.trim().toLowerCase();
  if (!query) return rows;
  const byKey = new Map(rows.map((row) => [pvNodeKey(row.level, row.code), row]));
  const keep = new Set();
  for (const row of rows) {
    if (!`${row.name} ${row.code} ${row.subtitle}`.toLowerCase().includes(query)) {
      continue;
    }
    keep.add(pvNodeKey(row.level, row.code));
    let parentKey = row.parentKey;
    while (parentKey && parentKey !== "root") {
      keep.add(parentKey);
      parentKey = byKey.get(parentKey)?.parentKey || null;
    }
  }
  return rows.filter((row) => keep.has(pvNodeKey(row.level, row.code)));
}

async function pvLoadChildren(view, row, signal = null) {
  const key = pvNodeKey(row.level, row.code);
  const cached = view.children.get(key);
  if (cached) return cached;
  const childLevel = view.childLevels[row.level];
  if (!childLevel) return null;
  // Child fetches only append rows below the parent. They never rewrite the
  // parent cells: a group row is an opaque backend result and may be computed
  // from a different table, database or business rule than its descendants.
  const payload = await pvRequest(view, childLevel, row.code, signal);
  view.children.set(key, payload);
  return payload;
}

function pvSyncButtons(view) {
  const expand = $(view.ids.expand);
  const collapse = $(view.ids.collapse);
  const flat = view.density === "flat";
  if (expand) {
    expand.disabled = flat || view.expanding;
    expand.textContent = view.expanding ? "Expanding…" : "Expand all";
    expand.title = flat
      ? "Not available in Flat — the sheet lists leaf rows without groups" : "";
  }
  if (collapse) {
    collapse.disabled = flat;
    collapse.title = flat
      ? "Not available in Flat — the sheet lists leaf rows without groups" : "";
  }
}

async function pvToggle(view, row) {
  if (!row.has_children) return;
  const key = pvNodeKey(row.level, row.code);
  if (view.expanded.has(key)) {
    view.run += 1;
    view.expanding = false;
    view.controller?.abort();
    view.controller = null;
    pvSyncButtons(view);
    view.expanded.delete(key);
    pvRender(view);
    return;
  }
  if (view.children.has(key)) {
    view.expanded.add(key);
    pvRender(view);
    return;
  }
  const pageId = pageRequestId;
  view.loading.add(key);
  pvRender(view);
  try {
    await pvLoadChildren(view, row);
    if (pageId !== pageRequestId) return;
    view.expanded.add(key);
  } catch (err) {
    if (pageId === pageRequestId) {
      showToast(`Could not expand ${row.name}: ${err.message}`);
    }
  } finally {
    view.loading.delete(key);
    if (pageId === pageRequestId) pvRender(view);
  }
}

async function pvExpandAll(view, force = false) {
  if (view.density === "flat" && !force) return false;
  const pageId = pageRequestId;
  view.controller?.abort();
  const run = ++view.run;
  const controller = new AbortController();
  view.controller = controller;
  view.expanding = true;
  pvSyncButtons(view);
  const cancelled = () => run !== view.run || pageId !== pageRequestId;
  try {
    for (let pass = 0; pass < 3; pass += 1) {
      if (cancelled()) return false;
      const rows = pvFlatten(view);
      const pending = rows.filter((row) => row.has_children
        && !view.expanded.has(pvNodeKey(row.level, row.code)));
      if (!pending.length) break;
      const missing = pending.filter((row) =>
        !view.children.has(pvNodeKey(row.level, row.code)));
      for (let index = 0; index < missing.length; index += 4) {
        await Promise.all(missing.slice(index, index + 4)
          .map((row) => pvLoadChildren(view, row, controller.signal)));
        if (cancelled()) return false;
      }
      for (const row of pending) {
        view.expanded.add(pvNodeKey(row.level, row.code));
      }
      pvRender(view);
    }
    return !cancelled();
  } catch (err) {
    if (err?.name !== "AbortError" && run === view.run) {
      showToast(`Could not expand the tree: ${err.message}`);
    }
    return false;
  } finally {
    if (run === view.run) {
      view.expanding = false;
      view.controller = null;
      pvSyncButtons(view);
    }
  }
}

function pvCollapseAll(view) {
  if (view.density === "flat") return;
  view.run += 1;
  view.expanding = false;
  view.controller?.abort();
  view.controller = null;
  view.expanded.clear();
  view.query = "";
  view.queryExpanded = false;
  const search = $(view.ids.search);
  if (search) search.value = "";
  pvSyncButtons(view);
  pvRender(view);
}

function pvCellNode(column, cells, row, columnIndex) {
  const td = document.createElement("td");
  td.dataset.col = column.key;
  td.dataset.pvCol = String(columnIndex);
  const value = cells ? cells[column.key] : null;
  if (column.key === "name" && row) {
    td.className = "dgrid-name";
    td.style.paddingLeft = `${4 + row.depth * 13}px`;
    if (row.has_children) {
      td.classList.add("is-expandable");
      // Match the hierarchy drill: a plain click anywhere on the name cell
      // toggles the row, while drags and modifier clicks keep selecting cells.
      td.title = "Click to expand or collapse; drag to select cells";
      td.addEventListener("click", (event) => {
        if (event.detail > 1 || event.shiftKey || event.ctrlKey
            || event.metaKey || pvSelection.dragged) return;
        event.stopPropagation();
        const view = row.__view;
        if (view) pvToggle(view, row);
      });
      const toggle = document.createElement("button");
      toggle.type = "button";
      toggle.className = "drill-chevron"
        + (viewExpanded(row) ? " open" : "");
      toggle.setAttribute("aria-expanded", String(viewExpanded(row)));
      toggle.setAttribute("aria-label",
        `${viewExpanded(row) ? "Collapse" : "Expand"} ${row.name}`);
      toggle.addEventListener("click", (event) => {
        event.stopPropagation();
        const view = row.__view;
        if (view) pvToggle(view, row);
      });
      td.appendChild(toggle);
    } else {
      const spacer = document.createElement("span");
      spacer.className = "drill-chevron drill-leaf";
      td.appendChild(spacer);
    }
    const name = document.createElement("span");
    name.className = "drill-name";
    name.textContent = value ?? "";
    td.appendChild(name);
    if (row.subtitle) {
      const detail = document.createElement("small");
      detail.textContent = row.subtitle;
      td.appendChild(detail);
    }
  } else if (column.key === "code" && row) {
    td.className = "dgrid-code";
    td.textContent = value ?? "";
  } else {
    td.className = column.fmt === "str" ? "" : "num";
    if (typeof value === "number" && value < 0) td.classList.add("neg");
    td.textContent = formatDrillValue(value, column.fmt);
    if (value !== null && value !== undefined) td.title = String(value);
  }
  return td;
}

// The active view is attached to rendered rows so the chevron closure does not
// have to guess which page created the table.
function viewExpanded(row) {
  return row.__view ? row.__view.expanded.has(pvNodeKey(row.level, row.code)) : false;
}

function pvAttachView(view, rows) {
  for (const row of rows) row.__view = view;
  return rows;
}

function pvApplySort(view, key) {
  const current = view.sort;
  view.sort = {
    key,
    dir: current.key === key ? -current.dir : -1,
  };
  pvRender(view);
}

function pvHeaderSpecCell(view, cell) {
  const th = document.createElement("th");
  th.scope = "col";
  if (cell.colspan && cell.colspan > 1) th.colSpan = cell.colspan;
  if (cell.rowspan && cell.rowspan > 1) th.rowSpan = cell.rowspan;
  if (cell.numeric) th.classList.add("num");
  if (cell.sticky) th.classList.add(`pv-sticky-${cell.sticky}`);
  if (cell.group_start) th.classList.add("pv-level-group");
  if (cell.align) th.style.textAlign = cell.align;
  if (cell.description) th.title = cell.description;
  th.textContent = cell.label || "";
  if (cell.sort) {
    th.classList.add("pv-sortable");
    const arrow = document.createElement("span");
    arrow.className = "arrow";
    arrow.textContent = view.sort.key === cell.sort
      ? (view.sort.dir === 1 ? " ▲" : " ▼") : "";
    th.appendChild(arrow);
    th.addEventListener("click", () => pvApplySort(view, cell.sort));
  }
  return th;
}

// Header rows can have different heights: measure them after insertion so the
// sticky offsets stay aligned even when a label wraps or a row carries rowspan.
function pvPositionHeader(thead) {
  if (!thead) return;
  let top = 0;
  for (const tr of thead.rows) {
    const height = tr.getBoundingClientRect().height;
    for (const th of tr.cells) th.style.top = `${top}px`;
    top += height;
  }
}

// Product groups get a slightly heavier vertical rule than subgroups. The
// header marks the first leaf of every group; copy that column position to the
// body cells so the line is continuous from the group band to the total row.
function pvApplyGroupBoundaries(table) {
  const thead = table.tHead;
  if (!thead || !thead.rows.length) return;
  const leafRow = thead.rows[thead.rows.length - 1];
  const starts = new Set([...leafRow.cells]
    .filter((th) => th.classList.contains("pv-level-group"))
    .map((th) => th.cellIndex));
  if (!starts.size) return;
  for (const tr of table.tBodies[0]?.rows || []) {
    for (const td of tr.cells) {
      if (starts.has(td.cellIndex)) td.classList.add("pv-level-group");
    }
  }
}

/* ------------------------------------------------ flat (Excel-style) mode */

function pvFlatColumnWidth(view, column) {
  if (column.key === "code") return 64;
  if (column.key === "name") return 230;
  if (view.detail === "subgroup" && column.fmt === "eur") return 126;
  if (column.fmt === "eur") return 104;
  if (column.fmt === "pct") return 96;
  return 86;
}

function pvFlatGroupStarts(view) {
  const spec = view.root?.header_rows;
  const leaf = spec?.[spec.length - 1] || [];
  return new Set(leaf.filter((cell) => cell.group_start && cell.sort)
    .map((cell) => cell.sort));
}

function pvFlatLeafRows(view, filtered = true) {
  const allRows = pvFlatten(view);
  const byKey = new Map(allRows.map(
    (row) => [pvNodeKey(row.level, row.code), row]));
  let rows = allRows.filter((row) => !row.has_children).map((row) => {
    const path = [];
    let parentKey = row.parentKey;
    while (parentKey && parentKey !== "root") {
      const parent = byKey.get(parentKey);
      if (!parent) break;
      path.unshift(parent.name);
      parentKey = parent.parentKey;
    }
    return { ...row, pathText: path.join(" ") };
  });
  const query = filtered ? view.query.trim().toLowerCase() : "";
  if (query) {
    rows = rows.filter((row) =>
      `${row.name} ${row.code} ${row.subtitle} ${row.pathText}`
        .toLowerCase().includes(query));
  }
  return pvArrange(view, rows);
}

function pvSelectRow(row, extend = false) {
  const max = pvMaxCell();
  if (!max.cols) return;
  if (extend && pvSelection.anchor) {
    pvSelection.focus = { row, col: max.cols - 1 };
  } else {
    pvSelection.anchor = { row, col: 0 };
    pvSelection.focus = { row, col: max.cols - 1 };
  }
  pvApplySelection();
}

function pvSelectColumn(col, extend = false) {
  const max = pvMaxCell();
  if (!max.rows) return;
  if (extend && pvSelection.anchor) {
    pvSelection.focus = { row: max.rows - 1, col };
  } else {
    pvSelection.anchor = { row: 0, col };
    pvSelection.focus = { row: max.rows - 1, col };
  }
  pvApplySelection();
}

function pvFlatHeaderCell(view, column, groupStarts) {
  const th = document.createElement("th");
  th.scope = "col";
  th.className = column.fmt === "str" ? "" : "num";
  th.dataset.col = column.key;
  const label = view.detail === "subgroup" && column.label.includes(" · ")
    ? column.label.split(" · ").pop() : column.label;
  th.textContent = drillColumnHeader({ ...column, label });
  if (column.description) th.title = column.description;
  if (groupStarts.has(column.key)) th.classList.add("pv-level-group");
  if (column.key === "code") th.classList.add("flat-pin-code");
  if (column.key === "name") th.classList.add("flat-pin-name");
  const arrow = document.createElement("span");
  arrow.className = "arrow";
  arrow.textContent = view.sort.key === column.key
    ? (view.sort.dir === 1 ? " ▲" : " ▼") : "";
  th.appendChild(arrow);
  th.addEventListener("click", () => pvApplySort(view, column.key));
  return th;
}

function pvFlatStatusRow(tbody, columns, message) {
  const tr = document.createElement("tr");
  const td = document.createElement("td");
  td.colSpan = columns.length + 1;
  td.className = "empty";
  td.textContent = message;
  tr.appendChild(td);
  tbody.appendChild(tr);
}

function pvRenderFlat(view) {
  const host = $(view.ids.grid);
  if (!host || !view.root) return;
  const scrollTop = host.scrollTop;
  const scrollLeft = host.scrollLeft;
  const columns = view.root.columns || [];
  const allRows = view.flatLoaded ? pvFlatLeafRows(view, false) : [];
  const rows = view.flatLoaded ? pvFlatLeafRows(view) : [];
  const groupStarts = pvFlatGroupStarts(view);
  const table = document.createElement("table");
  table.className = `grid dgrid-table drill-table product-grid is-flat ${view.tableClass}`;
  table.tabIndex = 0;
  table.setAttribute("aria-label",
    "Excel-style product leaves. Row numbers and column letters select whole " +
    "rows or columns; drag across cells and press Ctrl+C to copy.");

  const colgroup = document.createElement("colgroup");
  const gutter = document.createElement("col");
  gutter.style.width = "42px";
  colgroup.appendChild(gutter);
  columns.forEach((column) => {
    const col = document.createElement("col");
    col.style.width = `${pvFlatColumnWidth(view, column)}px`;
    colgroup.appendChild(col);
  });
  table.appendChild(colgroup);

  const thead = document.createElement("thead");
  const letterRow = document.createElement("tr");
  letterRow.className = "flat-letter-row";
  const corner = document.createElement("th");
  corner.className = "flat-corner";
  corner.scope = "col";
  corner.title = "Select all cells";
  corner.setAttribute("aria-label", "Select all cells");
  corner.addEventListener("click", () => pvSelectAllCells());
  letterRow.appendChild(corner);
  columns.forEach((column, index) => {
    const th = document.createElement("th");
    th.className = "flat-letter";
    th.scope = "col";
    th.dataset.col = String(index);
    th.textContent = drillColumnLetter(index);
    th.title = `Select column ${drillColumnLetter(index)} · ${drillColumnHeader(column)}`;
    th.addEventListener("click", (event) => {
      event.preventDefault();
      pvSelectColumn(index, event.shiftKey);
    });
    if (column.key === "code") th.classList.add("flat-pin-code");
    if (column.key === "name") th.classList.add("flat-pin-name");
    letterRow.appendChild(th);
  });
  const colRow = document.createElement("tr");
  colRow.className = "dgrid-col-row";
  const gutterHead = document.createElement("th");
  gutterHead.className = "flat-gutter-head";
  gutterHead.scope = "col";
  colRow.appendChild(gutterHead);
  columns.forEach((column) => {
    colRow.appendChild(pvFlatHeaderCell(view, column, groupStarts));
  });
  thead.append(letterRow, colRow);
  table.appendChild(thead);

  const tbody = document.createElement("tbody");
  if (!view.flatLoaded) {
    const message = view.flatLoading
      ? "Loading all leaf rows…"
      : view.flatError
        ? `Could not load leaf rows: ${view.flatError}`
        : "No leaf rows loaded. Switch to Compact and expand the tree.";
    pvFlatStatusRow(tbody, columns, message);
  } else if (!rows.length) {
    pvFlatStatusRow(tbody, columns, view.query
      ? "No product or organization member matches the filter."
      : "No leaf rows in your scope.");
  } else {
    rows.forEach((row, rowIndex) => {
      const tr = document.createElement("tr");
      tr.className = `drill-row drill-row-${PV_CLASS[row.level] || "advisor"}`;
      tr.dataset.key = pvNodeKey(row.level, row.code);
      tr.__pvCells = row.cells;
      tr.__pvRow = row;
      const number = document.createElement("th");
      number.className = "flat-rownum";
      number.scope = "row";
      number.textContent = String(rowIndex + 1);
      number.title = `Select row ${rowIndex + 1}`;
      number.setAttribute("aria-label", `Select row ${rowIndex + 1}`);
      number.addEventListener("click", (event) => {
        event.preventDefault();
        pvSelectRow(rowIndex, event.shiftKey);
      });
      tr.appendChild(number);
      const flatRow = { ...row, depth: 0, has_children: false };
      columns.forEach((column, columnIndex) => {
        const td = pvCellNode(column, row.cells, flatRow, columnIndex);
        if (groupStarts.has(column.key)) td.classList.add("pv-level-group");
        tr.appendChild(td);
      });
      tbody.appendChild(tr);
    });
  }
  table.appendChild(tbody);
  host.innerHTML = "";
  host.appendChild(table);
  host.scrollTop = scrollTop;
  host.scrollLeft = scrollLeft;
  pvApplySelection();

  const period = view.root.period
    ? `${monthLabel(view.root.period.from)} – ${monthLabel(view.root.period.to)}`
    : "";
  const sub = $(view.ids.sub);
  if (sub) {
    const label = view.flatLoading ? "Loading leaf rows…"
      : `${rows.length} of ${allRows.length} leaf rows · ${period}`;
    sub.textContent = label
      + (view.root.reporting_context?.as_of
        ? ` · as of ${view.root.reporting_context.as_of}` : "") + scopeNote();
  }
  const hint = $(view.ids.hint);
  if (hint) {
    hint.textContent = view.flatLoading
      ? "Flat · loading all rows"
      : view.query
        ? `Flat · filtered · ${rows.length} rows`
        : `Flat · ${rows.length} rows`;
  }
}

function pvSyncDensityButtons(view) {
  document.querySelectorAll("#custom-page .density-option").forEach((button) => {
    const active = button.dataset.density === view.density;
    button.classList.toggle("is-active", active);
    button.setAttribute("aria-pressed", String(active));
  });
}

async function pvEnsureFlatRows(view) {
  if (view.flatLoaded || view.flatLoading) {
    pvRender(view);
    return;
  }
  view.flatLoading = true;
  view.flatError = null;
  pvSyncButtons(view);
  pvRender(view);
  const pageId = pageRequestId;
  try {
    const complete = await pvExpandAll(view, true);
    if (pageId !== pageRequestId) return;
    if (complete) view.flatLoaded = true;
  } catch (err) {
    view.flatError = err.message;
  } finally {
    view.flatLoading = false;
    if (pageId === pageRequestId && view.density === "flat") pvRender(view);
  }
}

function pvSetDensity(view, density) {
  const next = PV_DENSITIES.has(density) ? density : "compact";
  if (view.density === next) return;
  const wasFlat = view.density === "flat";
  view.density = next;
  pvDensityPreference = next;
  try { localStorage.setItem(PV_DENSITY_KEY, next); } catch { /* private mode */ }
  pvSyncDensityButtons(view);
  pvSyncButtons(view);
  if (next === "flat") {
    if (!wasFlat) view.flatPriorExpanded = new Set(view.expanded);
    pvClearSelection(false);
    if (view.flatLoaded) {
      view.expanded = new Set(view.children.keys());
      pvSyncButtons(view);
      pvRender(view);
      return;
    }
    void pvEnsureFlatRows(view);
    return;
  }
  if (wasFlat) {
    view.run += 1;
    view.expanding = false;
    view.controller?.abort();
    view.controller = null;
    if (view.flatPriorExpanded) {
      view.expanded = view.flatPriorExpanded;
      view.flatPriorExpanded = null;
    }
    pvSyncButtons(view);
  }
  pvClearSelection(false);
  pvRender(view);
}

/* ------------------------------------------ spreadsheet cell selection */

function pvTable(view = pvActiveView) {
  return view ? $(view.ids.grid)?.querySelector("table") || null : null;
}

function pvSelectionBounds() {
  const { anchor, focus } = pvSelection;
  if (!anchor || !focus) return null;
  return {
    r1: Math.min(anchor.row, focus.row),
    r2: Math.max(anchor.row, focus.row),
    c1: Math.min(anchor.col, focus.col),
    c2: Math.max(anchor.col, focus.col),
  };
}

function pvApplySelection() {
  const table = pvTable();
  if (!table?.tBodies[0]) return;
  const bounds = pvSelectionBounds();
  const max = pvMaxCell();
  for (const tr of table.tBodies[0].rows) {
    for (const td of tr.cells) {
      if (!td.dataset.col) continue;
      const row = tr.sectionRowIndex;
      const col = Number(td.dataset.pvCol ?? td.cellIndex);
      const selected = Boolean(bounds)
        && row >= bounds.r1 && row <= bounds.r2
        && col >= bounds.c1 && col <= bounds.c2;
      const active = Boolean(bounds && pvSelection.focus)
        && pvSelection.focus.row === row && pvSelection.focus.col === col;
      td.classList.toggle("is-selected", selected);
      td.classList.toggle("is-active", active);
    }
  }
  for (const tr of table.tBodies[0].rows) {
    const gutter = tr.querySelector("th.flat-rownum");
    if (!gutter) continue;
    const row = tr.sectionRowIndex;
    gutter.classList.toggle("is-selected", Boolean(bounds)
      && bounds.c1 === 0 && bounds.c2 === max.cols - 1
      && row >= bounds.r1 && row <= bounds.r2);
  }
  for (const th of table.tHead?.querySelectorAll(".flat-letter") || []) {
    const col = Number(th.dataset.col);
    th.classList.toggle("is-selected", Boolean(bounds)
      && bounds.r1 === 0 && bounds.r2 === max.rows - 1
      && col >= bounds.c1 && col <= bounds.c2);
  }
}

function pvSelectCell(row, col, extend = false) {
  if (extend && pvSelection.anchor) {
    pvSelection.focus = { row, col };
  } else {
    pvSelection.anchor = { row, col };
    pvSelection.focus = { row, col };
  }
  pvApplySelection();
}

function pvClearSelection(apply = true) {
  pvSelection.anchor = null;
  pvSelection.focus = null;
  pvSelection.dragging = false;
  if (apply) pvApplySelection();
}

function pvMaxCell() {
  const table = pvTable();
  const tbody = table?.tBodies[0];
  if (!tbody?.rows.length) return { rows: 0, cols: 0 };
  const rows = tbody.rows.length;
  const cols = tbody.rows[0].querySelectorAll("td[data-pv-col]").length;
  return { rows, cols };
}

function pvSelectAllCells() {
  const max = pvMaxCell();
  if (!max.rows || !max.cols) return;
  pvSelection.anchor = { row: 0, col: 0 };
  pvSelection.focus = { row: max.rows - 1, col: max.cols - 1 };
  pvApplySelection();
  pvTable()?.focus({ preventScroll: true });
}

function pvMoveSelection(deltaRow, deltaCol, extend = false) {
  const max = pvMaxCell();
  if (!max.rows || !max.cols) return;
  if (!pvSelection.focus) {
    pvSelectCell(0, 0);
    return;
  }
  const next = {
    row: Math.max(0, Math.min(max.rows - 1, pvSelection.focus.row + deltaRow)),
    col: Math.max(0, Math.min(max.cols - 1, pvSelection.focus.col + deltaCol)),
  };
  if (!extend) pvSelection.anchor = { ...next };
  pvSelection.focus = next;
  const td = pvCellAt(next.row, next.col);
  td?.scrollIntoView({ block: "nearest", inline: "nearest" });
  pvApplySelection();
}

function pvCellAt(row, col) {
  const tr = pvTable()?.tBodies[0]?.rows[row];
  return tr?.querySelector(`td[data-pv-col="${col}"]`) || null;
}

function pvCopyValue(column, cells, row) {
  if (!cells) return "";
  if (column.key === "name") {
    return [cells.name, row?.subtitle].filter(Boolean).join(" ");
  }
  const value = cells[column.key];
  return value === null || value === undefined ? "" : String(value);
}

async function pvCopySelection() {
  const bounds = pvSelectionBounds();
  const view = pvActiveView;
  const table = pvTable(view);
  const tbody = table?.tBodies[0];
  const columns = view?.root?.columns || [];
  if (!bounds || !tbody || !columns.length) {
    showToast("Select cells first, then copy.");
    return false;
  }
  const clean = (value) => String(value ?? "").replace(/[\t\r\n]+/g, " ");
  const header = columns.slice(bounds.c1, bounds.c2 + 1).map((column) => ({
    value: clean(drillColumnHeader(column)), numeric: false,
  }));
  const rows = [];
  for (let row = bounds.r1; row <= bounds.r2; row += 1) {
    const tr = tbody.rows[row];
    const cells = tr?.__pvCells;
    if (!cells) continue;
    const line = [];
    for (let col = bounds.c1; col <= bounds.c2; col += 1) {
      const column = columns[col];
      if (!column) continue;
      const value = clean(pvCopyValue(column, cells, tr.__pvRow));
      line.push({
        value,
        numeric: column.fmt !== "str" && value !== "",
      });
    }
    if (line.length) rows.push(line);
  }
  if (!rows.length) return false;
  const cellHtml = (cell) => (cell.numeric
    ? `<td x:num="${escAttr(cell.value)}">${escAttr(cell.value)}</td>`
    : `<td>${escAttr(cell.value)}</td>`);
  const tsv = [header, ...rows].map(
    (row) => row.map((cell) => cell.value).join("\t")).join("\r\n");
  const html = "<html><head><meta charset=\"utf-8\"></head><body><table>"
    + "<thead><tr>" + header.map(
      (cell) => `<th>${escAttr(cell.value)}</th>`).join("") + "</tr></thead><tbody>"
    + rows.map((row) => "<tr>" + row.map(cellHtml).join("") + "</tr>").join("")
    + "</tbody></table></body></html>";
  let copied = false;
  try {
    if (navigator.clipboard && window.ClipboardItem) {
      await navigator.clipboard.write([new ClipboardItem({
        "text/plain": new Blob([tsv], { type: "text/plain" }),
        "text/html": new Blob([html], { type: "text/html" }),
      })]);
      copied = true;
    }
  } catch { copied = false; }
  if (!copied) {
    const area = document.createElement("textarea");
    area.value = tsv;
    area.setAttribute("readonly", "");
    area.style.position = "fixed";
    area.style.left = "-9999px";
    area.style.top = "0";
    document.body.appendChild(area);
    area.select();
    try { copied = document.execCommand("copy"); } catch { copied = false; }
    area.remove();
  }
  if (copied) {
    showToast(`Copied ${rows.length} × ${header.length} cells with headers`,
      { type: "success" });
  } else {
    showToast("Could not copy the selection.", { type: "error" });
  }
  return copied;
}

function pvCloseMenu() {
  if (pvMenu) pvMenu.hidden = true;
}

function pvOpenMenu(x, y) {
  if (!pvMenu) return;
  const hasSelection = Boolean(pvSelection.anchor);
  pvMenu.querySelectorAll('[data-action="copy"], [data-action="clear"]')
    .forEach((item) => { item.disabled = !hasSelection; });
  pvMenu.hidden = false;
  pvMenu.style.left = "0px";
  pvMenu.style.top = "0px";
  const rect = pvMenu.getBoundingClientRect();
  pvMenu.style.left = `${Math.max(8, Math.min(x, window.innerWidth - rect.width - 8))}px`;
  pvMenu.style.top = `${Math.max(8, Math.min(y, window.innerHeight - rect.height - 8))}px`;
  pvMenu.querySelector('[role="menuitem"]:not([disabled])')?.focus();
}

function pvEnsureMenu() {
  pvMenu?.remove();
  pvMenu = document.createElement("div");
  pvMenu.id = "pv-menu";
  pvMenu.className = "table-menu";
  pvMenu.setAttribute("role", "menu");
  pvMenu.setAttribute("aria-label", "Table actions");
  pvMenu.hidden = true;
  pvMenu.innerHTML = `
    <button type="button" role="menuitem" data-action="copy">Copy<span class="menu-shortcut">Ctrl+C</span></button>
    <button type="button" role="menuitem" data-action="select-all">Select all<span class="menu-shortcut">Ctrl+A</span></button>
    <div class="menu-sep" role="separator"></div>
    <button type="button" role="menuitem" data-action="clear">Clear selection<span class="menu-shortcut">Esc</span></button>`;
  document.body.appendChild(pvMenu);
  pvMenu.addEventListener("click", async (event) => {
    const item = event.target.closest("[data-action]");
    if (!item || item.disabled) return;
    const action = item.dataset.action;
    pvCloseMenu();
    if (action === "copy") await pvCopySelection();
    else if (action === "select-all") pvSelectAllCells();
    else if (action === "clear") pvClearSelection();
  });
  pvMenu.addEventListener("keydown", (event) => {
    const items = [...pvMenu.querySelectorAll('[role="menuitem"]:not([disabled])')];
    const index = items.indexOf(document.activeElement);
    if (event.key === "ArrowDown") {
      event.preventDefault();
      items[(index + 1) % items.length]?.focus();
    } else if (event.key === "ArrowUp") {
      event.preventDefault();
      items[(index - 1 + items.length) % items.length]?.focus();
    } else if (event.key === "Escape") {
      event.preventDefault();
      pvCloseMenu();
      pvTable()?.focus({ preventScroll: true });
    }
  });
}

function pvEnsureDocumentListeners() {
  if (pvDocWired) return;
  pvDocWired = true;
  document.addEventListener("pointerup", () => {
    pvSelection.dragging = false;
  });
  document.addEventListener("pointerdown", (event) => {
    if (pvMenu && !pvMenu.hidden && !event.target.closest("#pv-menu")) {
      pvCloseMenu();
    }
  });
  window.addEventListener("scroll", pvCloseMenu, true);
}

function pvWireSelection(view) {
  pvActiveView = view;
  pvSelection.anchor = null;
  pvSelection.focus = null;
  pvSelection.dragging = false;
  pvEnsureMenu();
  pvEnsureDocumentListeners();
  const host = $(view.ids.grid);
  if (!host) return;
  host.addEventListener("pointerdown", (event) => {
    if (event.button !== 0 || event.target.closest("button, input, a")) return;
    const td = event.target.closest("td[data-col]");
    if (!td) return;
    const row = td.parentElement.sectionRowIndex;
    const col = Number(td.dataset.pvCol ?? td.cellIndex);
    if (event.shiftKey && pvSelection.anchor) {
      pvSelection.focus = { row, col };
    } else {
      pvSelection.anchor = { row, col };
      pvSelection.focus = { row, col };
    }
    pvSelection.dragging = true;
    pvSelection.dragged = false;
    pvApplySelection();
    host.querySelector("table")?.focus({ preventScroll: true });
    event.preventDefault();
  });
  host.addEventListener("pointermove", (event) => {
    if (!pvSelection.dragging) return;
    const td = event.target.closest("td[data-col]");
    if (!td) return;
    const row = td.parentElement.sectionRowIndex;
    const col = Number(td.dataset.pvCol ?? td.cellIndex);
    if (pvSelection.focus?.row === row && pvSelection.focus?.col === col) return;
    pvSelection.focus = { row, col };
    pvSelection.dragged = true;
    pvApplySelection();
  });
  host.addEventListener("contextmenu", (event) => {
    const td = event.target.closest("td[data-col]");
    if (!td) return;
    const row = td.parentElement.sectionRowIndex;
    const col = Number(td.dataset.pvCol ?? td.cellIndex);
    const bounds = pvSelectionBounds();
    const inside = bounds && row >= bounds.r1 && row <= bounds.r2
      && col >= bounds.c1 && col <= bounds.c2;
    if (!inside) pvSelectCell(row, col);
    event.preventDefault();
    pvOpenMenu(event.clientX, event.clientY);
  });
  host.addEventListener("keydown", async (event) => {
    const mod = event.ctrlKey || event.metaKey;
    const key = event.key.toLowerCase();
    if (mod && key === "c") {
      if (pvSelection.anchor) {
        event.preventDefault();
        await pvCopySelection();
      }
    } else if (mod && key === "a") {
      event.preventDefault();
      pvSelectAllCells();
    } else if (mod && key === "f") {
      event.preventDefault();
      const search = $(view.ids.search);
      search?.focus();
      search?.select();
    } else if (event.key === "Escape") {
      pvClearSelection();
      pvCloseMenu();
    } else if (["ArrowUp", "ArrowDown", "ArrowLeft", "ArrowRight"].includes(event.key)) {
      event.preventDefault();
      const delta = {
        ArrowUp: [-1, 0], ArrowDown: [1, 0],
        ArrowLeft: [0, -1], ArrowRight: [0, 1],
      }[event.key];
      pvMoveSelection(delta[0], delta[1], event.shiftKey);
    } else if (event.key === "ContextMenu" || (event.shiftKey && event.key === "F10")) {
      event.preventDefault();
      const focus = pvSelection.focus;
      const td = focus ? pvCellAt(focus.row, focus.col) : null;
      const rect = td?.getBoundingClientRect()
        || pvTable()?.getBoundingClientRect();
      if (rect) pvOpenMenu(rect.left + 8, rect.bottom + 4);
    }
  });
}

function pvRenderHeader(thead, view, columns) {
  // Optional three-row header contract: measure band, product group, subgroup.
  // Cells may span rows or columns so Code/Name and All products stay pinned
  // while the full product catalog scrolls horizontally.
  const spec = Array.isArray(view.root.header_rows) && view.root.header_rows.length
    ? view.root.header_rows : null;
  if (spec) {
    spec.forEach((cells, level) => {
      const tr = document.createElement("tr");
      tr.className = level === 0 ? "dgrid-group-row pv-header-row"
        : level === spec.length - 1 ? "dgrid-col-row pv-header-row"
        : "dgrid-group-row pv-header-row pv-header-subrow";
      for (const cell of cells) {
        tr.appendChild(pvHeaderSpecCell(view, cell));
      }
      thead.appendChild(tr);
    });
    return;
  }

  const groups = view.root.groups || [];
  if (groups.length) {
    const groupRow = document.createElement("tr");
    groupRow.className = "dgrid-group-row";
    for (const group of groups) {
      const th = document.createElement("th");
      th.colSpan = group.span;
      th.textContent = group.label;
      if (group.description) th.title = group.description;
      groupRow.appendChild(th);
    }
    thead.appendChild(groupRow);
  }
  const colRow = document.createElement("tr");
  colRow.className = "dgrid-col-row";
  columns.forEach((column) => {
    const th = document.createElement("th");
    th.scope = "col";
    th.className = column.fmt === "str" ? "" : "num";
    th.textContent = drillColumnHeader(column);
    if (column.description) th.title = column.description;
    const arrow = document.createElement("span");
    arrow.className = "arrow";
    arrow.textContent = view.sort.key === column.key
      ? (view.sort.dir === 1 ? " ▲" : " ▼") : "";
    th.appendChild(arrow);
    th.addEventListener("click", () => pvApplySort(view, column.key));
    colRow.appendChild(th);
  });
  thead.appendChild(colRow);
}

function pvRender(view) {
  const host = $(view.ids.grid);
  if (!host || !view.root) return;
  pvClearSelection(false);
  pvCloseMenu();
  if (view.density === "flat") {
    pvRenderFlat(view);
    return;
  }
  const scrollTop = host.scrollTop;
  const scrollLeft = host.scrollLeft;
  // Render backend cells verbatim. Never sum child rows into a parent: parent
  // rows may use another source and do not need to reconcile with descendants.
  const allRows = pvAttachView(view, pvFlatten(view));
  const rows = pvFilter(view, allRows);
  const columns = view.root.columns || [];
  const table = document.createElement("table");
  table.className = `grid dgrid-table drill-table product-grid ${view.tableClass}`
    + (view.density === "comfortable" ? " is-comfortable" : "");
  table.tabIndex = 0;
  table.setAttribute("aria-label", view.ariaLabel);

  const thead = document.createElement("thead");
  pvRenderHeader(thead, view, columns);
  table.appendChild(thead);

  const tbody = document.createElement("tbody");
  const appendCells = (tr, cells, row) => {
    columns.forEach((column, index) => {
      tr.appendChild(pvCellNode(column, cells, row, index));
    });
  };
  if (view.root.total?.cells) {
    const tr = document.createElement("tr");
    tr.className = "drill-total";
    tr.__pvCells = view.root.total.cells;
    appendCells(tr, view.root.total.cells, null);
    tbody.appendChild(tr);
  }
  for (const row of rows) {
    const tr = document.createElement("tr");
    const key = pvNodeKey(row.level, row.code);
    tr.className = `drill-row drill-row-${PV_CLASS[row.level] || "advisor"}`;
    tr.dataset.key = key;
    tr.__pvCells = row.cells;
    tr.__pvRow = row;
    if (view.expanded.has(key)) tr.classList.add("is-expanded");
    if (view.loading.has(key)) tr.classList.add("is-loading");
    appendCells(tr, row.cells, row);
    tbody.appendChild(tr);
  }
  if (!rows.length) {
    const tr = document.createElement("tr");
    const td = document.createElement("td");
    td.colSpan = columns.length;
    td.className = "empty";
    td.textContent = view.query
      ? "No product or organization member matches the filter."
      : "No members in your scope.";
    tr.appendChild(td);
    tbody.appendChild(tr);
  }
  table.appendChild(tbody);
  host.innerHTML = "";
  host.appendChild(table);
  pvPositionHeader(table.tHead);
  pvApplyGroupBoundaries(table);
  host.scrollTop = scrollTop;
  host.scrollLeft = scrollLeft;

  const period = view.root.period
    ? `${monthLabel(view.root.period.from)} – ${monthLabel(view.root.period.to)}`
    : "";
  const sub = $(view.ids.sub);
  if (sub) {
    sub.textContent = `${rows.length} of ${allRows.length} rows · ${period}`
      + (view.root.reporting_context?.as_of
        ? ` · as of ${view.root.reporting_context.as_of}` : "") + scopeNote();
  }
  const hint = $(view.ids.hint);
  if (hint) {
    hint.textContent = view.query
      ? `filtered · ${view.expanded.size} expanded`
      : `${view.expanded.size} expanded`;
  }
}

function pvDownloadCsv(view) {
  if (!view.root) return;
  const flat = view.density === "flat";
  const rows = flat
    ? pvFlatLeafRows(view)
    : pvFilter(view, pvFlatten(view));
  const columns = view.root.columns || [];
  const escape = (value) => `"${String(value ?? "").replace(/"/g, '""')}"`;
  const cellsFor = (cells) => columns.map((column) => cells?.[column.key]);
  const lines = [["Level", ...columns.map((column) => drillColumnHeader(column))]
    .map(escape).join(",")];
  if (!flat && view.root.total?.cells) {
    lines.push(["Total", ...cellsFor(view.root.total.cells)].map(escape).join(","));
  }
  for (const row of rows) {
    lines.push([PV_LEVEL[row.level] || row.level, ...cellsFor(row.cells)]
      .map(escape).join(","));
  }
  const blob = new Blob([lines.join("\r\n")], { type: "text/csv;charset=utf-8" });
  const url = URL.createObjectURL(blob);
  const link = document.createElement("a");
  link.href = url;
  link.download = `${view.csvPrefix}_${state.asOf || "snapshot"}.csv`;
  document.body.appendChild(link);
  link.click();
  link.remove();
  URL.revokeObjectURL(url);
}

function pvWire(view) {
  const search = $(view.ids.search);
  search?.addEventListener("input", (event) => {
    view.query = event.target.value;
    if (!view.query.trim()) view.queryExpanded = false;
    pvRender(view);
    if (view.density !== "flat" && view.query.trim().length >= 2
        && !view.queryExpanded) {
      view.queryExpanded = true;
      void pvExpandAll(view);
    }
  });
  $(view.ids.expand)?.addEventListener("click", () => void pvExpandAll(view));
  $(view.ids.collapse)?.addEventListener("click", () => pvCollapseAll(view));
  $(view.ids.csv)?.addEventListener("click", () => pvDownloadCsv(view));
  document.querySelectorAll("#custom-page .density-option").forEach((button) => {
    button.addEventListener("click", () => pvSetDensity(view, button.dataset.density));
  });
  pvWireSelection(view);
  pvSyncDensityButtons(view);
  pvSyncButtons(view);
}

async function pvLoad(view) {
  setLayout({ custom: true, fromTo: true });
  const pageId = ++pageRequestId;
  pvReset(view);
  view.density = pvDensityPreference;
  $("custom-page").innerHTML = view.template();
  pvWire(view);
  try {
    const root = await pvRequest(view, view.rootLevel, null);
    if (pageId !== pageRequestId) return;
    view.root = root;
    if (view.density === "flat") {
      view.flatPriorExpanded = new Set(view.expanded);
      void pvEnsureFlatRows(view);
    } else {
      pvRender(view);
    }
  } catch (err) {
    if (pageId !== pageRequestId) return;
    renderError($(view.ids.grid),
      `Could not load ${view.label.toLowerCase()}: ${err.message}`,
      () => pvLoad(view));
  }
}

const productDrillView = {
  id: "product_drill",
  label: "Product drill",
  endpoint: "/api/product-drill",
  rootLevel: "group",
  defaultSort: "amount",
  childLevels: { group: "subgroup", subgroup: "product", product: null },
  tableClass: "product-drill-grid",
  csvPrefix: "product-drill",
  ariaLabel: "Product hierarchy. Click a group or subgroup to expand it.",
  ids: {
    grid: "product-drill-grid", sub: "product-drill-sub",
    hint: "product-drill-hint", search: "product-drill-search",
    expand: "product-drill-expand", collapse: "product-drill-collapse",
    csv: "product-drill-csv",
  },
  template: () => `<section class="card drill-report product-report">
    <div class="card-head"><div><h2>Product measures</h2>
      <div class="card-sub" id="product-drill-sub"></div></div>
      <div class="card-actions">
        <button class="btn small" id="product-drill-csv" type="button">CSV</button>
      </div>
    </div>
    <div class="drill-toolbar">
      <input id="product-drill-search" class="drill-search" type="search"
        placeholder="Find a group, subgroup or product" aria-label="Filter products">
      <span class="drill-hint" id="product-drill-hint"></span>
      <span class="drill-toolbar-spacer"></span>
      ${pvDensitySwitch()}
      <button class="btn small" id="product-drill-expand" type="button">Expand all</button>
      <button class="btn small" id="product-drill-collapse" type="button">Collapse all</button>
    </div>
    <div class="table-wrap dgrid-wrap" id="product-drill-grid"></div>
    <footer class="drill-legend" aria-label="How to read the product drill">
      <div class="drill-legend-head">
        <span class="drill-legend-title">How to read</span>
        <span class="drill-legend-hint">Booked after cancellations · amounts in EUR</span>
      </div>
      <div class="drill-legend-grid">
        <p><b>Booked</b> rolls product sales up to subgroups and groups.
          <b>Deals</b> counts booked transactions; <b>Avg ticket</b> is Booked ÷ Deals.</p>
        <p><b>Share</b> is measured within the current total; <b>MoM</b> compares
          the immediately preceding period of the same length.</p>
        <p>Expand a group to see its subgroups, then a subgroup to reach the
          individual product. The tree stays in the browser between clicks.
          Drag across cells and press Ctrl+C to copy with headers; Flat lists
          every product once with row numbers and column letters.</p>
      </div>
    </footer>
  </section>`,
};

const productMatrixView = {
  id: "product_matrix",
  label: "Product × hierarchy",
  endpoint: "/api/product-drill/matrix",
  rootLevel: "region",
  defaultSort: "total",
  childLevels: { region: "branch", branch: "advisor", advisor: null },
  tableClass: "product-matrix-grid",
  csvPrefix: "product-mix",
  ariaLabel: "Organization hierarchy with booked value by product group. "
    + "Click a group or subgroup to expand it.",
  ids: {
    grid: "product-matrix-grid", sub: "product-matrix-sub",
    hint: "product-matrix-hint", search: "product-matrix-search",
    expand: "product-matrix-expand", collapse: "product-matrix-collapse",
    csv: "product-matrix-csv",
  },
  template: () => `<section class="card drill-report product-report">
    <div class="card-head"><div><h2>Product mix by organization</h2>
      <div class="card-sub" id="product-matrix-sub"></div></div>
      <div class="card-actions">
        <button class="btn small" id="product-matrix-csv" type="button">CSV</button>
      </div>
    </div>
    <div class="drill-toolbar">
      <input id="product-matrix-search" class="drill-search" type="search"
        placeholder="Find a region, branch or advisor" aria-label="Filter organization">
      <span class="drill-hint" id="product-matrix-hint"></span>
      <span class="drill-toolbar-spacer"></span>
      ${pvDensitySwitch()}
      <button class="btn small" id="product-matrix-expand" type="button">Expand all</button>
      <button class="btn small" id="product-matrix-collapse" type="button">Collapse all</button>
    </div>
    <div class="table-wrap dgrid-wrap" id="product-matrix-grid"></div>
    <footer class="drill-legend" aria-label="How to read the product matrix">
      <div class="drill-legend-head">
        <span class="drill-legend-title">How to read</span>
        <span class="drill-legend-hint">One column per product group · amounts in EUR</span>
      </div>
      <div class="drill-legend-grid">
        <p>Each column is the booked value of that product group for the
          organization row on the left. <b>All products</b> is their sum.</p>
        <p>Expand a region to see its branches, then a branch to reach advisors.
          Every cell is scoped to your organization.</p>
        <p>Use the header arrows to sort siblings by any product group; the
          order is client-side and does not refetch the tree. Drag across cells
          and press Ctrl+C to copy with headers; Flat lists every advisor once
          with row numbers and column letters.</p>
      </div>
    </footer>
  </section>`,
};

function loadProductDrillPage() {
  return pvLoad(productDrillView);
}

function loadProductMatrixPage() {
  return pvLoad(productMatrixView);
}

const productNestedView = {
  id: "product_nested",
  label: "Nested product matrix",
  endpoint: "/api/product-drill/matrix",
  rootLevel: "region",
  defaultSort: "total",
  detail: "subgroup",
  childLevels: { region: "branch", branch: "advisor", advisor: null },
  tableClass: "product-matrix-grid product-matrix-detail",
  csvPrefix: "product-nested",
  ariaLabel: "Organization hierarchy with booked value by product group and subgroup.",
  ids: {
    grid: "product-nested-grid", sub: "product-nested-sub",
    hint: "product-nested-hint", search: "product-nested-search",
    expand: "product-nested-expand", collapse: "product-nested-collapse",
    csv: "product-nested-csv",
  },
  template: () => `<section class="card drill-report product-report product-report-nested">
    <div class="card-head"><div><h2>Booked value by group and subgroup</h2>
      <div class="card-sub" id="product-nested-sub"></div></div>
      <div class="card-actions">
        <button class="btn small" id="product-nested-csv" type="button">CSV</button>
      </div>
    </div>
    <div class="drill-toolbar">
      <input id="product-nested-search" class="drill-search" type="search"
        placeholder="Find a region, branch or advisor" aria-label="Filter organization">
      <span class="drill-hint" id="product-nested-hint"></span>
      <span class="drill-toolbar-spacer"></span>
      ${pvDensitySwitch()}
      <button class="btn small" id="product-nested-expand" type="button">Expand all</button>
      <button class="btn small" id="product-nested-collapse" type="button">Collapse all</button>
    </div>
    <div class="table-wrap dgrid-wrap" id="product-nested-grid"></div>
    <footer class="drill-legend" aria-label="How to read the nested product matrix">
      <div class="drill-legend-head">
        <span class="drill-legend-title">How to read</span>
        <span class="drill-legend-hint">Three-level header · booked value in EUR</span>
      </div>
      <div class="drill-legend-grid">
        <p>In Compact/Comfortable the header reads top to bottom:
          <b>measure → product group → subgroup</b>. Code and Name stay frozen
          while the product band scrolls. Flat replaces it with an Excel-style
          leaf sheet.</p>
        <p>Each leaf column is the booked value of one subgroup;
          <b>All products</b> is their sum. The full catalog stays visible,
          including zero-value groups and subgroups.</p>
        <p>Expand a region to see its branches, then a branch to reach advisors.
          Every cell is scoped to your organization; header arrows sort siblings
          without refetching the tree. Drag across cells and press Ctrl+C to
          copy with headers. Flat switches to an Excel-style leaf sheet with
          row numbers and column letters.</p>
      </div>
    </footer>
  </section>`,
};

function loadProductNestedPage() {
  return pvLoad(productNestedView);
}
