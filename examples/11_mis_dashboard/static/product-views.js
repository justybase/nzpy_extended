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
const PV_DENSITIES = new Set(["compact", "comfortable", "soft", "flat"]);

function pvReadDensity() {
  // A shared Flat link opens the density the sender used.
  if (FLAT_LINK_PARAM.density) return FLAT_LINK_PARAM.density;
  try {
    const saved = localStorage.getItem(PV_DENSITY_KEY);
    if (PV_DENSITIES.has(saved)) return saved;
  } catch { /* private mode */ }
  return "compact";
}

let pvDensityPreference = pvReadDensity();

// Spreadsheet-style cell selection is shared by all product views. The
// hierarchy drill has its own implementation because Flat mode is virtualised;
// these tables are small enough to walk the rendered cells directly.
const pvSelection = {
  anchor: null, focus: null, dragging: false, dragged: false,
};
// The product pages use the same mechanics as the hierarchy drill. Only the
// table adapter differs; keyboard handling (including Ctrl+Arrow edge jumps in
// Flat) is owned by GridSelectionController.
const pvGrid = new GridSelectionController({
  state: pvSelection,
  max: () => pvMaxCell(),
  cellAt: (row, col) => pvCellAt(row, col),
  apply: () => pvApplySelection(),
  copy: () => pvCopySelection(),
  focusTable: () => pvTable()?.focus({ preventScroll: true }),
  focusSearch: () => {
    const search = $(pvActiveView?.ids?.search);
    search?.focus();
    search?.select();
  },
  isFlat: () => pvActiveView?.density === "flat",
  ensureVisible: (row, col) => pvEnsureFlatCellVisible(row, col),
  openMenu: (x, y) => pvOpenMenu(x, y),
  onCellContext: (row, col) => pvSetFilterContext(row, col),
});
// Same header tools and saved-layout picker as the hierarchy drill Flat
// sheet. bindFlatState owns the option objects; each product view supplies its
// own state and the parts that differ (columns, header lookup, fallback sort),
// so reorder, filters, freeze and layouts cannot drift from the drill.
const pvFlatCache = new Map();

function pvFlat(view) {
  let bound = pvFlatCache.get(view.id);
  if (bound) return bound;
  bound = bindFlatState(view, {
    report: view.id,
    defaultSort: view.defaultSort,
    getColumns: () => pvColumns(view),
    headerElement: (key) => document.querySelector(
      `#${view.ids.grid} table.is-flat thead th[data-col="${key}"]`),
    // Value lists read the unfiltered leaf snapshot so deselected values can
    // always be selected again.
    sourceRows: () => view.flatSourceRows || [],
    valueFor: (row, column) => pvCustomValue(view, column, row?.cells),
    format: (value, fmt, column) => (column?.custom
      ? formatCustomColumnValue(value, column)
      : formatDrillValue(value, fmt)),
    render: () => pvRender(view),
    export: () => pvRenderExport(view),
    onLayoutApplied: () => {
      if (view.root) pvRender(view);
      pvSyncExport(view);
    },
    setSearchInput: (text) => {
      const search = $(view.ids.search);
      if (search) search.value = text;
    },
    onSearchApplied: () => { if (view.root) pvRender(view); },
  });
  pvFlatCache.set(view.id, bound);
  return bound;
}

function pvPreferences(view) {
  return pvFlat(view).prefs;
}

function pvColumnTools(view) {
  return pvFlat(view).tools;
}

// Rebuild the Export split button after a saved layout is applied; its href
// embeds the active order, filters, sort and frozen choice.
function pvSyncExport(view) {
  const host = $(view.ids.export);
  if (host && typeof host.__flatRebuild === "function") host.__flatRebuild();
}

// Keys in display order, used by freeze counts. `ordered()` does not consult
// `isLocked`, so this cannot recurse.
function pvDisplayKeys(view) {
  return pvFlat(view).displayKeys();
}

function pvDisplayColumns(view) {
  if (view.density !== "flat") return pvColumns(view);
  return pvFlat(view).displayColumns();
}

// Browser-only calculated columns. The spec array is stored per report, so a
// formula added in the product drill does not leak into the matrices. The
// shared controller owns the parser and the form; this view only supplies the
// base columns, a sample row and the persistence hooks.
const PV_CUSTOM_STORAGE_PREFIX = "mis.flatCustom.v1";

function pvCustomStorageKey(view) {
  return `${PV_CUSTOM_STORAGE_PREFIX}:${view.id}`;
}

const pvCustomCache = new Map();

function pvCustom(view) {
  let controller = pvCustomCache.get(view.id);
  if (controller) return controller;
  controller = createCustomColumns({
    prefix: view.id.replace(/_/g, "-"),
    getColumns: () => view.root?.columns || [],
    getSample: () => {
      const root = view.root;
      const row = root?.rows?.[0] || root?.total;
      return row ? { name: row.name || "Total", cells: row.cells } : null;
    },
    getState: () => view.customColumns || [],
    setState: (columns) => {
      view.customColumns = columns;
      writeCustomColumns(pvCustomStorageKey(view), columns);
    },
    onRemove: (key) => {
      view.flatSorts = (view.flatSorts || [])
        .filter((entry) => entry.key !== key);
      if (!view.flatSorts.length) {
        view.flatSorts = [{ key: view.defaultSort, dir: -1 }];
      }
      view.sort = view.flatSorts[0] || { key: view.defaultSort, dir: -1 };
      const filters = { ...(view.flatColumnFilters || {}) };
      delete filters[key];
      view.flatColumnFilters = filters;
      delete view.flatColumnWidths[key];
      view.flatColumnOrder = (view.flatColumnOrder || [])
        .filter((entry) => entry !== key);
      view.flatHiddenColumns = (view.flatHiddenColumns || [])
        .filter((entry) => entry !== key);
      pvPreferences(view).markDirty();
    },
    onChange: () => {
      if (view.root) pvRender(view);
      pvRenderExport(view);
    },
  });
  pvCustomCache.set(view.id, controller);
  return controller;
}

// Everything the sheet shows: the backend columns plus calculated leaves.
// Export links deliberately keep the backend order only, because the server
// cannot evaluate a browser formula.
function pvColumns(view) {
  const base = view.root?.columns || [];
  const custom = pvCustom(view).specs();
  return custom.length ? [...base, ...custom] : base;
}

function pvCustomValue(view, column, cells) {
  return column.custom ? pvCustom(view).value(column, cells) : undefined;
}

// Chips for every active filter, the search and hidden columns. The chip
// actions mutate the view state exactly like the header tools do.
function pvFilterBarConfig(view) {
  const clearSearch = () => {
    view.query = "";
    view.queryExpanded = false;
    const search = $(view.ids.search);
    if (search) search.value = "";
    pvRender(view);
  };
  return {
    columns: pvColumns(view),
    hidden: view.flatHiddenColumns || [],
    filters: view.flatColumnFilters || {},
    search: view.query,
    onClearFilter: (key) => {
      const next = { ...view.flatColumnFilters };
      delete next[key];
      view.flatColumnFilters = next;
      pvPreferences(view).markDirty();
      pvRender(view);
    },
    onClearSearch: clearSearch,
    onUnhide: (key) => {
      view.flatHiddenColumns = (view.flatHiddenColumns || [])
        .filter((item) => item !== key);
      pvPreferences(view).markDirty();
      pvRender(view);
    },
    onClearAll: () => {
      view.flatColumnFilters = {};
      view.flatHiddenColumns = [];
      view.query = "";
      view.queryExpanded = false;
      const search = $(view.ids.search);
      if (search) search.value = "";
      pvPreferences(view).markDirty();
      pvRender(view);
    },
  };
}

let pvActiveView = null;
let pvMenu = null;
// Cell under the last right-click, used by "Filter by this value".
let pvMenuCell = null;

function pvSetFilterContext(row, col) {
  const view = pvActiveView;
  const state = pvFlatState;
  if (!view || view.density !== "flat" || !state) {
    pvMenuCell = null;
    return;
  }
  const item = state.rows[row];
  const column = state.columns[col];
  if (!item || !column) {
    pvMenuCell = null;
    return;
  }
  const raw = column.custom
    ? pvCustomValue(view, column, item.cells)
    : item.cells?.[column.key];
  const blank = raw === null || raw === undefined || raw === "";
  pvMenuCell = {
    column,
    display: blank ? "" : String(column.custom
      ? formatCustomColumnValue(raw, column)
      : formatDrillValue(raw, column.fmt) ?? ""),
    blank,
  };
}
let pvDocWired = false;

function pvNodeKey(level, code) {
  return `${level}:${code}`;
}

function pvParams(view, level, parent) {
  const params = new URLSearchParams();
  if (level) params.set("level", level);
  if (parent) params.set("parent", parent);
  if (view.detail) params.set("detail", view.detail);
  if (state.from) params.set("from", state.from);
  if (state.to) params.set("to", state.to);
  if (state.asOf) params.set("as_of", state.asOf);
  params.set("attribution", state.attribution);
  return params;
}

async function pvRequest(view, level, parent, signal = null, suffix = "") {
  return fetchJSON(`${view.endpoint}${suffix}?${pvParams(view, level, parent)}`,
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
  view.flatSorts = [{ key: view.defaultSort, dir: -1 }];
  view.flatColumnWidths = {};
  view.flatHiddenColumns = [];
  view.flatFreezeCount = 2;
  view.expanding = false;
  view.flatLoaded = false;
  view.flatLoading = false;
  view.flatError = null;
  view.flatPriorExpanded = null;
  view.flatPanel = readFlatPanelPreference(view.id);
  view.customColumns = readCustomColumns(pvCustomStorageKey(view));
  view.panelIndex = 0;
  pvFlatState = null;
  pvFlatFrame = 0;
  pvFlatResizeObserver?.disconnect();
  pvFlatResizeObserver = null;
  if (!Array.isArray(view.flatColumnOrder)) view.flatColumnOrder = [];
  if (!view.flatColumnFilters || typeof view.flatColumnFilters !== "object"
      || Array.isArray(view.flatColumnFilters)) view.flatColumnFilters = {};
  if (typeof view.flatFreezeColumns !== "boolean") {
    view.flatFreezeColumns = true;
  }
  view.run = (view.run || 0) + 1;
  view.controller?.abort();
  view.controller = null;
}

function pvSortValue(row, key, view = null) {
  const spec = view?.customColumns?.length
    ? view.customColumns.find((column) => column.id === key)
    : null;
  if (spec) return pvCustom(view).value(spec, row.cells);
  return row.cells ? row.cells[key] : null;
}

// Sorting a Flat sheet resolves every comparison through pvSortValue; cache
// the custom spec lookup once instead of scanning the tiny array per cell.
function pvSortResolver(view) {
  const custom = view?.customColumns?.length
    ? new Map(view.customColumns.map((column) => [column.id, column]))
    : null;
  const controller = custom ? pvCustom(view) : null;
  return (row, key) => {
    const spec = custom?.get(key);
    return spec ? controller.value(spec, row.cells)
      : (row.cells ? row.cells[key] : null);
  };
}

function pvArrange(view, nodes) {
  const sort = view.sort;
  if (!sort.key) return [...nodes];
  return [...nodes].sort((a, b) => {
    const va = pvSortValue(a, sort.key, view);
    const vb = pvSortValue(b, sort.key, view);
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

function pvToolbar(view) {
  return $(view.ids.grid)?.closest(".drill-report")
    ?.querySelector(".drill-toolbar") || null;
}

function pvSyncButtons(view) {
  const toolbar = pvToolbar(view);
  syncGridToolbar(toolbar, {
    density: view.density,
    expanding: view.expanding,
    panel: view.flatPanel,
    // Only region-rooted product views receive a default expansion policy;
    // the product drill starts at groups and therefore has nothing to open.
    autoExpand: pvExpansionTargets(view).length > 0,
  });
  const auto = toolbar?.querySelector('[data-role="auto-expand"]');
  if (auto) {
    auto.checked = pvExpansionTargets(view).length > 0
      && pvAutoExpandPreference(view);
  }
}

// Region-scope first-load expansion, mirroring the hierarchy drill. The server
// returns a policy (level + region codes); the browser decides whether the
// saved preference allows applying it.
function pvExpansionTargets(view) {
  const policy = view.root?.default_expansion;
  if (!policy?.enabled || !Array.isArray(policy.codes) || !policy.codes.length) {
    return [];
  }
  const codes = new Set(policy.codes.map(String));
  return (view.root.rows || []).filter((row) =>
    row.has_children && row.code && codes.has(String(row.code)));
}

function pvAutoExpandKey(view) {
  return `mis.productAutoExpand.v1:${view.id}`;
}

function pvAutoExpandPreference(view) {
  try {
    return localStorage.getItem(pvAutoExpandKey(view)) !== "off";
  } catch {
    return true;
  }
}

async function pvExpandDefaults(view) {
  const targets = pvExpansionTargets(view);
  if (!targets.length || view.density === "flat") return false;
  const pageId = pageRequestId;
  try {
    for (const row of targets) {
      const key = pvNodeKey(row.level, row.code);
      if (!view.children.has(key)) {
        await pvLoadChildren(view, row);
        if (pageId !== pageRequestId) return false;
      }
      view.expanded.add(key);
    }
    return true;
  } catch (err) {
    if (pageId === pageRequestId) {
      showToast(`Could not auto-expand ${targets.map((row) => row.name)
        .join(", ")}: ${err.message}`);
    }
    return false;
  }
}

function pvTogglePanel(view) {
  if (view.density !== "flat") return;
  view.flatPanel = !view.flatPanel;
  setFlatPanelPreference(view.flatPanel, view.id);
  pvSyncButtons(view);
  pvRender(view);
  // Panel mode is part of the saved layout.
  pvPreferences(view).markDirty();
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
    // Every product page can load every level in one bulk request derived from
    // the same cached aggregation. The old path issued one request per region,
    // branch or subgroup; a 10k-product catalogue made Flat unusable. The
    // matrix and the product drill expose the same /tree contract.
    {
      try {
        const tree = await pvRequest(view, null, null, controller.signal, "/tree");
        if (cancelled()) return false;
        for (const [key, payload] of Object.entries(tree.levels || {})) {
          view.children.set(key, payload);
        }
        let changed = true;
        while (changed) {
          changed = false;
          for (const row of pvFlatten(view)) {
            const key = pvNodeKey(row.level, row.code);
            if (row.has_children && !view.expanded.has(key)) {
              view.expanded.add(key);
              changed = true;
            }
          }
        }
        pvRender(view);
        return !cancelled();
      } catch (err) {
        if (err?.name === "AbortError") return false;
        // An older backend may not expose /tree: fall back to batched loads.
      }
    }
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

function pvCellNode(view, column, cells, row, columnIndex) {
  const td = document.createElement("td");
  td.dataset.col = column.key;
  td.dataset.pvCol = String(columnIndex);
  const value = column.custom
    ? pvCustomValue(view, column, cells)
    : (cells ? cells[column.key] : null);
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
    if (column.custom) td.classList.add("dgrid-custom-cell");
    if (typeof value === "number" && value < 0) td.classList.add("neg");
    td.textContent = column.custom
      ? formatCustomColumnValue(value, column)
      : formatDrillValue(value, column.fmt);
    if (column.custom) {
      td.title = `= ${column.formula}`;
    } else if (value !== null && value !== undefined) {
      td.title = String(value);
    }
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

// `direction` is 1/-1 for an explicit sort, 0 to append/remove the key in the
// multi-key sort, or null to toggle the primary key (plain header click).
function pvApplySort(view, key, direction = null) {
  const current = view.sort;
  const sorts = [...(view.flatSorts || [])];
  if (direction === 0) {
    const existing = sorts.findIndex((entry) => entry.key === key);
    if (existing >= 0) sorts.splice(existing, 1);
    else sorts.push({ key, dir: 1 });
  } else {
    const existing = sorts.findIndex((entry) => entry.key === key);
    const dir = direction === 1 || direction === -1
      ? direction
      : (current.key === key && existing >= 0 ? -sorts[existing].dir : -1);
    if (existing >= 0) sorts.splice(existing, 1);
    sorts.unshift({ key, dir });
  }
  view.flatSorts = sorts.slice(0, 4);
  view.sort = view.flatSorts[0] || { key: view.defaultSort, dir: -1 };
  pvRender(view);
  if (view.density === "flat") {
    pvPreferences(view).markDirty();
    pvRenderExport(view);
  }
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

function pvFlatGroupStarts(view) {
  const spec = view.root?.header_rows;
  const leaf = spec?.[spec.length - 1] || [];
  return new Set(leaf.filter((cell) => cell.group_start && cell.sort)
    .map((cell) => cell.sort));
}

function pvFlatFilteredRows(view, rows, columns = null) {
  let filtered = rows;
  const query = view.query.trim().toLowerCase();
  if (query) {
    filtered = filtered.filter((row) =>
      `${row.name} ${row.code} ${row.subtitle} ${row.pathText}`
        .toLowerCase().includes(query));
  }
  return pvColumnTools(view).filterRows(
    filtered, view.flatColumnFilters || {},
    columns || pvDisplayColumns(view));
}

function pvFlatLeafRows(view, filtered = true) {
  const allRows = pvFlatten(view);
  const byKey = new Map(allRows.map(
    (row) => [pvNodeKey(row.level, row.code), row]));
  const rows = allRows.filter((row) => !row.has_children).map((row) => {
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
  const arranged = pvArrange(view, rows);
  // Flat is one global sheet: honour every Shift-click sort key, not just the
  // primary one used by the grouped tree views.
  const sorted = view.density === "flat"
    ? flatSortRows(arranged, view.flatSorts?.length
      ? view.flatSorts : [view.sort], pvSortResolver(view))
    : arranged;
  return filtered ? pvFlatFilteredRows(view, sorted) : sorted;
}

function pvSelectRow(row, extend = false) {
  pvGrid.selectRow(row, extend);
}

function pvSelectColumn(col, extend = false) {
  pvGrid.selectColumn(col, extend);
}

function pvFlatHeaderCell(view, column, groupStarts) {
  const th = document.createElement("th");
  th.scope = "col";
  th.dataset.col = column.key;
  if (column.custom) {
    th.className = "num";
    th.textContent = drillColumnHeader(column);
    if (view.density === "flat") pvColumnTools(view).decorateHeader(th, column);
    const arrow = document.createElement("span");
    arrow.className = "arrow";
    arrow.textContent = view.density === "flat"
      ? flatSortArrow(view.flatSorts?.length ? view.flatSorts : [view.sort],
        column.key)
      : (view.sort.key === column.key
        ? (view.sort.dir === 1 ? " ▲" : " ▼") : "");
    th.appendChild(arrow);
    th.addEventListener("click", (event) => pvApplySort(
      view, column.key, event.shiftKey ? 0 : null));
    pvDecorateCustomHeader(th, view, column);
    return th;
  }
  th.className = column.fmt === "str" ? "" : "num";
  const label = view.detail === "subgroup" && column.label.includes(" · ")
    ? column.label.split(" · ").pop() : column.label;
  th.textContent = drillColumnHeader({ ...column, label });
  if (view.density === "flat") pvColumnTools(view).decorateHeader(th, column);
  if (column.description) th.title = column.description;
  if (groupStarts.has(column.key)) th.classList.add("pv-level-group");
  const arrow = document.createElement("span");
  arrow.className = "arrow";
  arrow.textContent = view.density === "flat"
    ? flatSortArrow(view.flatSorts?.length ? view.flatSorts : [view.sort],
      column.key)
    : (view.sort.key === column.key
      ? (view.sort.dir === 1 ? " ▲" : " ▼") : "");
  th.appendChild(arrow);
  th.addEventListener("click", (event) => pvApplySort(
    view, column.key, event.shiftKey ? 0 : null));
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

// Flat rows are a windowed sheet, exactly like the hierarchy drill. Geometry
// comes from grid-mechanics.js so both sheets share one contract. A 10k-row
// product or matrix Flat report therefore mounts roughly one screen of cells,
// not 10k × column cells.
const PV_FLAT_ROW_HEIGHT = FLAT_ROW_HEIGHT;
const PV_FLAT_HEADER_HEIGHT = FLAT_HEADER_HEIGHT;
const PV_FLAT_OVERSCAN = FLAT_OVERSCAN;
let pvFlatState = null;
let pvFlatFrame = 0;
let pvFlatResizeObserver = null;

function pvUpdateFlatSummary(view, rows, allRows) {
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
    const mode = view.flatPanel ? "Panel" : "Flat";
    hint.textContent = view.flatLoading
      ? `${mode} · loading all rows`
      : view.query || Object.keys(view.flatColumnFilters || {}).length
        ? `${mode} · filtered · ${rows.length} rows`
        : `${mode} · ${rows.length} rows`;
  }
}

function pvFlatSpacer(height, columnCount) {
  const tr = document.createElement("tr");
  tr.className = "flat-spacer";
  tr.setAttribute("aria-hidden", "true");
  tr.setAttribute("role", "presentation");
  const td = document.createElement("td");
  td.colSpan = columnCount;
  td.style.height = `${Math.max(0, height)}px`;
  tr.appendChild(td);
  return tr;
}

function pvFlatRow(view, row, rowIndex, columns, groupStarts, offsets = []) {
  const tr = document.createElement("tr");
  tr.className = `drill-row drill-row-${PV_CLASS[row.level] || "advisor"}`;
  tr.dataset.row = String(rowIndex);
  tr.dataset.key = pvNodeKey(row.level, row.code);
  tr.__pvCells = row.cells;
  tr.__pvRow = row;
  const number = document.createElement("th");
  number.className = "flat-rownum";
  number.scope = "row";
  number.dataset.row = String(rowIndex);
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
    const td = pvCellNode(view, column, row.cells, flatRow, columnIndex);
    if (groupStarts.has(column.key)) td.classList.add("pv-level-group");
    if (flatZoneStart(columnIndex)) td.classList.add("flat-zone-start");
    flatDecorateFrozen(td, columnIndex, offsets, 3);
    tr.appendChild(td);
  });
  return tr;
}

function pvRenderFlatBody(force = false) {
  const state = pvFlatState;
  if (!state) return;
  const { view, host, tbody, columns, rows, groupStarts, offsets } = state;
  const rowCount = rows.length;
  const rowHeight = state.rowHeight || PV_FLAT_ROW_HEIGHT;
  const headerHeight = state.headerHeight || PV_FLAT_HEADER_HEIGHT;
  if (!rowCount) {
    if (!force && state.empty) return;
    state.empty = true;
    state.start = 0;
    state.end = 0;
    const message = view.query || Object.keys(view.flatColumnFilters || {}).length
      ? "No product or organization member matches the filter."
      : "No leaf rows in your scope.";
    const status = document.createElement("tbody");
    pvFlatStatusRow(status, columns, message);
    tbody.replaceChildren(...status.childNodes);
    return;
  }
  state.empty = false;
  const scrollTop = Math.max(0, host.scrollTop);
  const viewport = Math.max(rowHeight, host.clientHeight - headerHeight);
  const first = Math.min(rowCount - 1, Math.floor(scrollTop / rowHeight));
  const visible = Math.ceil(viewport / rowHeight);
  const start = Math.max(0, first - PV_FLAT_OVERSCAN);
  const end = Math.min(rowCount, first + visible + PV_FLAT_OVERSCAN);
  if (!force && start === state.start && end === state.end) {
    return;
  }
  state.start = start;
  state.end = end;
  const fragment = document.createDocumentFragment();
  if (start > 0) {
    fragment.appendChild(pvFlatSpacer(
      start * rowHeight, columns.length + 1));
  }
  for (let index = start; index < end; index += 1) {
    fragment.appendChild(pvFlatRow(
      view, rows[index], index, columns, groupStarts, state.offsets));
  }
  if (end < rowCount) {
    fragment.appendChild(pvFlatSpacer(
      (rowCount - end) * rowHeight, columns.length + 1));
  }
  tbody.replaceChildren(fragment);
  pvApplySelection();
}

function pvScheduleFlatBody() {
  if (pvActiveView?.density !== "flat" || !pvFlatState) return;
  if (pvFlatFrame) return;
  pvFlatFrame = requestAnimationFrame(() => {
    pvFlatFrame = 0;
    pvRenderFlatBody(false);
  });
}

function pvEnsureFlatCellVisible(row, col) {
  if (pvActiveView?.density !== "flat" || !pvFlatState) return false;
  const state = pvFlatState;
  if (!state.rows.length) return false;
  const host = state.host;
  const rowHeight = state.rowHeight || PV_FLAT_ROW_HEIGHT;
  const headerHeight = state.headerHeight || PV_FLAT_HEADER_HEIGHT;
  const rowTop = row * rowHeight;
  const rowBottom = rowTop + rowHeight;
  const viewTop = host.scrollTop + headerHeight;
  const viewBottom = host.scrollTop + host.clientHeight;
  let moved = false;
  if (rowTop < viewTop) {
    host.scrollTop = Math.max(0, rowTop - headerHeight);
    moved = true;
  } else if (rowBottom > viewBottom) {
    host.scrollTop = Math.max(0, rowBottom - host.clientHeight);
    moved = true;
  }
  if (moved || row < state.start || row >= state.end) {
    pvRenderFlatBody(true);
  }
  return moved;
}

function pvPanelValue(view, column, row) {
  const value = document.createElement("div");
  value.className = "flat-panel-value";
  if (!row) {
    value.textContent = "—";
    return value;
  }
  const raw = column.custom
    ? pvCustomValue(view, column, row.cells)
    : row.cells?.[column.key];
  if (column.key === "name") {
    const name = document.createElement("span");
    name.className = "drill-name";
    name.textContent = raw ?? "";
    value.appendChild(name);
    if (row.subtitle) {
      const detail = document.createElement("small");
      detail.textContent = row.subtitle;
      value.appendChild(detail);
    }
    return value;
  }
  if (column.fmt !== "str") value.classList.add("is-num");
  if (typeof raw === "number" && raw < 0) value.classList.add("is-neg");
  value.textContent = column.custom
    ? formatCustomColumnValue(raw, column)
    : formatDrillValue(raw, column.fmt);
  return value;
}

function pvRenderPanel(view) {
  const host = $(view.ids.grid);
  if (!host || !view.root) return;
  pvFlatState = null;
  pvFlatResizeObserver?.disconnect();
  pvFlatResizeObserver = null;
  const columns = pvDisplayColumns(view);
  const allRows = view.flatLoaded ? pvFlatLeafRows(view, false) : [];
  view.flatSourceRows = allRows;
  const rows = view.flatLoaded ? pvFlatFilteredRows(view, allRows) : [];
  renderFlatFilterBar(
    host.closest(".drill-report"), pvFilterBarConfig(view));
  view.panelIndex = renderFlatPanel(host, {
    rows, columns,
    index: view.panelIndex,
    label: "Flat record panel",
    title: (row) => row.name,
    subtitle: (row) => [
      PV_LEVEL[row.level] || row.level,
      row.subtitle,
      row.pathText,
    ].filter(Boolean).join(" · "),
    columnLabel: (column) => drillColumnHeader(column),
    columnType: (column) => pvColumnTools(view).typeLabel(column),
    sort: view.sort,
    filters: view.flatColumnFilters,
    renderValue: (column, row) => pvPanelValue(view, column, row),
    onIndex: (index) => { view.panelIndex = index; },
    onSort: (column) => pvApplySort(view, column.key),
    onFilter: (button, column) => pvColumnTools(view).openValueList(
      button, column, view.flatSourceRows || []),
    emptyTitle: view.flatLoading ? "Loading leaf rows" : "No leaf rows",
    emptyMessage: !view.flatLoaded
      ? (view.flatLoading
        ? "Loading all leaf rows…"
        : (view.flatError
          ? `Could not load leaf rows: ${view.flatError}`
          : "No leaf rows loaded. Switch to Compact and expand the tree."))
      : (view.query || Object.keys(view.flatColumnFilters || {}).length
        ? "No product or organization member matches the filter."
        : "No leaf rows in your scope."),
  });
  pvUpdateFlatSummary(view, rows, allRows);
}

function pvRenderFlat(view) {
  const host = $(view.ids.grid);
  if (!host || !view.root) return;
  const scrollTop = host.scrollTop;
  const scrollLeft = host.scrollLeft;
  const columns = pvDisplayColumns(view);
  const allRows = view.flatLoaded ? pvFlatLeafRows(view, false) : [];
  view.flatSourceRows = allRows;
  const rows = view.flatLoaded ? pvFlatFilteredRows(view, allRows) : [];
  const groupStarts = pvFlatGroupStarts(view);
  pvFlatState = null;
  renderFlatFilterBar(
    host.closest(".drill-report"), pvFilterBarConfig(view));
  const table = document.createElement("table");
  table.className = `grid dgrid-table drill-table product-grid is-flat `
    + `${view.tableClass}`
    + (view.flatFreezeColumns ? "" : " is-unfrozen");
  table.tabIndex = 0;
  table.setAttribute("aria-label",
    "Excel-style product leaves. Row numbers and column letters select whole " +
    "rows or columns; drag across cells and press Ctrl+C to copy.");
  table.setAttribute("aria-rowcount",
    String((view.flatLoaded ? rows.length : 0) + 2));
  table.setAttribute("aria-colcount", String(columns.length + 1));

  const colgroup = document.createElement("colgroup");
  const gutter = document.createElement("col");
  gutter.style.width = `${FLAT_GUTTER}px`;
  colgroup.appendChild(gutter);
  const widths = columns.map((column) => pvColumnTools(view).widthFor(
    column, flatColumnWidth(column, { detail: view.detail })));
  columns.forEach((column, index) => {
    const col = document.createElement("col");
    col.style.width = `${widths[index]}px`;
    colgroup.appendChild(col);
  });
  table.appendChild(colgroup);
  const freezeCount = view.flatFreezeColumns ? view.flatFreezeCount : 0;
  const offsets = flatFreezeOffsets(columns, freezeCount,
    (column, index) => widths[index]);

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
    flatDecorateFrozen(th, index, offsets, 8);
    letterRow.appendChild(th);
  });
  const colRow = document.createElement("tr");
  colRow.className = "dgrid-col-row";
  const gutterHead = document.createElement("th");
  gutterHead.className = "flat-gutter-head";
  gutterHead.scope = "col";
  colRow.appendChild(gutterHead);
  columns.forEach((column, index) => {
    const th = pvFlatHeaderCell(view, column, groupStarts);
    if (flatZoneStart(index)) th.classList.add("flat-zone-start");
    flatDecorateFrozen(th, index, offsets, 7);
    colRow.appendChild(th);
  });
  thead.append(letterRow, colRow);
  table.appendChild(thead);

  const tbody = document.createElement("tbody");
  table.appendChild(tbody);
  host.innerHTML = "";
  host.appendChild(table);
  host.scrollTop = scrollTop;
  host.scrollLeft = scrollLeft;

  if (!view.flatLoaded) {
    const message = view.flatLoading
      ? "Loading all leaf rows…"
      : view.flatError
        ? `Could not load leaf rows: ${view.flatError}`
        : "No leaf rows loaded. Switch to Compact and expand the tree.";
    pvFlatStatusRow(tbody, columns, message);
    pvUpdateFlatSummary(view, rows, allRows);
    return;
  }

  pvFlatState = {
    view, host, table, tbody, columns, rows, groupStarts, offsets,
    start: -1, end: -1, empty: false,
    headerHeight: flatMeasureHeader(thead, PV_FLAT_HEADER_HEIGHT),
    rowHeight: PV_FLAT_ROW_HEIGHT,
  };
  pvRenderFlatBody(true);
  const firstRow = tbody.querySelector("tr.drill-row");
  const measured = flatMeasureRow(firstRow, PV_FLAT_ROW_HEIGHT);
  if (measured !== pvFlatState.rowHeight) {
    pvFlatState.rowHeight = measured;
    pvRenderFlatBody(true);
  }
  pvFlatResizeObserver?.disconnect();
  if (typeof ResizeObserver !== "undefined") {
    pvFlatResizeObserver = new ResizeObserver(() => {
      if (pvFlatState?.host === host) pvRenderFlatBody(false);
    });
    pvFlatResizeObserver.observe(host);
  }
  pvUpdateFlatSummary(view, rows, allRows);
}

function pvSyncDensityButtons(view) {
  pvSyncButtons(view);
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
  pvPreferences(view).setVisible(next === "flat");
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
  return pvGrid.bounds();
}

function pvApplySelection() {
  const table = pvTable();
  if (!table?.tBodies[0]) return;
  const bounds = pvSelectionBounds();
  const max = pvMaxCell();
  for (const tr of table.tBodies[0].rows) {
    const row = tr.dataset.row !== undefined
      ? Number(tr.dataset.row) : tr.sectionRowIndex;
    if (!Number.isFinite(row)) continue;
    for (const td of tr.cells) {
      if (!td.dataset.col) continue;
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
    const row = Number(gutter.dataset.row ?? tr.dataset.row);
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
  pvGrid.selectCell(row, col, extend);
}

function pvClearSelection(apply = true) {
  pvGrid.clear(apply);
}

function pvMaxCell() {
  if (pvActiveView?.density === "flat" && pvFlatState) {
    return { rows: pvFlatState.rows.length, cols: pvFlatState.columns.length };
  }
  const table = pvTable();
  const tbody = table?.tBodies[0];
  const dataRows = [...(tbody?.rows || [])].filter(
    (row) => row.querySelector("td[data-pv-col]"));
  if (!dataRows.length) return { rows: 0, cols: 0 };
  return {
    rows: dataRows.length,
    cols: dataRows[0].querySelectorAll("td[data-pv-col]").length,
  };
}

function pvSelectAllCells() {
  pvGrid.selectAll();
}

function pvMoveSelection(deltaRow, deltaCol, extend = false) {
  pvGrid.move(deltaRow, deltaCol, extend);
}

function pvCellAt(row, col) {
  const tbody = pvTable()?.tBodies[0];
  if (!tbody) return null;
  const tr = pvActiveView?.density === "flat"
    ? tbody.querySelector(`tr[data-row="${row}"]`)
    : tbody.rows[row];
  return tr?.querySelector(`td[data-pv-col="${col}"]`) || null;
}

function pvCopyValue(view, column, cells, row) {
  if (!cells) return "";
  if (column.key === "name") {
    return [cells.name, row?.subtitle].filter(Boolean).join(" ");
  }
  const value = column.custom
    ? pvCustomValue(view, column, cells)
    : cells[column.key];
  return value === null || value === undefined ? "" : String(value);
}

async function pvCopySelection() {
  const bounds = pvSelectionBounds();
  const view = pvActiveView;
  const table = pvTable(view);
  const tbody = table?.tBodies[0];
  const columns = view ? pvDisplayColumns(view) : [];
  if (!bounds || !tbody || !columns.length) {
    showToast("Select cells first, then copy.");
    return false;
  }
  const clean = (value) => String(value ?? "").replace(/[\t\r\n]+/g, " ");
  const header = columns.slice(bounds.c1, bounds.c2 + 1).map((column) => ({
    value: clean(drillColumnHeader(column)), numeric: false,
  }));
  const flat = view.density === "flat" ? pvFlatState : null;
  const rows = [];
  for (let row = bounds.r1; row <= bounds.r2; row += 1) {
    const tr = flat ? null : tbody.rows[row];
    const cells = flat ? flat.rows[row]?.cells : tr?.__pvCells;
    if (!cells) continue;
    const sourceRow = flat ? flat.rows[row] : tr?.__pvRow;
    const line = [];
    for (let col = bounds.c1; col <= bounds.c2; col += 1) {
      const column = columns[col];
      if (!column) continue;
      const value = clean(pvCopyValue(view, column, cells, sourceRow));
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
  const filterable = pvActiveView?.density === "flat"
    && Boolean(pvMenuCell);
  pvMenu.querySelectorAll(
    '[data-action="filter-value"], [data-action="exclude-value"]')
    .forEach((item) => { item.hidden = !filterable; });
  pvMenu.querySelectorAll(".flat-only.menu-sep").forEach(
    (item) => { item.hidden = !filterable; });
  if (filterable) {
    const label = pvMenuCell.blank ? "(Blanks)" : pvMenuCell.display;
    pvMenu.querySelector('[data-action="filter-value"]').textContent =
      `Filter by “${label}”`;
    pvMenu.querySelector('[data-action="exclude-value"]').textContent =
      `Exclude “${label}”`;
  }
  pvMenu.hidden = false;
  pvMenu.style.left = "0px";
  pvMenu.style.top = "0px";
  const rect = pvMenu.getBoundingClientRect();
  pvMenu.style.left = `${Math.max(8, Math.min(x, window.innerWidth - rect.width - 8))}px`;
  pvMenu.style.top = `${Math.max(8, Math.min(y, window.innerHeight - rect.height - 8))}px`;
  pvMenu.querySelector('[role="menuitem"]:not([disabled]):not([hidden])')?.focus();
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
    <button type="button" role="menuitem" data-action="filter-value">Filter by this value</button>
    <button type="button" role="menuitem" data-action="exclude-value">Exclude this value</button>
    <div class="menu-sep flat-only" role="separator"></div>
    <button type="button" role="menuitem" data-action="clear">Clear selection<span class="menu-shortcut">Esc</span></button>`;
  document.body.appendChild(pvMenu);
  pvMenu.addEventListener("click", async (event) => {
    const item = event.target.closest("[data-action]");
    if (!item || item.disabled) return;
    const action = item.dataset.action;
    pvCloseMenu();
    if (action === "copy") await pvCopySelection();
    else if (action === "select-all") pvSelectAllCells();
    else if (action === "filter-value" || action === "exclude-value") {
      if (pvMenuCell) {
        pvColumnTools(pvActiveView).filterByCell(
          pvMenuCell.column, pvMenuCell.display, action === "exclude-value");
      }
    } else if (action === "clear") pvClearSelection();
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
  if (!host || host.dataset.pvWired === "1") return;
  host.dataset.pvWired = "1";
  host.addEventListener("scroll", () => {
    if (pvActiveView?.density === "flat") pvScheduleFlatBody();
  }, { passive: true });
  pvGrid.wire(host, {
    cellFromEvent: (event) => event.target.closest("td[data-col]"),
    coordsFromCell: (td) => ({
      row: Number(td.parentElement.dataset.row
        ?? td.parentElement.sectionRowIndex),
      col: Number(td.dataset.pvCol ?? td.cellIndex),
    }),
    preventDefaultOnPointerDown: true,
    onEscape: () => pvCloseMenu(),
  });
}

// A calculated column shows its formula on hover and carries the same remove
// affordance as the hierarchy drill. Kept in one helper so the compact header,
// the matrix band and the Flat sheet cannot drift.
function pvDecorateCustomHeader(th, view, column) {
  th.classList.add("dgrid-custom-head");
  const description = `= ${column.formula}. Calculated in this browser from `
    + "the visible report values; clipboard copy includes it, XLSB exports do not.";
  th.title = description;
  th.setAttribute("aria-label", `${column.label}. ${description}`);
  const remove = document.createElement("button");
  remove.type = "button";
  remove.className = "drill-col-remove";
  remove.textContent = "×";
  remove.title = `Remove the custom column “${column.label}”`;
  remove.setAttribute("aria-label", `Remove the custom column ${column.label}`);
  remove.addEventListener("click", (event) => {
    event.preventDefault();
    event.stopPropagation();
    pvCustom(view).remove(column.id);
  });
  th.appendChild(remove);
}

function pvCustomHeaderCell(view, column) {
  const th = document.createElement("th");
  th.scope = "col";
  th.className = "num";
  th.dataset.col = column.key;
  th.textContent = drillColumnHeader(column);
  const arrow = document.createElement("span");
  arrow.className = "arrow";
  arrow.textContent = view.sort.key === column.key
    ? (view.sort.dir === 1 ? " ▲" : " ▼") : "";
  th.appendChild(arrow);
  th.addEventListener("click", () => pvApplySort(view, column.key));
  pvDecorateCustomHeader(th, view, column);
  return th;
}

function pvRenderHeader(thead, view, columns) {
  // Optional three-row header contract: measure band, product group, subgroup.
  // Cells may span rows or columns so Code/Name and All products stay pinned
  // while the full product catalog scrolls horizontally.
  const spec = Array.isArray(view.root.header_rows) && view.root.header_rows.length
    ? view.root.header_rows : null;
  const custom = columns.filter((column) => column.custom);
  if (spec) {
    spec.forEach((cells, level) => {
      const tr = document.createElement("tr");
      tr.className = level === 0 ? "dgrid-group-row pv-header-row"
        : level === spec.length - 1 ? "dgrid-col-row pv-header-row"
        : "dgrid-group-row pv-header-row pv-header-subrow";
      for (const cell of cells) {
        tr.appendChild(pvHeaderSpecCell(view, cell));
      }
      // Calculated columns are one self-contained band: they span every
      // header row, so they never break the measure → group → subgroup
      // colspans the backend declared.
      if (level === 0 && custom.length) {
        for (const column of custom) {
          const th = pvCustomHeaderCell(view, column);
          th.rowSpan = spec.length;
          tr.appendChild(th);
        }
      }
      thead.appendChild(tr);
    });
    return;
  }

  const groups = view.root.groups || [];
  if (groups.length || custom.length) {
    const groupRow = document.createElement("tr");
    groupRow.className = "dgrid-group-row";
    for (const group of groups) {
      const th = document.createElement("th");
      th.colSpan = group.span;
      th.textContent = group.label;
      if (group.description) th.title = group.description;
      groupRow.appendChild(th);
    }
    if (custom.length) {
      const th = document.createElement("th");
      th.colSpan = custom.length;
      th.textContent = "Custom · browser only";
      th.title = "Calculated in this browser; XLSB exports keep the server columns";
      groupRow.appendChild(th);
    }
    thead.appendChild(groupRow);
  }
  const colRow = document.createElement("tr");
  colRow.className = "dgrid-col-row";
  columns.forEach((column) => {
    if (column.custom) {
      colRow.appendChild(pvCustomHeaderCell(view, column));
      return;
    }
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
    if (view.flatPanel) {
      pvRenderPanel(view);
      return;
    }
    pvRenderFlat(view);
    return;
  }
  pvFlatState = null;
  pvFlatFrame = 0;
  pvFlatResizeObserver?.disconnect();
  pvFlatResizeObserver = null;
  const scrollTop = host.scrollTop;
  const scrollLeft = host.scrollLeft;
  // Render backend cells verbatim. Never sum child rows into a parent: parent
  // rows may use another source and do not need to reconcile with descendants.
  const allRows = pvAttachView(view, pvFlatten(view));
  const rows = pvFilter(view, allRows);
  const columns = pvColumns(view);
  const table = document.createElement("table");
  table.className = `grid dgrid-table drill-table product-grid ${view.tableClass}`
    + (view.density === "comfortable" ? " is-comfortable" : "")
    + (view.density === "soft" ? " is-soft" : "");
  table.tabIndex = 0;
  table.setAttribute("aria-label", view.ariaLabel);

  const thead = document.createElement("thead");
  pvRenderHeader(thead, view, columns);
  table.appendChild(thead);

  const tbody = document.createElement("tbody");
  const appendCells = (tr, cells, row) => {
    columns.forEach((column, index) => {
      tr.appendChild(pvCellNode(view, column, cells, row, index));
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

function pvExportHref(view, layout) {
  const matrix = view.endpoint.endsWith("/matrix");
  const base = matrix
    ? "/api/product-drill/matrix/export/xlsb"
    : "/api/product-drill/export/xlsb";
  const params = new URLSearchParams();
  if (matrix) params.set("detail", view.detail || "group");
  if (state.from) params.set("from", state.from);
  if (state.to) params.set("to", state.to);
  if (state.asOf) params.set("as_of", state.asOf);
  params.set("attribution", state.attribution);
  params.set("layout", layout);
  if (layout === "report" && view.density === "flat") {
    flatAppendLayout(params, {
      column_order: view.flatColumnOrder,
      filters: view.flatColumnFilters,
      sort: view.sort,
      sorts: view.flatSorts,
      column_widths: view.flatColumnWidths,
      hidden_columns: view.flatHiddenColumns,
      freeze_columns: view.flatFreezeColumns,
      freeze_count: view.flatFreezeCount,
      search: view.query,
    }, pvColumns(view));
  }
  return `${base}?${params}`;
}

function pvExportItems(view) {
  const matrix = view.endpoint.endsWith("/matrix");
  return [
    {
      label: "XLSB",
      description: matrix
        ? "Styled report — all organization leaves"
        : "Styled report — all products",
      href: pvExportHref(view, "report"),
      title: "Export the complete leaf table to XLSB with report styling",
    },
    {
      label: "XLSB simple",
      description: "Plain filterable table",
      href: pvExportHref(view, "simple"),
      title: "Export the complete leaf table to XLSB as a plain table",
    },
  ];
}

function pvRenderExport(view) {
  flatRefreshExport($(view.ids.export), () => pvExportItems(view));
}

function pvWire(view) {
  const search = $(view.ids.search);
  const debounced = flatDebounce(() => {
    pvRender(view);
    if (view.density !== "flat" && view.query.trim().length >= 2
        && !view.queryExpanded) {
      view.queryExpanded = true;
      void pvExpandAll(view);
    }
  }, 140);
  view.searchDebounce = debounced;
  search?.addEventListener("input", (event) => {
    view.query = event.target.value;
    if (!view.query.trim()) view.queryExpanded = false;
    debounced();
  });
  $(view.ids.expand)?.addEventListener("click", () => void pvExpandAll(view));
  $(view.ids.collapse)?.addEventListener("click", () => pvCollapseAll(view));
  $(view.ids.panel)?.addEventListener("click", () => pvTogglePanel(view));
  pvCustom(view).mount();
  pvToolbar(view)?.querySelector('[data-role="auto-expand"]')
    ?.addEventListener("change", async (event) => {
      try {
        localStorage.setItem(pvAutoExpandKey(view),
          event.target.checked ? "on" : "off");
      } catch { /* private mode */ }
      if (!event.target.checked) return;
      const pageId = pageRequestId;
      await pvExpandDefaults(view);
      if (pageId === pageRequestId) pvRender(view);
    });
  pvRenderExport(view);
  document.querySelectorAll("#custom-page .density-option").forEach((button) => {
    button.addEventListener("click", () => pvSetDensity(view, button.dataset.density));
  });
  pvWireSelection(view);
  pvSyncDensityButtons(view);
  pvSyncButtons(view);
  const prefs = pvPreferences(view);
  prefs.mount(document.querySelector("#custom-page .drill-toolbar"));
  prefs.setVisible(view.density === "flat");
  void prefs.load().then(() => pvRenderExport(view));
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
    pvSyncButtons(view);
    if (view.density === "flat") {
      view.flatPriorExpanded = new Set(view.expanded);
      void pvEnsureFlatRows(view);
    } else {
      // Region-scoped users see their own region open on the first paint,
      // unless they turned the toolbar preference off.
      if (pvAutoExpandPreference(view)) {
        await pvExpandDefaults(view);
        if (pageId !== pageRequestId) return;
      }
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
  ariaLabel: "Product hierarchy. Click a group or subgroup to expand it.",
  ids: {
    grid: "product-drill-grid", sub: "product-drill-sub",
    hint: "product-drill-hint", search: "product-drill-search",
    expand: "product-drill-expand", collapse: "product-drill-collapse",
    export: "product-drill-export", panel: "product-drill-panel",
  },
  template: () => `<section class="card drill-report product-report">
    <div class="card-head"><div><h2>Product measures</h2>
      <div class="card-sub" id="product-drill-sub"></div></div>
      <div class="card-actions">
        <span id="product-drill-export"></span>
      </div>
    </div>
    ${renderGridToolbar({
      searchId: "product-drill-search", hintId: "product-drill-hint",
      panelId: "product-drill-panel",
      expandId: "product-drill-expand", collapseId: "product-drill-collapse",
      placeholder: "Find a group, subgroup or product",
      ariaLabel: "Filter products",
      extra: renderColumnButton("product-drill"),
    })}
    ${renderCustomColumnForm("product-drill")}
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
  ariaLabel: "Organization hierarchy with booked value by product group. "
    + "Click a group or subgroup to expand it.",
  ids: {
    grid: "product-matrix-grid", sub: "product-matrix-sub",
    hint: "product-matrix-hint", search: "product-matrix-search",
    expand: "product-matrix-expand", collapse: "product-matrix-collapse",
    export: "product-matrix-export", panel: "product-matrix-panel",
  },
  template: () => `<section class="card drill-report product-report">
    <div class="card-head"><div><h2>Product mix by organization</h2>
      <div class="card-sub" id="product-matrix-sub"></div></div>
      <div class="card-actions">
        <span id="product-matrix-export"></span>
      </div>
    </div>
    ${renderGridToolbar({
      searchId: "product-matrix-search", hintId: "product-matrix-hint",
      panelId: "product-matrix-panel",
      expandId: "product-matrix-expand", collapseId: "product-matrix-collapse",
      autoExpandId: "product-matrix-auto-expand",
      autoExpandWrapId: "product-matrix-auto-wrap",
      placeholder: "Find a region, branch or advisor",
      ariaLabel: "Filter organization",
      extra: renderColumnButton("product-matrix"),
    })}
    ${renderCustomColumnForm("product-matrix")}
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
  ariaLabel: "Organization hierarchy with booked value by product group and subgroup.",
  ids: {
    grid: "product-nested-grid", sub: "product-nested-sub",
    hint: "product-nested-hint", search: "product-nested-search",
    expand: "product-nested-expand", collapse: "product-nested-collapse",
    export: "product-nested-export", panel: "product-nested-panel",
  },
  template: () => `<section class="card drill-report product-report product-report-nested">
    <div class="card-head"><div><h2>Booked value by group and subgroup</h2>
      <div class="card-sub" id="product-nested-sub"></div></div>
      <div class="card-actions">
        <span id="product-nested-export"></span>
      </div>
    </div>
    ${renderGridToolbar({
      searchId: "product-nested-search", hintId: "product-nested-hint",
      panelId: "product-nested-panel",
      expandId: "product-nested-expand", collapseId: "product-nested-collapse",
      autoExpandId: "product-nested-auto-expand",
      autoExpandWrapId: "product-nested-auto-wrap",
      placeholder: "Find a region, branch or advisor",
      ariaLabel: "Filter organization",
      extra: renderColumnButton("product-nested"),
    })}
    ${renderCustomColumnForm("product-nested")}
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
