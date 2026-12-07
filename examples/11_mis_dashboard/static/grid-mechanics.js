/* Shared spreadsheet mechanics for every dense/Flat grid in the dashboard.
 *
 * The hierarchy drill and the product views render different tables (the first
 * one is virtualised, the others are small), but selection and keyboard
 * behaviour must be identical. This controller owns that mechanics: rectangle
 * selection, row/column selection, copy, and Excel-style Ctrl+Arrow jumps in
 * Flat. Rendering and painting stay in the page that owns the table; the
 * adapter callbacks below are the only connection.
 */
"use strict";

/* ---------------------------------------------- shared Flat geometry */
/* One source of truth for the virtualisation contract. The stylesheet uses
 * the same 21px body row; the two sticky header rows add up to 38px. The
 * renderers still measure both after insert (see flatMeasureHeader/Row), so a
 * font or density change corrects the window instead of drifting by a pixel
 * per row.
 */
const FLAT_ROW_HEIGHT = 21;
const FLAT_HEADER_HEIGHT = 38;
const FLAT_OVERSCAN = 10;
// Row-number gutter. Keep in sync with --flat-gutter in style.css: the
// colgroup, the frozen offsets and the sticky header all start after it.
const FLAT_GUTTER = 42;

function flatMeasureHeader(thead, fallback = FLAT_HEADER_HEIGHT) {
  if (!thead) return fallback;
  const height = thead.getBoundingClientRect().height;
  return height > 0 ? Math.round(height) : fallback;
}

function flatMeasureRow(row, fallback = FLAT_ROW_HEIGHT) {
  if (!row) return fallback;
  const height = row.getBoundingClientRect().height;
  return height > 0 ? Math.round(height) : fallback;
}

// One debounce per owner. Keeps the input responsive while a 10k-row filter
// and re-render costs a frame or two per keystroke.
function flatDebounce(fn, wait = 120) {
  let timer = 0;
  const run = () => {
    timer = 0;
    fn();
  };
  const schedule = () => {
    if (timer) clearTimeout(timer);
    timer = setTimeout(run, wait);
  };
  schedule.cancel = () => {
    if (timer) clearTimeout(timer);
    timer = 0;
  };
  schedule.flush = () => {
    if (!timer) return;
    clearTimeout(timer);
    run();
  };
  return schedule;
}

/* A Flat layout is transported to the export endpoint as base64url JSON. The
 * browser and the server validate the same fields; encoding keeps the query
 * string readable and avoids a second POST just for a download.
 */
function flatEncodeLayout(layout) {
  const text = JSON.stringify(layout || {});
  const bytes = new TextEncoder().encode(text);
  let binary = "";
  bytes.forEach((byte) => { binary += String.fromCharCode(byte); });
  return btoa(binary)
    .replace(/\+/g, "-").replace(/\//g, "_").replace(/=+$/, "");
}

function flatDecodeLayout(text) {
  if (!text) return null;
  try {
    const binary = atob(String(text).replace(/-/g, "+").replace(/_/g, "/"));
    const bytes = Uint8Array.from(binary, (char) => char.charCodeAt(0));
    const payload = JSON.parse(new TextDecoder().decode(bytes));
    return payload && typeof payload === "object" && !Array.isArray(payload)
      ? payload : null;
  } catch {
    return null;
  }
}

function flatExportLayout(state) {
  if (!state || typeof state !== "object") return null;
  const order = Array.isArray(state.column_order)
    ? state.column_order.filter((key) => typeof key === "string" && key)
    : [];
  const filters = {};
  Object.keys(state.filters || {}).forEach((key) => {
    const text = String(state.filters[key] ?? "").trim();
    if (text) filters[key] = text;
  });
  const sort = state.sort && typeof state.sort.key === "string" && state.sort.key
    ? { key: state.sort.key, dir: state.sort.dir === 1 ? 1 : -1 }
    : null;
  const sorts = (Array.isArray(state.sorts) ? state.sorts
    : (sort ? [sort] : [])).slice(0, 4).map((entry) => ({
    key: String(entry.key),
    dir: entry.dir === 1 ? 1 : -1,
  }));
  const widths = {};
  Object.keys(state.column_widths || {}).forEach((key) => {
    const value = Number(state.column_widths[key]);
    if (Number.isFinite(value)) {
      widths[key] = Math.max(40, Math.min(900, Math.round(value)));
    }
  });
  const hidden = Array.isArray(state.hidden_columns)
    ? state.hidden_columns.filter((key) => typeof key === "string" && key)
    : [];
  const freezeCount = Number.isInteger(state.freeze_count)
    ? Math.max(0, Math.min(50, state.freeze_count))
    : (state.freeze_columns !== false ? 2 : 0);
  return {
    column_order: order,
    filters,
    sort: sorts[0] || null,
    sorts,
    column_widths: widths,
    hidden_columns: hidden,
    search: String(state.search || "").slice(0, 200),
    freeze_columns: state.freeze_columns !== false,
    freeze_count: freezeCount,
    panel: Boolean(state.panel),
  };
}

function flatAppendLayout(params, state, columns = null) {
  if (!params) return params;
  const layout = flatExportLayout(
    columns ? flatServerLayout(state, columns) : state);
  if (!layout) return params;
  params.set("flat", flatEncodeLayout(layout));
  if (state.search) params.set("flat_q", String(state.search).slice(0, 200));
  return params;
}

// Export links and saved-layout payloads only carry columns the server knows.
// Browser-only custom columns are dropped, together with any filter, sort or
// width that references them, so the export still validates against the report
// schema instead of returning 422 for an unknown key.
function flatServerLayout(state, columns) {
  if (!state || !Array.isArray(columns) || !columns.length) return state;
  const custom = new Set(columns.filter((column) => column.custom)
    .map((column) => String(column.key)));
  if (!custom.size) return state;
  const keep = (key) => !custom.has(String(key));
  const filters = {};
  Object.keys(state.filters || {}).forEach((key) => {
    if (keep(key)) filters[key] = state.filters[key];
  });
  const widths = {};
  Object.keys(state.column_widths || {}).forEach((key) => {
    if (keep(key)) widths[key] = state.column_widths[key];
  });
  return {
    ...state,
    column_order: (state.column_order || []).filter(keep),
    filters,
    sorts: (state.sorts || []).filter((entry) => entry && keep(entry.key)),
    sort: state.sort && keep(state.sort.key) ? state.sort : null,
    column_widths: widths,
    hidden_columns: (state.hidden_columns || []).filter(keep),
  };
}

// Sort arrow for a multi-key sort: the primary key keeps the familiar ▲/▼,
// secondary keys append their rank ("▲2") so Shift-click sorting is visible.
function flatSortArrow(sorts, key) {
  const list = Array.isArray(sorts) ? sorts : [];
  const index = list.findIndex((entry) => entry && entry.key === key);
  if (index < 0) return "";
  const arrow = list[index].dir === 1 ? " ▲" : " ▼";
  return index === 0 ? arrow : `${arrow}${index + 1}`;
}

// Stable multi-key sort shared by the hierarchy and product Flat sheets.
function flatSortRows(rows, sorts, valueOf) {
  const keys = (Array.isArray(sorts) ? sorts : [])
    .filter((entry) => entry && entry.key).slice(0, 4);
  if (!keys.length) return rows;
  const sorted = [...rows];
  for (let index = keys.length - 1; index >= 0; index -= 1) {
    const { key, dir } = keys[index];
    const direction = dir === 1 ? 1 : -1;
    sorted.sort((a, b) => {
      const left = valueOf(a, key);
      const right = valueOf(b, key);
      if (left === null || left === undefined) {
        return right === null || right === undefined ? 0 : 1;
      }
      if (right === null || right === undefined) return -1;
      if (typeof left === "number" && typeof right === "number") {
        return (left - right) * direction;
      }
      return String(left).localeCompare(String(right)) * direction;
    });
  }
  return sorted;
}

/* Frozen columns are positioned at runtime: the stylesheet cannot know the
 * width of each column, and a saved layout may freeze any prefix. Offsets
 * start after the row-number gutter and accumulate visible widths. The
 * classes only carry the sticky background/shadow contract; `left` and
 * `z-index` are inline because they depend on the current widths.
 */
function flatFreezeOffsets(columns, count, widthOf, gutter = FLAT_GUTTER) {
  const list = Array.isArray(columns) ? columns : [];
  const limit = Math.max(0, Math.min(Number(count) || 0, list.length));
  const offsets = [];
  let left = gutter;
  for (let index = 0; index < limit; index += 1) {
    offsets.push(left);
    left += Math.max(1, Number(widthOf(list[index], index)) || 0);
  }
  return offsets;
}

function flatDecorateFrozen(element, index, offsets, zIndex) {
  if (!element || index < 0 || index >= offsets.length) return false;
  element.classList.add("flat-frozen");
  if (index === offsets.length - 1) element.classList.add("flat-frozen-edge");
  element.style.left = `${Math.round(offsets[index])}px`;
  element.style.zIndex = String(zIndex);
  return true;
}

// Reading groups of four visible columns, counted from the data (not the
// gutter). The stronger rule lands after the third column, which is where the
// dense sheet has always broken the measure block from the period columns.
// Renderers mark the cell, so hiding or dragging a column moves the rule.
function flatZoneStart(columnIndex) {
  return columnIndex >= 0 && columnIndex % 4 === 2;
}

// Default width for a Flat column. One helper for the hierarchy drill and every
// product sheet: identity columns are fixed, calculated columns stay compact,
// and the nested matrix asks for a wider EUR cell so "Booked" stays readable.
function flatColumnWidth(column, options = {}) {
  if (column.key === "code") return 64;
  if (column.key === "name") return 230;
  if (column.custom) return 112;
  if (options.detail === "subgroup" && column.fmt === "eur") return 126;
  if (column.fmt === "status") return 96;
  if (column.fmt === "progress") return 88;
  if (column.fmt === "eur") return 104;
  if (column.fmt === "pct") return 96;
  return 86;
}

/* Date Filter presets, expressed as the same inclusive ISO range a user could
 * type ("2026-03-01..2026-03-31"). Local time matches the month labels.
 */
function flatIsoDate(date) {
  const pad = (value) => String(value).padStart(2, "0");
  return `${date.getFullYear()}-${pad(date.getMonth() + 1)}-${pad(date.getDate())}`;
}

function flatDatePresetRange(kind, now = new Date()) {
  const today = new Date(now.getFullYear(), now.getMonth(), now.getDate());
  if (kind === "today") {
    const value = flatIsoDate(today);
    return `${value}..${value}`;
  }
  if (kind === "this_month") {
    const first = new Date(today.getFullYear(), today.getMonth(), 1);
    const last = new Date(today.getFullYear(), today.getMonth() + 1, 0);
    return `${flatIsoDate(first)}..${flatIsoDate(last)}`;
  }
  if (kind === "this_quarter") {
    const quarter = Math.floor(today.getMonth() / 3) * 3;
    const first = new Date(today.getFullYear(), quarter, 1);
    const last = new Date(today.getFullYear(), quarter + 3, 0);
    return `${flatIsoDate(first)}..${flatIsoDate(last)}`;
  }
  if (kind === "last12") {
    const first = new Date(today.getFullYear(), today.getMonth() - 11, 1);
    return `${flatIsoDate(first)}..${flatIsoDate(today)}`;
  }
  return "";
}

// Rebuild the Export split button after a layout change so the next download
// carries the new order/filters/sort. The owner supplies the item builder.
function flatRefreshExport(host, buildItems) {
  if (!host) return;
  const rebuild = () => {
    const items = buildItems();
    if (Array.isArray(items)) renderExportControl(host, items);
  };
  host.__flatRebuild = rebuild;
  rebuild();
}

// Screen readers hear the result of a keyboard column move/filter change.
let flatAnnouncer = null;
function flatAnnounce(message) {
  if (!message) return;
  if (!flatAnnouncer) {
    flatAnnouncer = document.createElement("div");
    flatAnnouncer.className = "sr-only";
    flatAnnouncer.setAttribute("role", "status");
    flatAnnouncer.setAttribute("aria-live", "polite");
    document.body.appendChild(flatAnnouncer);
  }
  flatAnnouncer.textContent = "";
  requestAnimationFrame(() => { flatAnnouncer.textContent = message; });
}

// Human-readable description of a stored filter value, shared by the header
// tooltip and the Flat panel so a JSON value list never leaks into the UI.
function flatFilterText(raw, column = null) {
  const statusLabel = (value) => {
    const text = String(value);
    if (!column || column.fmt !== "status") return text;
    return flatStatusLabel(text);
  };
  if (typeof raw === "string" && raw.startsWith("{")) {
    try {
      const parsed = JSON.parse(raw);
      const values = (parsed.values || []).map(statusLabel);
      const blanks = Boolean(parsed.blanks);
      if (blanks && !values.length) return "(Blanks)";
      if (values.length === 1) return blanks ? `${values[0]}, (Blanks)` : values[0];
      if (values.length === 2) {
        return blanks ? `${values.join(", ")}, (Blanks)` : values.join(", ");
      }
      const count = values.length + (blanks ? 1 : 0);
      return `${count} values selected`;
    } catch { /* fall through */ }
  }
  return statusLabel(raw);
}

// The status filter can store the API key ("critical") while the grid paints
// its label ("Below plan"); every surface shows the label.
const FLAT_STATUS_LABELS = Object.freeze({
  good: "On plan", warning: "Watch", critical: "Below plan", neutral: "—",
});

function flatStatusLabel(value) {
  const text = String(value);
  return FLAT_STATUS_LABELS[text] ?? text;
}

function flatCopyText(text) {
  if (navigator.clipboard?.writeText) {
    return navigator.clipboard.writeText(text).catch(() => flatCopyLegacy(text));
  }
  return Promise.resolve(flatCopyLegacy(text));
}

function flatCopyLegacy(text) {
  const area = document.createElement("textarea");
  area.value = text;
  area.setAttribute("readonly", "");
  area.style.position = "fixed";
  area.style.opacity = "0";
  document.body.appendChild(area);
  area.select();
  try { document.execCommand("copy"); } catch { /* clipboard denied */ }
  area.remove();
}

class GridSelectionController {
  constructor(options) {
    this.state = options.state
      || { anchor: null, focus: null, dragging: false, dragged: false };
    this.options = options;
  }

  bounds() {
    const { anchor, focus } = this.state;
    if (!anchor || !focus) return null;
    return {
      r1: Math.min(anchor.row, focus.row),
      r2: Math.max(anchor.row, focus.row),
      c1: Math.min(anchor.col, focus.col),
      c2: Math.max(anchor.col, focus.col),
    };
  }

  apply() {
    this.options.apply?.();
  }

  selectCell(row, col, extend = false) {
    if (extend && this.state.anchor) {
      this.state.focus = { row, col };
    } else {
      this.state.anchor = { row, col };
      this.state.focus = { row, col };
    }
    this.apply();
  }

  clear(apply = true) {
    this.state.anchor = null;
    this.state.focus = null;
    this.state.dragging = false;
    if (apply) this.apply();
  }

  selectAll() {
    const max = this.options.max();
    if (!max.rows || !max.cols) return;
    this.state.anchor = { row: 0, col: 0 };
    this.state.focus = { row: max.rows - 1, col: max.cols - 1 };
    this.apply();
    this.options.focusTable?.();
  }

  selectRow(row, extend = false) {
    const max = this.options.max();
    if (!max.cols) return;
    const anchorRow = extend && this.state.anchor
      ? this.state.anchor.row : row;
    this.state.anchor = { row: Math.min(anchorRow, row), col: 0 };
    this.state.focus = { row: Math.max(anchorRow, row), col: max.cols - 1 };
    this.apply();
    this.options.focusTable?.();
  }

  selectColumn(col, extend = false) {
    const max = this.options.max();
    if (!max.rows) return;
    const anchorCol = extend && this.state.anchor
      ? this.state.anchor.col : col;
    this.state.anchor = { row: 0, col: Math.min(anchorCol, col) };
    this.state.focus = { row: max.rows - 1, col: Math.max(anchorCol, col) };
    this.apply();
    this.options.focusTable?.();
  }

  move(deltaRow, deltaCol, extend = false) {
    const max = this.options.max();
    if (!max.rows || !max.cols) return;
    if (!this.state.focus) {
      this.selectCell(0, 0);
      return;
    }
    const next = {
      row: Math.max(0, Math.min(max.rows - 1, this.state.focus.row + deltaRow)),
      col: Math.max(0, Math.min(max.cols - 1, this.state.focus.col + deltaCol)),
    };
    if (!extend) this.state.anchor = { ...next };
    this.state.focus = next;
    this.reveal(next.row, next.col);
    this.apply();
  }

  // Excel-style: Ctrl+Arrow jumps to the first/last logical leaf row or
  // column. Ctrl+Shift+Arrow extends the anchor to that edge. Used by Flat;
  // the grouped densities keep the ordinary one-cell move.
  jumpToEdge(deltaRow, deltaCol, extend = false) {
    const max = this.options.max();
    if (!max.rows || !max.cols) return;
    const focus = this.state.focus || { row: 0, col: 0 };
    const next = {
      row: deltaRow < 0 ? 0 : deltaRow > 0 ? max.rows - 1 : focus.row,
      col: deltaCol < 0 ? 0 : deltaCol > 0 ? max.cols - 1 : focus.col,
    };
    if (!extend) this.state.anchor = { ...next };
    this.state.focus = next;
    this.reveal(next.row, next.col);
    this.apply();
  }

  reveal(row, col) {
    this.options.ensureVisible?.(row, col);
    this.options.cellAt?.(row, col)?.scrollIntoView({
      block: "nearest", inline: "nearest",
    });
  }

  async handleKeydown(event) {
    const mod = event.ctrlKey || event.metaKey;
    const key = event.key.toLowerCase();
    if (mod && key === "c") {
      if (this.state.anchor) {
        event.preventDefault();
        await this.options.copy?.();
      }
      return true;
    }
    if (mod && key === "a") {
      event.preventDefault();
      this.selectAll();
      return true;
    }
    if (mod && key === "f") {
      event.preventDefault();
      this.options.focusSearch?.();
      return true;
    }
    if (event.key === "Escape") {
      this.clear();
      this.options.onEscape?.();
      return true;
    }
    if (["ArrowUp", "ArrowDown", "ArrowLeft", "ArrowRight"].includes(event.key)) {
      event.preventDefault();
      const delta = {
        ArrowUp: [-1, 0], ArrowDown: [1, 0],
        ArrowLeft: [0, -1], ArrowRight: [0, 1],
      }[event.key];
      if (mod && this.options.isFlat?.()) {
        this.jumpToEdge(delta[0], delta[1], event.shiftKey);
      } else {
        this.move(delta[0], delta[1], event.shiftKey);
      }
      return true;
    }
    if (event.key === "ContextMenu" || (event.shiftKey && event.key === "F10")) {
      event.preventDefault();
      const focus = this.state.focus;
      const cell = focus ? this.options.cellAt?.(focus.row, focus.col) : null;
      const rect = cell?.getBoundingClientRect()
        || this.options.tableRect?.();
      if (rect) this.options.openMenu?.(rect.left + 8, rect.bottom + 4);
      return true;
    }
    return false;
  }

  wire(host, hooks) {
    if (!host) return;
    host.addEventListener("pointerdown", (event) => {
      if (event.button !== 0 || event.target.closest("button, input, a")) return;
      const td = hooks.cellFromEvent?.(event);
      if (!td) return;
      const { row, col } = hooks.coordsFromCell(td);
      if (event.shiftKey && this.state.anchor) {
        this.state.focus = { row, col };
      } else {
        this.state.anchor = { row, col };
        this.state.focus = { row, col };
      }
      this.state.dragging = true;
      this.state.dragged = false;
      this.apply();
      this.options.focusTable?.();
      if (hooks.preventDefaultOnPointerDown) event.preventDefault();
    });
    host.addEventListener("pointermove", (event) => {
      if (!this.state.dragging) return;
      const td = hooks.cellFromEvent?.(event);
      if (!td) return;
      const { row, col } = hooks.coordsFromCell(td);
      if (this.state.focus?.row === row && this.state.focus?.col === col) return;
      this.state.focus = { row, col };
      this.state.dragged = true;
      this.apply();
    });
    host.addEventListener("contextmenu", (event) => {
      const td = hooks.cellFromEvent?.(event);
      if (hooks.onContextMenu?.(event)) {
        event.preventDefault();
        this.options.beforeMenu?.();
        this.options.openMenu?.(event.clientX, event.clientY);
        return;
      }
      if (!td) return;
      const { row, col } = hooks.coordsFromCell(td);
      const bounds = this.bounds();
      const inside = bounds && row >= bounds.r1 && row <= bounds.r2
        && col >= bounds.c1 && col <= bounds.c2;
      if (!inside) this.selectCell(row, col);
      event.preventDefault();
      this.options.onCellContext?.(row, col);
      this.options.beforeMenu?.();
      this.options.openMenu?.(event.clientX, event.clientY);
    });
    host.addEventListener("keydown", (event) => {
      void this.handleKeydown(event).then((handled) => {
        if (!handled) hooks.onUnhandledKey?.(event);
      });
    });
  }
}

/* Spreadsheet selection for ordinary report tables.
 *
 * The dense drill tables already use GridSelectionController directly. Every
 * other grid (synthetic/analytic, ledger, drill-down, league, ratings, brief)
 * is wired through this adapter so drag selection, Shift-click, arrow keys,
 * Ctrl+A/Ctrl+C, Escape and the context menu behave the same everywhere.
 */
let simpleTableMenu = null;

function ensureSimpleTableMenu() {
  if (simpleTableMenu) return simpleTableMenu;
  const menu = document.createElement("div");
  menu.id = "simple-table-menu";
  menu.className = "table-menu";
  menu.setAttribute("role", "menu");
  menu.setAttribute("aria-label", "Table actions");
  menu.hidden = true;
  menu.innerHTML = `
    <button type="button" role="menuitem" data-action="copy">Copy<span class="menu-shortcut">Ctrl+C</span></button>
    <button type="button" role="menuitem" data-action="select-all">Select all<span class="menu-shortcut">Ctrl+A</span></button>
    <div class="menu-sep" role="separator"></div>
    <button type="button" role="menuitem" data-action="clear">Clear selection<span class="menu-shortcut">Esc</span></button>`;
  document.body.appendChild(menu);
  menu.addEventListener("click", async (event) => {
    const item = event.target.closest("[data-action]");
    if (!item || item.disabled || !menu._owner) return;
    menu.hidden = true;
    if (item.dataset.action === "copy") await menu._owner.copy();
    else if (item.dataset.action === "select-all") menu._owner.controller.selectAll();
    else if (item.dataset.action === "clear") menu._owner.controller.clear();
  });
  menu.addEventListener("keydown", (event) => {
    const items = [...menu.querySelectorAll('[role="menuitem"]:not([disabled])')];
    const index = items.indexOf(document.activeElement);
    if (event.key === "ArrowDown") {
      event.preventDefault();
      items[(index + 1) % items.length]?.focus();
    } else if (event.key === "ArrowUp") {
      event.preventDefault();
      items[(index - 1 + items.length) % items.length]?.focus();
    } else if (event.key === "Escape") {
      event.preventDefault();
      menu.hidden = true;
      menu._owner?.table.focus({ preventScroll: true });
    }
  });
  simpleTableMenu = menu;
  return menu;
}

class SimpleTableSelection {
  constructor(table, options = {}) {
    this.table = table;
    this.options = options;
    this.state = { anchor: null, focus: null, dragging: false, dragged: false };
    this.controller = new GridSelectionController({
      state: this.state,
      max: () => this.max(),
      cellAt: (row, col) => this.cellAt(row, col),
      apply: () => this.apply(),
      copy: () => this.copy(),
      focusTable: () => table.focus({ preventScroll: true }),
      focusSearch: options.focusSearch,
      isFlat: () => true,
      openMenu: (x, y) => this.openMenu(x, y),
      beforeMenu: () => this.closeMenu(),
      onEscape: () => this.closeMenu(),
    });
    table.classList.add("has-cell-selection");
    table.tabIndex = 0;
    this.wire();
  }

  rows() {
    return [...this.table.tBodies[0]?.rows || []].filter(
      (row) => row.querySelector("td[data-col]"));
  }

  max() {
    const rows = this.rows();
    const cols = rows[0]?.querySelectorAll("td[data-col]").length || 0;
    return { rows: rows.length, cols };
  }

  cellAt(row, col) {
    return this.table.tBodies[0]?.querySelector(
      `tr[data-row="${row}"] td[data-col="${col}"]`) || null;
  }

  apply() {
    const bounds = this.controller.bounds();
    this.table.querySelectorAll("tbody td[data-col]").forEach((td) => {
      const row = Number(td.dataset.row);
      const col = Number(td.dataset.col);
      const selected = Boolean(bounds)
        && row >= bounds.r1 && row <= bounds.r2
        && col >= bounds.c1 && col <= bounds.c2;
      const active = Boolean(bounds && this.state.focus)
        && this.state.focus.row === row && this.state.focus.col === col;
      td.classList.toggle("is-selected", selected);
      td.classList.toggle("is-active", active);
    });
    this.table.querySelectorAll("thead th[data-col]").forEach((th) => {
      const col = Number(th.dataset.col);
      th.classList.toggle("is-selected", Boolean(bounds)
        && col >= bounds.c1 && col <= bounds.c2);
    });
  }

  matrix() {
    const bounds = this.controller.bounds();
    if (!bounds) return null;
    const columns = this.options.columns
      || [...this.table.tHead?.rows[this.table.tHead.rows.length - 1]?.cells || []]
        .map((th) => ({ label: th.textContent.trim() }));
    const clean = (value) => String(value ?? "").replace(/[\t\r\n]+/g, " ");
    const header = columns.slice(bounds.c1, bounds.c2 + 1).map((column) => ({
      value: clean(column.label), numeric: false,
    }));
    const rows = [];
    for (let row = bounds.r1; row <= bounds.r2; row += 1) {
      const tr = this.table.tBodies[0]?.querySelector(`tr[data-row="${row}"]`);
      if (!tr) continue;
      const cells = [];
      for (let col = bounds.c1; col <= bounds.c2; col += 1) {
        const td = tr.querySelector(`td[data-col="${col}"]`);
        if (!td) continue;
        cells.push({
          value: clean(td.dataset.copy ?? td.textContent),
          numeric: (td.dataset.fmt || "") !== "str" && td.textContent.trim() !== "",
        });
      }
      if (cells.length) rows.push(cells);
    }
    return rows.length ? { header, rows } : null;
  }

  async copy() {
    const selection = this.matrix();
    if (!selection) {
      showToast("Select cells first, then copy.");
      return false;
    }
    const all = [selection.header, ...selection.rows];
    const tsv = all.map((row) => row.map((cell) => cell.value).join("\t"))
      .join("\r\n");
    const cellHtml = (cell) => (cell.numeric
      ? `<td x:num="${escAttr(cell.value)}">${escAttr(cell.value)}</td>`
      : `<td>${escAttr(cell.value)}</td>`);
    const html = "<html><head><meta charset=\"utf-8\"></head><body><table>"
      + "<thead><tr>" + selection.header.map(
        (cell) => `<th>${escAttr(cell.value)}</th>`).join("") + "</tr></thead><tbody>"
      + selection.rows.map((row) => "<tr>" + row.map(cellHtml).join("") + "</tr>")
        .join("") + "</tbody></table></body></html>";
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
    showToast(copied
      ? `Copied ${selection.rows.length} × ${selection.header.length} cells with headers`
      : "Could not copy the selection.", { type: copied ? "success" : "error" });
    return copied;
  }

  openMenu(x, y) {
    const menu = ensureSimpleTableMenu();
    menu._owner = this;
    menu.querySelectorAll('[data-action="copy"], [data-action="clear"]').forEach(
      (item) => { item.disabled = !this.state.anchor; });
    menu.hidden = false;
    menu.style.left = "0px";
    menu.style.top = "0px";
    const rect = menu.getBoundingClientRect();
    menu.style.left = `${Math.max(8, Math.min(x, window.innerWidth - rect.width - 8))}px`;
    menu.style.top = `${Math.max(8, Math.min(y, window.innerHeight - rect.height - 8))}px`;
    menu.querySelector('[role="menuitem"]:not([disabled])')?.focus();
  }

  closeMenu() {
    if (simpleTableMenu) simpleTableMenu.hidden = true;
  }

  wire() {
    const table = this.table;
    table.addEventListener("click", (event) => {
      if (!this.state.dragged) return;
      this.state.dragged = false;
      event.preventDefault();
      event.stopPropagation();
    }, true);
    this.controller.wire(table, {
      cellFromEvent: (event) => event.target.closest("td[data-col]"),
      coordsFromCell: (td) => ({
        row: Number(td.dataset.row),
        col: Number(td.dataset.col),
      }),
      preventDefaultOnPointerDown: false,
      onEscape: () => this.closeMenu(),
    });
  }
}

function wireSimpleTable(table, options = {}) {
  if (!table) return null;
  const headerRows = table.tHead?.rows || [];
  const header = headerRows[headerRows.length - 1];
  [...(header?.cells || [])].forEach((th, index) => {
    if (th.dataset.col === undefined) th.dataset.col = String(index);
  });
  [...(table.tBodies[0]?.rows || [])].forEach((tr, rowIndex) => {
    const cells = [...tr.cells].filter((cell) => cell.tagName === "TD"
      && !cell.classList.contains("empty"));
    if (!cells.length) return;
    tr.dataset.row = String(rowIndex);
    cells.forEach((td, colIndex) => {
      if (td.dataset.row === undefined) td.dataset.row = String(rowIndex);
      if (td.dataset.col === undefined) td.dataset.col = String(colIndex);
      if (td.dataset.copy === undefined) td.dataset.copy = td.textContent.trim();
      if (td.dataset.fmt === undefined) td.dataset.fmt = "str";
    });
  });
  if (table._selection) return table._selection;
  table.dataset.selection = "on";
  table._selection = new SimpleTableSelection(table, options);
  return table._selection;
}

/* Flat header tools: column reorder and per-column filtering. Both the drill
 * sheet and the product sheets use this class, so the controls behave the same
 * everywhere. The owning page supplies column/filter state and a re-render
 * callback; this class only builds the small header buttons and popover.
 */
class FlatColumnTools {
  constructor(options) {
    this.options = options;
    this.popover = null;
    this.onOutside = (event) => {
      if (this.popover && !this.popover.contains(event.target)
          && !event.target.closest(".flat-col-filter")) {
        this.closePopover();
      }
    };
  }

  locked(column) {
    return Boolean(this.options.isLocked?.(column));
  }

  ordered(columns) {
    const order = this.options.getOrder?.() || [];
    const byKey = new Map(columns.map((column) => [column.key, column]));
    const result = [];
    for (const key of order) {
      const column = byKey.get(key);
      if (column) {
        result.push(column);
        byKey.delete(key);
      }
    }
    for (const column of columns) {
      if (byKey.has(column.key)) result.push(column);
    }
    // Freezing pins the first N display columns. It does not reorder them:
    // "Freeze up to this column" freezes exactly the prefix the user sees, so
    // the display order and the saved order stay identical.
    return result;
  }

  reorder(fromKey, toKey) {
    if (!fromKey || !toKey || fromKey === toKey) return;
    const columns = this.options.getColumns?.() || [];
    const keys = this.ordered(columns).map((column) => column.key);
    const lockedKeys = new Set(
      columns.filter((column) => this.locked(column))
        .map((column) => column.key));
    if (lockedKeys.has(fromKey)) return;
    const from = keys.indexOf(fromKey);
    const to = keys.indexOf(toKey);
    if (from < 0 || to < 0) return;
    const next = keys.filter((key) => key !== fromKey);
    const frozenCount = keys.filter((key) => lockedKeys.has(key)).length;
    let insertion = from < to ? to - 1 : to;
    insertion = Math.max(frozenCount, Math.min(insertion, next.length));
    next.splice(insertion, 0, fromKey);
    if (next.join("|") === keys.join("|")) return;
    this.options.setOrder?.(next);
    this.closePopover();
    this.options.onChange?.();
    this.options.reRender?.();
  }

  typeLabel(column) {
    if (["eur", "num", "int", "tys", "dec"].includes(column.fmt)) return "#";
    if (["pct", "progress"].includes(column.fmt)) return "%";
    if (column.fmt === "status") return "S";
    if (["date", "datetime"].includes(column.fmt)) return "DT";
    return "TXT";
  }

  moveBy(key, offset) {
    const columns = this.options.getColumns?.() || [];
    const keys = this.ordered(columns).map((column) => column.key);
    const lockedKeys = new Set(
      columns.filter((column) => this.locked(column))
        .map((column) => column.key));
    if (lockedKeys.has(key) || !offset) return;
    const from = keys.indexOf(key);
    if (from < 0) return;
    const frozenCount = keys.filter((item) => lockedKeys.has(item)).length;
    const to = Math.max(frozenCount,
      Math.min(keys.length - 1, from + offset));
    if (to === from) return;
    const next = keys.filter((item) => item !== key);
    next.splice(to, 0, key);
    this.options.setOrder?.(next);
    this.closePopover();
    this.options.onChange?.();
    this.options.reRender?.();
    const label = columns.find((item) => item.key === key)?.label || key;
    flatAnnounce(`${label} moved to position ${to + 1} of ${next.length}`);
  }

  // Excel-style column menu: sort A→Z / Z→A, filter, hide, freeze up to this
  // column, autofit width. Opened from the ⋮ menu or a right-click on the
  // header, so every column action lives in one place.
  openColumnMenu(anchor, column) {
    this.closePopover();
    const popover = document.createElement("div");
    popover.className = "flat-filter-pop flat-col-menu";
    popover.setAttribute("role", "menu");
    popover.setAttribute("aria-label", `Column ${column.label}`);
    const title = document.createElement("div");
    title.className = "flat-filter-title";
    title.textContent = column.label;
    popover.appendChild(title);

    const add = (label, action, options = {}) => {
      const button = document.createElement("button");
      button.type = "button";
      button.className = "flat-menu-item";
      button.setAttribute("role", "menuitem");
      button.textContent = label;
      if (options.disabled) {
        button.disabled = true;
        button.title = options.title || "";
      } else {
        button.addEventListener("click", () => {
          this.closePopover();
          action();
        });
      }
      popover.appendChild(button);
      return button;
    };
    const separator = () => {
      const rule = document.createElement("div");
      rule.className = "menu-sep";
      rule.setAttribute("role", "separator");
      popover.appendChild(rule);
    };

    add("Sort ascending", () => this.options.onSort?.(column, 1));
    add("Sort descending", () => this.options.onSort?.(column, -1));
    add("Add to current sort", () => this.options.onSort?.(column, 0));
    separator();
    add("Filter…", () => this.openValueList(anchor, column,
      this.options.getRows?.() || []));
    add("Hide column", () => this.options.onHide?.(column),
      { disabled: this.options.isHideLocked?.(column) });
    const hidden = this.options.getHidden?.() || [];
    if (hidden.length) {
      add(`Show ${hidden.length} hidden column${hidden.length === 1 ? "" : "s"}`,
        () => this.options.onShowHidden?.());
    }
    add("Freeze up to this column",
      () => this.options.onFreezeCount?.(column), {
        disabled: this.options.isFreezeLocked?.(column),
        title: this.options.freezeLockTitle?.(column) || "",
      });
    separator();
    add("Autofit width", () => this.options.onAutofit?.(column));
    add("Reset width", () => this.options.onResetWidth?.(column));

    document.body.appendChild(popover);
    const rect = anchor.getBoundingClientRect();
    const width = 210;
    popover.style.left = `${Math.min(
      Math.max(8, rect.left), Math.max(8, window.innerWidth - width - 8))}px`;
    popover.style.top = `${Math.min(
      Math.max(8, rect.bottom + 4),
      Math.max(8, window.innerHeight - popover.offsetHeight - 8))}px`;
    popover.querySelector("button:not([disabled])")?.focus();
    this.popover = popover;
    document.addEventListener("pointerdown", this.onOutside);
  }

  decorateHeader(th, column) {
    th.classList.add("flat-col-head");
    const sort = this.options.getSort?.();
    th.setAttribute("aria-sort", sort?.key === column.key
      ? (sort.dir === 1 ? "ascending" : "descending") : "none");
    const badge = document.createElement("span");
    badge.className = "flat-col-type";
    badge.textContent = this.typeLabel(column);
    badge.title = this.options.typeTitle?.(column)
      || `Column type: ${column.fmt || "str"}`;
    th.appendChild(badge);

    const frozen = this.locked(column);
    const handle = document.createElement("button");
    handle.type = "button";
    handle.className = "flat-col-drag";
    handle.draggable = !frozen;
    handle.textContent = "⋮⋮";
    handle.title = frozen
      ? `“${column.label}” is frozen at the left edge`
      : `Drag to move “${column.label}”`;
    handle.setAttribute("aria-label", frozen
      ? `${column.label} column is frozen`
      : `Reorder column ${column.label}`);
    if (frozen) {
      handle.classList.add("is-locked");
      handle.setAttribute("aria-disabled", "true");
    }
    handle.addEventListener("click", (event) => event.stopPropagation());
    handle.addEventListener("dragstart", (event) => {
      if (frozen) {
        event.preventDefault();
        return;
      }
      event.stopPropagation();
      event.dataTransfer?.setData("text/plain", String(column.key));
      event.dataTransfer?.setData("flat-column", String(column.key));
      th.classList.add("is-dragging");
    });
    handle.addEventListener("dragend", () => {
      th.classList.remove("is-dragging");
      document.querySelectorAll(".flat-col-head.is-drop-target").forEach(
        (cell) => cell.classList.remove("is-drop-target"));
    });
    // Keyboard parity for drag: focus the grip and move the column with
    // Alt+Arrow. Shift makes a five-column jump, matching the usual table
    // convention without stealing plain arrow navigation from the grid.
    handle.addEventListener("keydown", (event) => {
      if (!event.altKey) return;
      if (!["ArrowLeft", "ArrowRight", "ArrowUp", "ArrowDown"].includes(
        event.key)) return;
      if (frozen) {
        event.preventDefault();
        flatAnnounce(`${column.label} is frozen and cannot move`);
        return;
      }
      event.preventDefault();
      event.stopPropagation();
      const step = event.shiftKey ? 5 : 1;
      this.moveBy(String(column.key),
        event.key === "ArrowLeft" || event.key === "ArrowUp" ? -step : step);
    });
    th.addEventListener("dragover", (event) => {
      if (!event.dataTransfer?.types?.includes("flat-column")) return;
      event.preventDefault();
      th.classList.add("is-drop-target");
    });
    th.addEventListener("dragleave", () => th.classList.remove("is-drop-target"));
    th.addEventListener("drop", (event) => {
      event.preventDefault();
      event.stopPropagation();
      th.classList.remove("is-drop-target");
      const key = event.dataTransfer?.getData("flat-column")
        || event.dataTransfer?.getData("text/plain");
      this.reorder(key, String(column.key));
    });
    th.appendChild(handle);

    const filter = document.createElement("button");
    filter.type = "button";
    filter.className = "flat-col-filter";
    filter.setAttribute("aria-label", `Filter column ${column.label}`);
    filter.innerHTML = `<svg viewBox="0 0 16 16" aria-hidden="true"><path d="
      M2 3h12L9.4 8.1v3.8L6.6 13V8.1Z"/></svg>`;
    const filters = this.options.getFilters?.() || {};
    if (filters[column.key]) filter.classList.add("is-active");
    filter.title = filters[column.key]
      ? this.filterSummary(column, filters[column.key])
      : `Filter “${column.label}”`;
    filter.addEventListener("click", (event) => {
      event.preventDefault();
      event.stopPropagation();
      // Excel opens the value list straight from the funnel; the free-text
      // comparison box is one click away as "Custom filter…".
      this.openValueList(filter, column, this.options.getRows?.() || []);
    });
    th.appendChild(filter);

    const menu = document.createElement("button");
    menu.type = "button";
    menu.className = "flat-col-menu-btn";
    menu.draggable = false;
    menu.textContent = "⋮";
    menu.title = `Column actions for “${column.label}”`;
    menu.setAttribute("aria-label", menu.title);
    menu.setAttribute("aria-haspopup", "menu");
    menu.addEventListener("click", (event) => {
      event.preventDefault();
      event.stopPropagation();
      this.openColumnMenu(menu, column);
    });
    th.appendChild(menu);
    th.addEventListener("contextmenu", (event) => {
      if (event.target.closest(".flat-col-drag, .flat-col-filter")) return;
      event.preventDefault();
      event.stopPropagation();
      this.openColumnMenu(th, column);
    });

    const width = this.options.getWidth?.(column.key);
    if (width) th.style.width = `${width}px`;
    const grip = document.createElement("span");
    grip.className = "flat-col-resize";
    grip.title = "Drag to resize · double-click to autofit";
    grip.setAttribute("aria-hidden", "true");
    let startX = 0;
    let startWidth = 0;
    grip.addEventListener("pointerdown", (event) => {
      if (event.button !== 0) return;
      event.preventDefault();
      event.stopPropagation();
      startX = event.clientX;
      startWidth = th.getBoundingClientRect().width;
      grip.setPointerCapture(event.pointerId);
      // Live preview: stretch the <col> and header while dragging. A full
      // re-render on every pointermove would rebuild the windowed body for
      // each pixel; the owner persists the final width on pointerup.
      const preview = (width) => {
        const table = th.closest("table");
        const colgroup = table?.querySelector("colgroup");
        const headerRow = th.parentElement;
        const index = headerRow ? [...headerRow.cells].indexOf(th) : -1;
        const col = colgroup && index >= 0 ? colgroup.children[index + 1] : null;
        if (col) col.style.width = `${width}px`;
        th.style.width = `${width}px`;
        th.style.minWidth = `${width}px`;
      };
      const move = (moveEvent) => {
        const next = Math.max(40, Math.min(900,
          Math.round(startWidth + moveEvent.clientX - startX)));
        preview(next);
        this.options.onResize?.(column, next);
      };
      const up = () => {
        grip.releasePointerCapture(event.pointerId);
        grip.removeEventListener("pointermove", move);
        grip.removeEventListener("pointerup", up);
        this.options.onChange?.();
        this.options.reRender?.();
      };
      grip.addEventListener("pointermove", move);
      grip.addEventListener("pointerup", up);
      th.classList.add("is-resizing");
      const clear = () => th.classList.remove("is-resizing");
      grip.addEventListener("pointerup", clear, { once: true });
    });
    grip.addEventListener("dblclick", (event) => {
      event.preventDefault();
      event.stopPropagation();
      this.options.onAutofit?.(column);
    });
    th.appendChild(grip);
  }

  // Width used by renderers: saved per-column width, otherwise the default.
  widthFor(column, fallback) {
    const saved = this.options.getWidth?.(column.key);
    return Number.isFinite(saved) ? saved : fallback;
  }

  // Hidden columns are kept in the layout but skipped by the renderer.
  isHidden(column) {
    return Boolean(this.options.getHidden?.()?.includes(column.key));
  }

  // Multi-key sort helpers shared by the two Flat owners.
  applySort(column, direction) {
    const current = this.options.getSorts?.() || [];
    const key = String(column.key);
    const existing = current.find((entry) => entry.key === key);
    let next;
    if (direction === 0) {
      // "Add to current sort": new secondary keys start ascending, a second
      // click on an already-added key removes it.
      next = existing
        ? current.filter((entry) => entry.key !== key)
        : [...current, { key, dir: 1 }];
    } else {
      const dir = direction === 1 || direction === -1
        ? direction
        : (existing && this.options.getSort?.()?.key === key
          ? -existing.dir : -1);
      next = [{ key, dir }, ...current.filter((item) => item.key !== key)];
    }
    this.options.setSorts?.(next.slice(0, 4));
    this.options.onChange?.();
    this.options.reRender?.();
    const added = next.find((entry) => entry.key === key);
    const dirLabel = !added ? "removed from sort"
      : direction === 0 ? "added to sort"
        : added.dir === 1 ? "ascending" : "descending";
    flatAnnounce(`${column.label}: ${dirLabel}`);
  }

  // Autofit measures the rendered cells, capped to a sensible column width.
  autofit(column) {
    const header = this.options.getHeaderElement?.(column.key);
    if (!header) return;
    const table = header.closest("table");
    if (!table) return;
    const index = [...header.parentElement.cells].indexOf(header);
    const canvas = document.createElement("canvas");
    const context = canvas.getContext("2d");
    let widest = 40;
    if (context) {
      const style = getComputedStyle(header);
      context.font = `${style.fontWeight} ${style.fontSize} ${style.fontFamily}`;
      const measure = (text) => Math.ceil(
        context.measureText(String(text || "")).width) + 26;
      widest = Math.max(widest, measure(header.textContent));
      const rows = table.tBodies[0]?.rows || [];
      for (let row = 0; row < Math.min(rows.length, 200); row += 1) {
        const cell = rows[row].cells[index];
        if (!cell) continue;
        widest = Math.max(widest, measure(cell.textContent));
      }
    }
    widest = Math.max(40, Math.min(900, widest));
    this.options.onResize?.(column, widest);
    this.options.onChange?.();
    this.options.reRender?.();
    flatAnnounce(`${column.label} autofit to ${widest}px`);
  }

  filterSummary(column, raw) {
    if (typeof raw === "string" && raw.startsWith("{")) {
      return `${flatFilterText(raw, column)} — click to edit`;
    }
    return `Filtered: ${raw} — click to edit`;
  }

  closePopover() {
    if (this.popover) {
      this.popover.remove();
      this.popover = null;
      document.removeEventListener("pointerdown", this.onOutside);
    }
  }

  // Parse "Loan*", ">100", "10..20" or "=exact" back into the operator menu
  // so reopening Custom filter shows the same intent in structured fields.
  parseComparison(text, column = null) {
    const value = String(text ?? "").trim();
    if (!value) return { op: "contains", value: "", value2: "" };
    if (value.includes("..")) {
      const [low, high] = value.split("..", 2);
      return { op: "between", value: low.trim(), value2: high.trim() };
    }
    const prefixes = [
      [">=", "gte"], ["<=", "lte"], ["!=", "not"], [">", "gt"],
      ["<", "lt"], ["=", "equals"],
    ];
    for (const [prefix, op] of prefixes) {
      if (value.startsWith(prefix)) {
        return { op, value: value.slice(prefix.length).trim(), value2: "" };
      }
    }
    if (value.length > 1 && value.startsWith("*") && !value.endsWith("*")) {
      return { op: "ends", value: value.slice(1), value2: "" };
    }
    if (value.length > 1 && value.endsWith("*") && !value.startsWith("*")) {
      return { op: "begins", value: value.slice(0, -1), value2: "" };
    }
    if (column && ["date", "datetime"].includes(column.fmt)) {
      if (value.startsWith("before:")) {
        return { op: "lt", value: value.slice(7).trim(), value2: "" };
      }
      if (value.startsWith("after:")) {
        return { op: "gt", value: value.slice(6).trim(), value2: "" };
      }
    }
    return { op: "contains", value: value.replace(/^\*+|\*+$/g, ""), value2: "" };
  }

  composeComparison(op, value, value2 = "") {
    const text = String(value ?? "").trim();
    const other = String(value2 ?? "").trim();
    if (op === "between") return text && other ? `${text}..${other}` : "";
    if (!text) return "";
    if (op === "equals") return `=${text}`;
    if (op === "not") return `!=${text}`;
    if (op === "begins") return `${text}*`;
    if (op === "ends") return `*${text}`;
    if (op === "gt") return `>${text}`;
    if (op === "gte") return `>=${text}`;
    if (op === "lt") return `<${text}`;
    if (op === "lte") return `<=${text}`;
    return text;
  }

  // Structured Custom filter: an operator menu replaces remembering the
  // ">=2025-10-01" syntax. Contains stays the default, matching Excel.
  openPopover(anchor, column, preset = "") {
    this.closePopover();
    const popover = document.createElement("div");
    popover.className = "flat-filter-pop flat-filter-custom";
    popover.setAttribute("role", "dialog");
    popover.setAttribute("aria-label", `Filter ${column.label}`);
    const label = document.createElement("div");
    label.className = "flat-filter-title";
    label.textContent = `Custom filter · ${column.label}`;
    const current = this.options.getFilters?.()?.[column.key] || "";
    const initial = preset && typeof preset === "object"
      ? this.composeComparison(preset.op, preset.value, preset.value2)
      : (preset || (this.filterValues(column) ? "" : current));
    const parsed = this.parseComparison(initial, column);

    const operator = document.createElement("select");
    operator.className = "flat-filter-op";
    operator.setAttribute("aria-label", `Comparison for ${column.label}`);
    const operators = [
      ["contains", "contains"],
      ["equals", "equals"],
      ["not", "does not equal"],
      ["begins", "begins with"],
      ["ends", "ends with"],
      ["gt", "is greater than"],
      ["gte", "is greater than or equal to"],
      ["lt", "is less than"],
      ["lte", "is less than or equal to"],
      ["between", "is between"],
    ];
    operators.forEach(([value, text]) => {
      const option = document.createElement("option");
      option.value = value;
      option.textContent = text;
      operator.appendChild(option);
    });
    operator.value = parsed.op;

    const input = document.createElement("input");
    input.type = "text";
    input.value = parsed.value;
    input.placeholder = ["date", "datetime"].includes(column.fmt)
      ? "2025-10-01" : "Value";
    input.setAttribute("aria-label", `Filter value for ${column.label}`);
    const second = document.createElement("input");
    second.type = "text";
    second.value = parsed.value2;
    second.placeholder = "and";
    second.setAttribute("aria-label", `Second value for ${column.label}`);
    second.hidden = parsed.op !== "between";
    const syncOperators = () => {
      second.hidden = operator.value !== "between";
      input.placeholder = operator.value === "between"
        ? "From" : (["date", "datetime"].includes(column.fmt)
          ? "2025-10-01" : "Value");
    };
    operator.addEventListener("change", syncOperators);

    const actions = document.createElement("div");
    actions.className = "flat-filter-actions";
    const choose = document.createElement("button");
    choose.type = "button";
    choose.className = "btn small";
    choose.textContent = "Choose values…";
    choose.title = "Pick values from a checkbox list, like an Excel AutoFilter";
    const apply = document.createElement("button");
    apply.type = "button";
    apply.className = "btn small primary";
    apply.textContent = "Apply";
    const clear = document.createElement("button");
    clear.type = "button";
    clear.className = "btn small";
    clear.textContent = "Clear";
    const cancel = document.createElement("button");
    cancel.type = "button";
    cancel.className = "btn small";
    cancel.textContent = "Cancel";
    const submit = () => {
      const filters = this.options.getFilters?.() || {};
      const before = filters[column.key] || "";
      const next = { ...filters };
      const value = this.composeComparison(
        operator.value, input.value, second.value);
      if (value) next[column.key] = value;
      else delete next[column.key];
      this.options.setFilters?.(next);
      this.closePopover();
      if (before !== (next[column.key] || "")) this.options.onChange?.();
      this.options.reRender?.();
    };
    choose.addEventListener("click", () => {
      this.openValueList(anchor, column, this.options.getRows?.() || []);
    });
    apply.addEventListener("click", submit);
    [input, second].forEach((field) => field.addEventListener("keydown", (event) => {
      if (event.key === "Enter") submit();
      if (event.key === "Escape") this.closePopover();
    }));
    clear.addEventListener("click", () => {
      const filters = this.options.getFilters?.() || {};
      const hadFilter = Boolean(filters[column.key]);
      const next = { ...filters };
      delete next[column.key];
      this.options.setFilters?.(next);
      this.closePopover();
      if (hadFilter) this.options.onChange?.();
      this.options.reRender?.();
    });
    cancel.addEventListener("click", () => this.closePopover());
    actions.append(choose, apply, clear, cancel);
    popover.append(label, operator, input, second, actions);
    document.body.appendChild(popover);
    const rect = anchor.getBoundingClientRect();
    const width = 250;
    const left = Math.min(
      Math.max(8, rect.left), Math.max(8, window.innerWidth - width - 8));
    const below = rect.bottom + 4;
    popover.style.left = `${left}px`;
    popover.style.top = `${below + 150 > window.innerHeight
      ? Math.max(8, rect.top - 156) : below}px`;
    input.focus();
    input.select();
    this.popover = popover;
    document.addEventListener("pointerdown", this.onOutside);
  }

  // Set a plain-text comparison directly (date presets, filter by cell).
  applyTextFilter(column, text) {
    const filters = this.options.getFilters?.() || {};
    const before = filters[column.key] || "";
    const next = { ...filters };
    const value = String(text ?? "").trim();
    if (value) next[column.key] = value;
    else delete next[column.key];
    this.options.setFilters?.(next);
    this.closePopover();
    if (before !== (next[column.key] || "")) this.options.onChange?.();
    this.options.reRender?.();
    flatAnnounce(value
      ? `${column.label} filtered`
      : `Filter cleared for ${column.label}`);
  }

  // Right-click → "Filter by this value": keep exactly the clicked display
  // value. "Exclude" writes a not-equals comparison, or the complement of the
  // blanks when the clicked cell is empty.
  filterByCell(column, display, exclude = false) {
    const text = String(display ?? "");
    if (!exclude) {
      this.applyTextFilter(column, JSON.stringify({
        values: text.trim() ? [text] : [], blanks: !text.trim(),
      }));
      return;
    }
    if (text.trim()) {
      this.applyTextFilter(column, `!=${text}`);
      return;
    }
    const distinct = this.distinctValues(
      this.options.getRows?.() || [], column);
    this.applyTextFilter(column, JSON.stringify({
      values: distinct.values.filter((value) => value.trim()),
      blanks: false,
    }));
  }

  // Parse a filter once per column, not once per row: a 10k-row sheet with a
  // value list must not JSON.parse the same payload 10,000 times.
  prepareFilter(column, text) {
    let query = String(text ?? "").trim();
    if (!query) return null;
    // Status cells display the label but a saved layout may still store the
    // API key ("critical"), so both the list and the text box are normalised
    // to what the grid actually renders.
    if (column?.fmt === "status") {
      query = query.replace(/\b(good|warning|critical|neutral)\b/gi,
        (key) => flatStatusLabel(key));
    }
    if (query.startsWith("{")) {
      try {
        const parsed = JSON.parse(query);
        if (parsed && typeof parsed === "object" && !Array.isArray(parsed)) {
          return {
            query,
            values: new Set((parsed.values || []).map((value) => {
              const label = String(value);
              return (column?.fmt === "status"
                ? flatStatusLabel(label) : label).toLowerCase();
            })),
            blanks: Boolean(parsed.blanks),
          };
        }
      } catch { /* treat as plain text */ }
    }
    return { query, values: null, blanks: false };
  }

  // Some columns render a derived value (the Progress gauge reuses
  // `attainment`), so filters, value lists and sorting must read the same
  // source as the cell. `valueFor` lets the report supply that mapping.
  value(row, column) {
    const resolved = this.options.valueFor?.(row, column);
    if (resolved !== undefined) return resolved;
    return row.cells?.[column.key] ?? row[column.key];
  }

  matches(row, column, text) {
    return this.matchesPrepared(row, column, this.prepareFilter(column, text));
  }

  matchesPrepared(row, column, prepared) {
    if (!prepared) return true;
    const raw = this.value(row, column);
    const display = String(this.options.format?.(raw, column.fmt, column)
      ?? raw ?? "");
    const query = prepared.query;
    // A blank is an empty rendered cell. A null cell renders as an em dash and
    // is therefore a normal value in the list, exactly like the server twin.
    const blank = !display.trim();
    if (prepared.values) {
      return (prepared.blanks && blank)
        || prepared.values.has(display.toLowerCase());
    }
    // Old layouts and the simple text box may still use a newline list.
    if (query.includes("\n")) {
      const values = query.split("\n").map((value) => value.trim());
      const blanks = values.includes("(Blanks)");
      const lower = display.toLowerCase();
      return (blanks && blank)
        || values.filter((value) => value && value !== "(Blanks)")
          .some((value) => value.toLowerCase() === lower);
    }
    // Date/datetime columns understand ISO comparisons and ranges even though
    // the rendered cell is a formatted string. A bare date still falls back
    // to substring matching below.
    if (["date", "datetime"].includes(column.fmt)) {
      const dateComparison = /^(>=|<=|!=|>|<|=)\s*(\d{4}-\d{2}(?:-\d{2})?)$/
        .exec(query);
      if (dateComparison) {
        const left = this.sortKey(raw, column);
        const right = this.sortKey(dateComparison[2], column);
        if (left !== null && right !== null) {
          if (dateComparison[1] === ">") return left > right;
          if (dateComparison[1] === ">=") return left >= right;
          if (dateComparison[1] === "<") return left < right;
          if (dateComparison[1] === "<=") return left <= right;
          if (dateComparison[1] === "!=") return left !== right;
          return left === right;
        }
      }
      const range = /^(\d{4}-\d{2}(?:-\d{2})?)\.\.(\d{4}-\d{2}(?:-\d{2})?)$/
        .exec(query);
      if (range) {
        const value = this.sortKey(raw, column);
        const low = this.sortKey(range[1], column);
        const high = this.sortKey(range[2], column);
        if (value !== null && low !== null && high !== null) {
          return value >= low && value <= high;
        }
      }
    }
    // Numeric ranges ("10..20") are the Excel "Between" filter, and the single
    // comparison operators cover the rest of the Number Filters submenu.
    const numericRange = /^(-?[\d.,\s]+)\.\.(-?[\d.,\s]+)$/.exec(query);
    if (numericRange && typeof raw === "number") {
      const low = this.filterNumber(numericRange[1]);
      const high = this.filterNumber(numericRange[2]);
      if (low !== null && high !== null) {
        return raw >= Math.min(low, high) && raw <= Math.max(low, high);
      }
    }
    const comparison = /^(>=|<=|!=|>|<|=)\s*(-?[\d.,\s]+)$/.exec(query);
    if (comparison && typeof raw === "number") {
      const target = this.filterNumber(comparison[2]);
      if (target === null) return true;
      if (comparison[1] === ">") return raw > target;
      if (comparison[1] === ">=") return raw >= target;
      if (comparison[1] === "<") return raw < target;
      if (comparison[1] === "<=") return raw <= target;
      if (comparison[1] === "!=") return raw !== target;
      return raw === target;
    }
    const lower = display.toLowerCase();
    const exact = /^=(.+)$/.exec(query);
    if (exact) return lower === exact[1].trim().toLowerCase();
    const notEqual = /^!=(.+)$/.exec(query);
    if (notEqual) return lower !== notEqual[1].trim().toLowerCase();
    // Excel "Begins with" / "Ends with" are stored as "text*" and "*text".
    if (query.length > 1 && /[^*]\*$/.test(query)) {
      return lower.startsWith(query.slice(0, -1).toLowerCase());
    }
    if (query.length > 1 && /^\*[^*]/.test(query)) {
      return lower.endsWith(query.slice(1).toLowerCase());
    }
    return lower.includes(query.toLowerCase());
  }

  // Polish/English number formats: "1 234,5" and "1,234.5" both parse.
  filterNumber(text) {
    const cleaned = String(text).replace(/[\s\u00a0]/g, "").replace(/,/g, ".");
    if (!cleaned) return null;
    const value = Number(cleaned);
    return Number.isFinite(value) ? value : null;
  }

  // Normalised sortable value used by both the table sort and date filters.
  // ISO dates compare lexicographically because the format is ordered.
  sortKey(value, column) {
    if (value === null || value === undefined || value === "") return null;
    if (typeof value === "number") return value;
    if (["date", "datetime"].includes(column?.fmt)) {
      const text = String(value).trim();
      return /^\d{4}-\d{2}(?:-\d{2})?(?:[T ].*)?$/.test(text)
        ? text.slice(0, 19) : null;
    }
    return String(value).toLowerCase();
  }

  // Distinct display values for the Excel-style value list. The blank value is
  // kept as "" so the popover can offer "(Blanks)" separately.
  distinctValues(rows, column, limit = 500) {
    const values = new Map();
    const counts = new Map();
    rows.forEach((row) => {
      const raw = this.value(row, column);
      const display = String(
        this.options.format?.(raw, column.fmt, column) ?? raw ?? "");
      if (!values.has(display)) values.set(display, raw);
      counts.set(display, (counts.get(display) || 0) + 1);
    });
    const sorted = [...values.keys()].sort((a, b) => {
      const left = this.sortKey(values.get(a), column);
      const right = this.sortKey(values.get(b), column);
      if (typeof left === "number" && typeof right === "number") {
        return left - right;
      }
      if (left === null) return 1;
      if (right === null) return -1;
      return String(left).localeCompare(String(right));
    });
    return {
      values: sorted.slice(0, limit),
      counts,
      total: sorted.length,
      truncated: sorted.length > limit,
    };
  }

  filterValues(column) {
    const raw = this.options.getFilters?.()?.[column.key] || "";
    if (!raw.startsWith("{")) return null;
    try {
      const parsed = JSON.parse(raw);
      if (!parsed || typeof parsed !== "object" || Array.isArray(parsed)) {
        return null;
      }
      return {
        // Old layouts stored the status key; the list now offers the label.
        values: Array.isArray(parsed.values) ? parsed.values.map((value) => {
          const text = String(value);
          return column?.fmt === "status" ? flatStatusLabel(text) : text;
        }) : [],
        blanks: Boolean(parsed.blanks),
      };
    } catch {
      return null;
    }
  }

  setFilterValues(column, values, blanks, total = null) {
    const current = this.options.getFilters?.() || {};
    const before = current[column.key] || "";
    const next = { ...current };
    const unique = [...new Set((values || []).map(String))];
    const chosen = unique.length + (blanks ? 1 : 0);
    if (total !== null && chosen >= total) {
      // Everything ticked is the same state as no filter: keep the sheet
      // clean and do not mark the saved layout dirty for a no-op.
      delete next[column.key];
    } else {
      next[column.key] = JSON.stringify({
        values: unique, blanks: Boolean(blanks),
      });
    }
    this.options.setFilters?.(next);
    this.closePopover();
    if (before !== (next[column.key] || "")) this.options.onChange?.();
    this.options.reRender?.();
    flatAnnounce(!next[column.key]
      ? `Filter cleared for ${column.label}`
      : `${chosen} of ${total ?? "?"} values kept in ${column.label}`);
  }

  // "Clear filter" is not the same as "Apply with nothing ticked": it removes
  // the filter entirely and restores every row.
  clearFilter(column) {
    const current = this.options.getFilters?.() || {};
    const had = Boolean(current[column.key]);
    const next = { ...current };
    delete next[column.key];
    this.options.setFilters?.(next);
    this.closePopover();
    if (had) this.options.onChange?.();
    this.options.reRender?.();
    flatAnnounce(`Filter cleared for ${column.label}`);
  }

  // Excel's AutoFilter list: every distinct value, search, (Select All),
  // Clear filter, Apply and Cancel. `rows` is the unfiltered snapshot so the
  // list does not shrink to the values already selected.
  openValueList(anchor, column, rows) {
    this.closePopover();
    const popover = document.createElement("div");
    popover.className = "flat-filter-pop flat-filter-list";
    popover.setAttribute("role", "dialog");
    popover.setAttribute("aria-label", `Filter ${column.label}`);

    const label = document.createElement("div");
    label.className = "flat-filter-title";
    label.textContent = `Filter · ${column.label}`;

    const search = document.createElement("input");
    search.type = "search";
    search.className = "flat-filter-search";
    search.placeholder = "Search values…";
    search.setAttribute("aria-label", `Search values in ${column.label}`);

    const tools = document.createElement("div");
    tools.className = "flat-filter-tools";
    const selectAll = document.createElement("button");
    selectAll.type = "button";
    selectAll.className = "flat-filter-link";
    selectAll.textContent = "Select all";
    const clearSelection = document.createElement("button");
    clearSelection.type = "button";
    clearSelection.className = "flat-filter-link";
    clearSelection.textContent = "Deselect all";
    const clearFilter = document.createElement("button");
    clearFilter.type = "button";
    clearFilter.className = "flat-filter-link";
    clearFilter.textContent = "Clear filter";
    const custom = document.createElement("button");
    custom.type = "button";
    custom.className = "flat-filter-link";
    custom.textContent = "Custom filter…";
    custom.title = "Choose an operator and type a comparison";
    tools.append(selectAll, clearSelection, clearFilter, custom);
    const numeric = ["eur", "num", "int", "tys", "pct", "progress", "dec"]
      .includes(column.fmt);
    const dated = ["date", "datetime"].includes(column.fmt);
    let presets = null;
    if (numeric || dated) {
      presets = document.createElement("button");
      presets.type = "button";
      presets.className = "flat-filter-link";
      presets.textContent = dated ? "Date filters…" : "Number filters…";
      presets.title = dated
        ? "Before, after, between, today, this month, this quarter"
        : "Equals, greater than, between, top values";
      tools.appendChild(presets);
    }

    const list = document.createElement("div");
    list.className = "flat-filter-values";
    list.setAttribute("role", "group");
    list.setAttribute("aria-label", `Values in ${column.label}`);

    const footer = document.createElement("div");
    footer.className = "flat-filter-actions";
    const apply = document.createElement("button");
    apply.type = "button";
    apply.className = "btn small primary";
    apply.textContent = "Apply";
    const cancel = document.createElement("button");
    cancel.type = "button";
    cancel.className = "btn small";
    cancel.textContent = "Cancel";
    footer.append(apply, cancel);

    const note = document.createElement("div");
    note.className = "flat-filter-note";

    popover.append(label, search, tools, list, note, footer);
    document.body.appendChild(popover);

    const active = this.filterValues(column);
    const source = Array.isArray(rows) && rows.length
      ? rows : (this.options.getRows?.() || []);
    const distinct = this.distinctValues(source, column);
    // Active filter: tick exactly its values. No filter: tick everything,
    // including (Blanks) when the column has blanks. This is the Excel state.
    const selected = new Set(active ? active.values : distinct.values);
    let blanks = active ? active.blanks : distinct.values.includes("");
    if (!active) selected.delete("");

    const visible = (value, query) =>
      !query || value.toLowerCase().includes(query.toLowerCase());
    let allBox = null;
    let matching = [];
    const syncNote = () => {
      const chosen = distinct.values.filter((value) =>
        value === "" ? blanks : selected.has(value)).length;
      note.textContent = distinct.truncated
        ? `Showing first ${distinct.values.length} of ${distinct.total} values`
        : `${chosen} of ${distinct.values.length} selected`;
    };
    const syncMaster = () => {
      if (!allBox) return;
      const checked = matching.filter((value) =>
        value === "" ? blanks : selected.has(value)).length;
      allBox.checked = matching.length > 0 && checked === matching.length;
      allBox.indeterminate = checked > 0 && checked < matching.length;
    };
    // Rebuilding the whole list on every tick loses the scroll position and
    // focus on a 500-value column. Individual toggles only refresh the master
    // checkbox and the counter; a search or bulk action re-renders.
    const render = () => {
      const query = search.value.trim();
      const fragment = document.createDocumentFragment();
      // The "(Select all)" row is a tri-state master: clicking it selects all
      // values still visible under the current search, matching Excel.
      matching = distinct.values.filter((value) =>
        value === "" ? blanks || visible("(Blanks)", query)
          : visible(value, query));
      const checkedVisible = matching.filter((value) =>
        value === "" ? blanks : selected.has(value)).length;
      const all = document.createElement("label");
      all.className = "flat-filter-value is-all";
      allBox = document.createElement("input");
      allBox.type = "checkbox";
      allBox.checked = matching.length > 0
        && checkedVisible === matching.length;
      allBox.indeterminate = checkedVisible > 0
        && checkedVisible < matching.length;
      allBox.addEventListener("change", () => {
        matching.forEach((value) => {
          if (value === "") blanks = allBox.checked;
          else if (allBox.checked) selected.add(value);
          else selected.delete(value);
        });
        list.querySelectorAll(
          ".flat-filter-value:not(.is-all)").forEach((entry) => {
          const value = entry.dataset.value ?? "";
          const box = entry.querySelector("input");
          if (box) {
            box.checked = value === "(Blanks)"
              ? blanks : selected.has(value);
          }
        });
        syncMaster();
        syncNote();
      });
      all.append(allBox, document.createTextNode("(Select all)"));
      fragment.appendChild(all);

      distinct.values.filter((value) => value !== "")
        .filter((value) => visible(value, query))
        .forEach((value) => {
          const entry = document.createElement("label");
          entry.className = "flat-filter-value";
          entry.dataset.value = value;
          const box = document.createElement("input");
          box.type = "checkbox";
          box.checked = selected.has(value);
          box.addEventListener("change", () => {
            if (box.checked) selected.add(value);
            else selected.delete(value);
            syncMaster();
            syncNote();
          });
          entry.append(box, document.createTextNode(value));
          if (!distinct.truncated) {
            const count = document.createElement("span");
            count.className = "flat-filter-count";
            count.textContent = String(distinct.counts.get(value) || 0);
            entry.appendChild(count);
          }
          fragment.appendChild(entry);
        });
      if (distinct.values.includes("") && visible("(Blanks)", query)) {
        const entry = document.createElement("label");
        entry.className = "flat-filter-value";
        entry.dataset.value = "(Blanks)";
        const box = document.createElement("input");
        box.type = "checkbox";
        box.checked = blanks;
        box.addEventListener("change", () => {
          blanks = box.checked; syncMaster(); syncNote();
        });
        entry.append(box, document.createTextNode("(Blanks)"));
        fragment.appendChild(entry);
      }
      if (!matching.length) {
        const empty = document.createElement("div");
        empty.className = "flat-filter-empty";
        empty.textContent = "No values match this search.";
        fragment.appendChild(empty);
      }
      list.replaceChildren(fragment);
      list.scrollTop = 0;
      syncNote();
    };
    search.addEventListener("input", render);
    selectAll.addEventListener("click", () => {
      distinct.values.forEach((value) => {
        if (value === "") blanks = true; else selected.add(value);
      });
      render();
    });
    clearSelection.addEventListener("click", () => {
      // Excel's "Deselect all" keeps the filter dialog open and leaves every
      // box unticked; Apply then produces an intentional empty result.
      selected.clear();
      blanks = false;
      render();
    });
    clearFilter.addEventListener("click", () => {
      this.clearFilter(column);
    });
    custom.addEventListener("click", () => {
      this.closePopover();
      // Carry a single typed value into the comparison box so switching from
      // the list to Custom keeps the user's intent.
      const current = this.options.getFilters?.()?.[column.key] || "";
      this.openPopover(anchor, column,
        typeof current === "string" && !current.startsWith("{")
          ? current : "");
    });
    if (presets) {
      presets.addEventListener("click", () => {
        this.closePopover();
        this.openPresetMenu(anchor, column, distinct, dated);
      });
    }
    apply.addEventListener("click", () => {
      this.setFilterValues(
        column, [...selected], blanks, distinct.values.length);
    });
    list.addEventListener("keydown", (event) => {
      if (event.key === "Enter" && event.target.type === "checkbox") {
        event.preventDefault();
        apply.click();
      }
    });
    cancel.addEventListener("click", () => this.closePopover());
    search.addEventListener("keydown", (event) => {
      if (event.key === "Escape") this.closePopover();
    });
    render();

    const rect = anchor.getBoundingClientRect();
    const width = 260;
    const height = 340;
    const left = Math.min(
      Math.max(8, rect.left), Math.max(8, window.innerWidth - width - 8));
    const below = rect.bottom + 4;
    popover.style.left = `${left}px`;
    popover.style.top = `${below + height > window.innerHeight
      ? Math.max(8, rect.top - height) : below}px`;
    search.focus();
    this.popover = popover;
    document.addEventListener("pointerdown", this.onOutside);
  }

  // Excel's Date/Number Filters submenu. Every entry reduces to a predicate
  // the stored filter format already supports ("<2025-10-01", "10..20", …),
  // so presets need no schema change and still export identically.
  openPresetMenu(anchor, column, distinct, dated) {
    this.closePopover();
    const popover = document.createElement("div");
    popover.className = "flat-filter-pop flat-col-menu";
    popover.setAttribute("role", "menu");
    popover.setAttribute("aria-label", `${dated ? "Date" : "Number"} filters`);
    const title = document.createElement("div");
    title.className = "flat-filter-title";
    title.textContent = `${column.label} · ${dated ? "Date" : "Number"} filters`;
    popover.appendChild(title);

    const add = (label, action) => {
      const button = document.createElement("button");
      button.type = "button";
      button.className = "flat-menu-item";
      button.setAttribute("role", "menuitem");
      button.textContent = label;
      button.addEventListener("click", () => {
        this.closePopover();
        action();
      });
      popover.appendChild(button);
    };
    const custom = (op) => this.openPopover(anchor, column, { op, value: "" });
    const between = () => this.openPopover(anchor, column, {
      op: "between", value: "", value2: "",
    });

    if (dated) {
      add("Before…", () => custom("lt"));
      add("After…", () => custom("gt"));
      add("Between…", between);
      const presets = [
        ["Today", "today"], ["This month", "this_month"],
        ["This quarter", "this_quarter"], ["Last 12 months", "last12"],
      ];
      presets.forEach(([label, kind]) => add(label, () => {
        const range = flatDatePresetRange(kind);
        if (range) this.applyTextFilter(column, range);
      }));
    } else {
      add("Equals…", () => custom("equals"));
      add("Does not equal…", () => custom("not"));
      add("Greater than…", () => custom("gt"));
      add("Greater than or equal to…", () => custom("gte"));
      add("Less than…", () => custom("lt"));
      add("Less than or equal to…", () => custom("lte"));
      add("Between…", between);
      // A top-N list cannot live in a per-row filter string; "N largest" is
      // offered through the sort menu instead of silently mislabelling a sort.
      if (distinct && distinct.values.length) {
        const rule = document.createElement("div");
        rule.className = "menu-sep";
        rule.setAttribute("role", "separator");
        popover.appendChild(rule);
        add("Pick values…", () => this.openValueList(
          anchor, column, this.options.getRows?.() || []));
      }
    }

    document.body.appendChild(popover);
    const rect = anchor.getBoundingClientRect();
    const width = 220;
    popover.style.left = `${Math.min(
      Math.max(8, rect.left), Math.max(8, window.innerWidth - width - 8))}px`;
    popover.style.top = `${Math.min(
      Math.max(8, rect.bottom + 4),
      Math.max(8, window.innerHeight - popover.offsetHeight - 8))}px`;
    popover.querySelector("button")?.focus();
    this.popover = popover;
    document.addEventListener("pointerdown", this.onOutside);
  }

  filterRows(rows, filters = null, columns = null) {
    const active = Object.entries(filters || this.options.getFilters?.() || {})
      .filter(([, value]) => value);
    if (!active.length) return rows;
    const byKey = new Map(
      (columns || this.options.getColumns?.() || [])
        .map((column) => [column.key, column]));
    // Parse each active filter once; the old loop re-parsed the same JSON for
    // every row (10k JSON.parse calls for a single value list).
    const prepared = [];
    for (const [key, text] of active) {
      const column = byKey.get(key);
      if (!column) continue;
      prepared.push({ column, filter: this.prepareFilter(column, text) });
    }
    if (!prepared.length) return rows;
    // The owner sorts first and filters second, so a value-list filter keeps
    // the current sort order without a second 10k-row sort here.
    return rows.filter((row) => prepared.every(
      ({ column, filter }) => this.matchesPrepared(row, column, filter)));
  }
}

/* Active Flat filters as removable chips above the sheet.
 *
 * Excel keeps the filter state visible in the column header only; on a dense
 * 20-column sheet that is easy to lose. The bar repeats every active filter
 * (including the search box), offers one-click removal and a single Clear all.
 * Hidden columns are shown too, so a column cannot disappear without a way to
 * bring it back.
 */
/* Shared toolbar contract. The drill and every product report render the same
 * strip: search, hint, spacer, + Column, saved-layout picker, density switch,
 * Panel and Expand/Collapse. Owners pass the ids their handlers already use;
 * order, labels and roles live here so the two pages cannot drift apart.
 */
function renderDensitySwitch() {
  return `<div class="density-switch" role="group" aria-label="Row density"
      title="Table row density">
      <button class="density-option" type="button" data-density="compact"
        aria-pressed="true" title="Compact rows">Compact</button>
      <button class="density-option" type="button" data-density="comfortable"
        aria-pressed="false" title="Slightly looser rows">Comfortable</button>
      <button class="density-option" type="button" data-density="soft"
        aria-pressed="false"
        title="Airy rows, softer rules and no vertical grid lines">Soft</button>
      <button class="density-option" type="button" data-density="flat"
        aria-pressed="false"
        title="Excel-style sheet with row numbers, column letters and virtualised leaf rows">Flat</button>
    </div>`;
}

function renderGridToolbar(config = {}) {
  const {
    searchId, hintId, panelId, expandId, collapseId,
    placeholder = "Find a row", ariaLabel = "Filter the table",
    autoExpandId = null, autoExpandWrapId = null, extra = "",
  } = config;
  const auto = autoExpandId
    ? `<label class="drill-auto" id="${autoExpandWrapId || `${autoExpandId}-wrap`}"
        hidden
        title="Expand your region when this report opens; remembered in this browser">
        <input id="${autoExpandId}" type="checkbox" data-role="auto-expand">
        Auto-expand
      </label>`
    : "";
  return `<div class="drill-toolbar">
      <input id="${searchId}" class="drill-search" type="search"
        placeholder="${placeholder}" aria-label="${ariaLabel}">
      <span class="drill-hint" id="${hintId}"></span>
      ${auto}
      <span class="drill-toolbar-spacer"></span>
      ${extra}
      ${renderDensitySwitch()}
      <button class="btn small flat-panel-toggle" id="${panelId}" type="button"
        data-role="panel" aria-pressed="false" hidden>Panel</button>
      <button class="btn small" id="${expandId}" type="button"
        data-role="expand">Expand all</button>
      <button class="btn small" id="${collapseId}" type="button"
        data-role="collapse">Collapse all</button>
    </div>`;
}

// Repaint the toolbar for one density. Flat removes the group-row controls,
// reveals Panel and hides Auto-expand; Compact/Comfortable do the inverse.
// Returns the normalised density so owners can react without re-deriving it.
function syncGridToolbar(toolbar, state = {}) {
  if (!toolbar) return null;
  const density = ["comfortable", "soft", "flat"].includes(state.density)
    ? state.density : "compact";
  const flat = density === "flat";
  toolbar.querySelectorAll(".density-option").forEach((button) => {
    const active = button.dataset.density === density;
    button.classList.toggle("is-active", active);
    button.setAttribute("aria-pressed", String(active));
  });
  const expand = toolbar.querySelector('[data-role="expand"]');
  if (expand) {
    expand.hidden = flat;
    expand.disabled = Boolean(state.expanding);
    expand.textContent = state.expanding ? "Expanding…" : "Expand all";
    expand.title = "";
  }
  const collapse = toolbar.querySelector('[data-role="collapse"]');
  if (collapse) {
    collapse.hidden = flat;
    collapse.disabled = false;
    collapse.title = "";
  }
  const panel = toolbar.querySelector('[data-role="panel"]');
  if (panel) {
    const open = Boolean(state.panel);
    panel.hidden = !flat;
    panel.textContent = open ? "Table" : "Panel";
    panel.setAttribute("aria-pressed", String(open));
    panel.title = open
      ? "Show the Excel-style table again"
      : "Browse the filtered rows one at a time in a panel";
  }
  const auto = toolbar.querySelector('[data-role="auto-expand"]');
  if (auto) {
    const wrap = auto.closest(".drill-auto");
    if (wrap) wrap.hidden = flat || !state.autoExpand;
  }
  // The softer surface is a card-level skin: rounded frame, roomier toolbar,
  // zebra body. Toggle it here so every owner gets it from one place.
  const card = toolbar.closest(".drill-report");
  if (card) card.classList.toggle("is-soft", density === "soft");
  return { density, flat };
}

function renderFlatFilterBar(card, config = {}) {
  if (!card) return;
  const allColumns = config.allColumns || config.columns || [];
  const byKey = new Map(allColumns.map((column) => [column.key, column]));
  const chips = [];
  Object.entries(config.filters || {}).forEach(([key, text]) => {
    if (!text) return;
    const column = byKey.get(key);
    chips.push({
      type: "filter", key,
      label: column?.label || key,
      text: flatFilterText(text, column),
    });
  });
  if (config.search) {
    chips.push({ type: "search", text: config.search });
  }
  (config.hidden || []).forEach((entry) => {
    const key = typeof entry === "string" ? entry : entry.key;
    const label = typeof entry === "string"
      ? (byKey.get(key)?.label || key) : entry.label;
    chips.push({ type: "hidden", key, label });
  });
  let bar = card.querySelector(".flat-filter-bar");
  if (!chips.length) {
    bar?.remove();
    return;
  }
  if (!bar) {
    bar = document.createElement("div");
    bar.className = "flat-filter-bar";
    bar.setAttribute("role", "group");
    bar.setAttribute("aria-label", "Active Flat filters");
    card.querySelector(".dgrid-wrap")?.before(bar);
  }
  const fragment = document.createDocumentFragment();
  chips.forEach((chip) => {
    const item = document.createElement("span");
    item.className = `flat-chip is-${chip.type}`;
    const label = document.createElement("span");
    label.className = "flat-chip-label";
    label.textContent = chip.type === "search" ? "Search"
      : chip.type === "hidden" ? "Hidden" : chip.label;
    const value = document.createElement("span");
    value.className = "flat-chip-value";
    value.textContent = chip.type === "hidden" ? chip.label : chip.text;
    value.title = chip.type === "hidden"
      ? `Show “${chip.label}” again` : String(chip.text);
    const remove = document.createElement("button");
    remove.type = "button";
    remove.className = "flat-chip-remove";
    remove.textContent = "×";
    remove.title = chip.type === "hidden"
      ? `Show ${chip.label}` : `Remove filter ${chip.label}`;
    remove.setAttribute("aria-label", remove.title);
    remove.addEventListener("click", (event) => {
      event.preventDefault();
      if (chip.type === "filter") config.onClearFilter?.(chip.key);
      else if (chip.type === "search") config.onClearSearch?.();
      else config.onUnhide?.(chip.key);
    });
    item.append(label, value, remove);
    fragment.appendChild(item);
  });
  const clear = document.createElement("button");
  clear.type = "button";
  clear.className = "flat-chip-clear";
  clear.textContent = "Clear all";
  clear.title = "Remove every Flat filter and restore hidden columns";
  clear.addEventListener("click", (event) => {
    event.preventDefault();
    config.onClearAll?.();
  });
  fragment.appendChild(clear);
  bar.replaceChildren(fragment);
}

/* Export control shared by every table.
 *
 * The visible label is always just "Export" with a download icon. When a
 * report offers more than one format, the button splits: the primary segment
 * downloads the first option and the caret opens a menu with the rest. This
 * replaces the row of differently coloured format buttons that used to differ
 * from page to page.
 */
const EXPORT_ICON = `<svg viewBox="0 0 16 16" aria-hidden="true">`
  + `<path d="M8 2v7m0 0 2.6-2.6M8 9 5.4 6.4M3 10.5v2A1.5 1.5 0 0 0 4.5 14h7a1.5 1.5 0 0 0 1.5-1.5v-2" `
  + `fill="none" stroke="currentColor" stroke-width="1.6" stroke-linecap="round" stroke-linejoin="round"/></svg>`;

function renderExportControl(host, options, config = {}) {
  if (!host) return null;
  const items = (options || []).filter(
    (item) => item && (item.href || typeof item.onClick === "function"));
  host.replaceChildren();
  if (!items.length) return null;
  const small = config.small !== false;
  const root = document.createElement("div");
  root.className = "export-control" + (items.length === 1 ? " is-single" : "");
  const primary = items[0];

  const makeFace = (tag, item, label = "Export") => {
    const el = document.createElement(tag);
    el.className = `btn${small ? " small" : ""} primary export-main`;
    if (tag === "a") {
      el.href = item.href;
      if (item.download) el.download = item.download;
    } else {
      el.type = "button";
      el.addEventListener("click", (event) => {
        event.preventDefault();
        item.onClick();
      });
    }
    el.title = item.title || `Export ${item.label}`;
    el.setAttribute("aria-label", el.title);
    el.innerHTML = `${EXPORT_ICON}<span>${label}</span>`;
    return el;
  };

  const main = makeFace(primary.href ? "a" : "button", primary);
  root.appendChild(main);
  if (items.length === 1) {
    host.appendChild(root);
    return root;
  }

  const toggle = document.createElement("button");
  toggle.type = "button";
  toggle.className = `btn${small ? " small" : ""} primary export-toggle`;
  toggle.title = "More export options";
  toggle.setAttribute("aria-label", "More export options");
  toggle.setAttribute("aria-haspopup", "menu");
  toggle.setAttribute("aria-expanded", "false");
  toggle.innerHTML = `<svg viewBox="0 0 10 6" aria-hidden="true">`
    + `<path d="m1 1 4 4 4-4" fill="none" stroke="currentColor" `
    + `stroke-width="1.5" stroke-linecap="round" stroke-linejoin="round"/></svg>`;
  root.appendChild(toggle);

  const menu = document.createElement("div");
  menu.className = "export-menu";
  menu.setAttribute("role", "menu");
  menu.hidden = true;
  items.forEach((item) => {
    const entry = document.createElement(item.href ? "a" : "button");
    entry.className = "export-item";
    entry.setAttribute("role", "menuitem");
    if (item.href) {
      entry.href = item.href;
      if (item.download) entry.download = item.download;
    } else {
      entry.type = "button";
      entry.addEventListener("click", () => {
        close();
        item.onClick();
      });
    }
    const label = document.createElement("span");
    label.className = "export-item-label";
    label.textContent = item.label;
    const note = document.createElement("span");
    note.className = "export-item-note";
    note.textContent = item.description || "";
    entry.append(label, note);
    entry.addEventListener("click", () => close());
    menu.appendChild(entry);
  });
  root.appendChild(menu);

  const close = () => {
    if (menu.hidden) return;
    menu.hidden = true;
    toggle.setAttribute("aria-expanded", "false");
    document.removeEventListener("pointerdown", outside, true);
    document.removeEventListener("keydown", escape, true);
  };
  const open = () => {
    document.querySelectorAll(".export-menu").forEach((other) => {
      if (other !== menu) other.hidden = true;
    });
    menu.hidden = false;
    toggle.setAttribute("aria-expanded", "true");
    document.addEventListener("pointerdown", outside, true);
    document.addEventListener("keydown", escape, true);
    menu.querySelector(".export-item")?.focus();
  };
  const outside = (event) => {
    if (!root.contains(event.target)) close();
  };
  const escape = (event) => {
    if (event.key === "Escape") {
      close();
      toggle.focus();
    }
  };
  toggle.addEventListener("click", (event) => {
    event.preventDefault();
    event.stopPropagation();
    if (menu.hidden) open();
    else close();
  });
  toggle.addEventListener("keydown", (event) => {
    if (event.key === "ArrowDown") {
      event.preventDefault();
      open();
    }
  });
  menu.addEventListener("keydown", (event) => {
    const entries = [...menu.querySelectorAll(".export-item")];
    const index = entries.indexOf(document.activeElement);
    if (event.key === "ArrowDown") {
      event.preventDefault();
      entries[(index + 1) % entries.length]?.focus();
    } else if (event.key === "ArrowUp") {
      event.preventDefault();
      entries[(index - 1 + entries.length) % entries.length]?.focus();
    }
  });
  host.appendChild(root);
  return root;
}

/* Flat panel: one record at a time, fields in newspaper columns.
 *
 * The panel is a presentation of the same Flat snapshot (same order, filters
 * and sort), not a second data source. It is useful when a row has more
 * columns than fit on screen or when the user wants to read a record like a
 * form. The owner supplies the row/field renderers; this helper owns the
 * newspaper layout, the position counter and the Prev/Next/First/Last keys.
 */
const FLAT_PANEL_KEY = "mis.flatPanel.v1";

// Panel mode is a per-report choice: reading the hierarchy in Panel should not
// force the product matrix into Panel too. The old key is migrated to the first
// report that asks for it, then removed.
function flatPanelKey(report) {
  return report ? `${FLAT_PANEL_KEY}:${report}` : FLAT_PANEL_KEY;
}

function readFlatPanelPreference(report = null) {
  try {
    const key = flatPanelKey(report);
    const stored = localStorage.getItem(key);
    if (stored !== null) return stored === "on";
    const legacy = localStorage.getItem(FLAT_PANEL_KEY);
    if (legacy !== null && report) {
      localStorage.setItem(key, legacy);
      localStorage.removeItem(FLAT_PANEL_KEY);
    }
    return legacy === "on";
  } catch {
    return false;
  }
}

function setFlatPanelPreference(value, report = null) {
  try {
    localStorage.setItem(flatPanelKey(report), value ? "on" : "off");
  } catch { /* private mode */ }
}

function renderFlatPanel(host, config = {}) {
  if (!host) return 0;
  const rows = Array.isArray(config.rows) ? config.rows : [];
  const columns = Array.isArray(config.columns) ? config.columns : [];
  let index = Number.isFinite(config.index) ? Math.trunc(config.index) : 0;
  index = rows.length ? Math.max(0, Math.min(rows.length - 1, index)) : 0;

  const root = document.createElement("div");
  root.className = "flat-panel";
  root.tabIndex = 0;
  root.setAttribute("role", "region");
  root.setAttribute("aria-label", config.label || "Flat record panel");
  root.setAttribute("aria-keyshortcuts", "ArrowLeft ArrowRight Home End");
  root.innerHTML = `
    <div class="flat-panel-head">
      <div class="flat-panel-ident">
        <div class="flat-panel-kicker"></div>
        <h3 class="flat-panel-title"></h3>
        <div class="flat-panel-sub"></div>
      </div>
      <div class="flat-panel-nav" role="group" aria-label="Record navigation">
        <button type="button" class="btn small" data-nav="first"
          title="First record (Home)">« First</button>
        <button type="button" class="btn small" data-nav="prev"
          title="Previous record (←)">‹ Prev</button>
        <span class="flat-panel-pos" aria-live="polite"></span>
        <label class="flat-panel-goto">
          <span class="sr-only">Go to record</span>
          <input type="number" min="1" inputmode="numeric"
            aria-label="Go to record number" title="Go to record (Enter)">
        </label>
        <button type="button" class="btn small" data-nav="next"
          title="Next record (→)">Next ›</button>
        <button type="button" class="btn small" data-nav="last"
          title="Last record (End)">Last »</button>
        <button type="button" class="btn small" data-nav="copy"
          title="Copy this record as text">Copy</button>
      </div>
    </div>
    <div class="flat-panel-fields" role="list"></div>
    <div class="flat-panel-empty" hidden></div>`;

  const kicker = root.querySelector(".flat-panel-kicker");
  const title = root.querySelector(".flat-panel-title");
  const subtitle = root.querySelector(".flat-panel-sub");
  const fields = root.querySelector(".flat-panel-fields");
  const empty = root.querySelector(".flat-panel-empty");
  const position = root.querySelector(".flat-panel-pos");
  const buttons = {
    first: root.querySelector('[data-nav="first"]'),
    prev: root.querySelector('[data-nav="prev"]'),
    next: root.querySelector('[data-nav="next"]'),
    last: root.querySelector('[data-nav="last"]'),
    copy: root.querySelector('[data-nav="copy"]'),
  };
  const goto = root.querySelector(".flat-panel-goto input");

  const columnLabel = (column) =>
    config.columnLabel?.(column) || column.label || column.key || "";
  const columnType = (column) =>
    config.columnType?.(column) || String(column.fmt || "str").toUpperCase();

  const buildField = (column) => {
    const row = rows[index];
    const filterActive = config.filters?.[column.key];
    const field = document.createElement("div");
    field.className = "flat-panel-field";
    field.setAttribute("role", "listitem");
    const head = document.createElement("div");
    head.className = "flat-panel-label";

    const sort = document.createElement("button");
    sort.type = "button";
    sort.className = "flat-panel-sort";
    sort.textContent = columnLabel(column);
    if (config.sort && config.sort.key === column.key) {
      const arrow = document.createElement("span");
      arrow.className = "flat-panel-arrow";
      arrow.textContent = config.sort.dir === 1 ? " ▲" : " ▼";
      sort.appendChild(arrow);
    }
    sort.title = `Sort by ${columnLabel(column)}`;
    sort.setAttribute("aria-label", sort.title);
    sort.addEventListener("click", (event) => {
      event.preventDefault();
      config.onSort?.(column);
    });
    head.appendChild(sort);

    const badge = document.createElement("span");
    badge.className = "flat-col-type";
    badge.textContent = columnType(column);
    head.appendChild(badge);

    const filter = document.createElement("button");
    filter.type = "button";
    filter.className = "flat-col-filter flat-panel-filter";
    filter.innerHTML = `<svg viewBox="0 0 16 16" aria-hidden="true"><path d="
      M2 3h12L9.4 8.1v3.8L6.6 13V8.1Z"/></svg>`;
    const active = filterActive;
    if (active) filter.classList.add("is-active");
    filter.title = active
      ? `${flatFilterText(active, column)} — click to edit`
      : `Filter ${columnLabel(column)}`;
    filter.setAttribute("aria-label", filter.title);
    filter.addEventListener("click", (event) => {
      event.preventDefault();
      event.stopPropagation();
      config.onFilter?.(filter, column);
    });
    head.appendChild(filter);
    field.appendChild(head);

    const value = document.createElement("div");
    value.className = "flat-panel-value";
    const rendered = config.renderValue?.(column, row, index);
    if (rendered instanceof Node) value.appendChild(rendered);
    else value.textContent = String(rendered ?? "");
    field.appendChild(value);
    return field;
  };

  const refresh = () => {
    const row = rows[index];
    const total = rows.length;
    position.textContent = total ? `${index + 1} / ${total}` : "0 / 0";
    buttons.first.disabled = !total || index === 0;
    buttons.prev.disabled = !total || index === 0;
    buttons.next.disabled = !total || index >= total - 1;
    buttons.last.disabled = !total || index >= total - 1;
    buttons.copy.disabled = !total;
    goto.max = String(Math.max(1, total));
    goto.value = total ? String(index + 1) : "";
    kicker.textContent = total
      ? (config.kicker?.(row, index, total) || "FLAT RECORD")
      : "FLAT RECORD";
    if (!total) {
      title.textContent = config.emptyTitle || "No records";
      subtitle.textContent = config.emptyMessage || "No rows to show.";
      const hasFilters = Object.keys(config.filters || {}).length > 0;
      // Keep the field labels/funnels available when a filter produced an
      // empty result, so the user can edit or clear it without leaving Panel.
      if (columns.length && hasFilters) {
        fields.hidden = false;
        empty.hidden = true;
        const fragment = document.createDocumentFragment();
        columns.forEach((column) => fragment.appendChild(buildField(column)));
        fields.replaceChildren(fragment);
      } else {
        fields.hidden = true;
        empty.hidden = false;
        empty.textContent = config.emptyMessage || "No rows to show.";
      }
      return;
    }
    const fallbackName = row?.cells?.name ?? row?.name ?? `Record ${index + 1}`;
    title.textContent = config.title?.(row, index, total) || fallbackName;
    subtitle.textContent = config.subtitle?.(row, index, total) || "";
    fields.hidden = false;
    empty.hidden = true;
    const fragment = document.createDocumentFragment();
    columns.forEach((column) => fragment.appendChild(buildField(column)));
    fields.replaceChildren(fragment);
  };

  const go = (next) => {
    if (!rows.length) return;
    index = Math.max(0, Math.min(rows.length - 1, next));
    config.onIndex?.(index);
    refresh();
  };

  buttons.first.addEventListener("click", () => go(0));
  buttons.prev.addEventListener("click", () => go(index - 1));
  buttons.next.addEventListener("click", () => go(index + 1));
  buttons.last.addEventListener("click", () => go(rows.length - 1));
  buttons.copy.addEventListener("click", () => {
    const row = rows[index];
    if (!row) return;
    const text = columns.map((column) => {
      const label = columnLabel(column);
      const rendered = config.renderValue?.(column, row, index);
      const value = rendered instanceof Node
        ? (rendered.textContent || "").trim()
        : String(rendered ?? "");
      return `${label}\t${value}`;
    }).join("\n");
    void flatCopyText(`${config.title?.(row, index, rows.length) || ""
      }\n${text}`.trim());
    flatAnnounce("Record copied to the clipboard");
  });
  goto.addEventListener("change", () => {
    const target = Number(goto.value);
    if (!Number.isFinite(target)) {
      refresh();
      return;
    }
    go(Math.round(target) - 1);
    root.focus({ preventScroll: true });
  });
  goto.addEventListener("keydown", (event) => {
    if (event.key === "Enter") {
      event.preventDefault();
      goto.dispatchEvent(new Event("change"));
    }
  });
  root.addEventListener("keydown", (event) => {
    if (event.target.closest("input, select, textarea")) return;
    if (event.ctrlKey || event.altKey || event.metaKey) return;
    if (event.key === "ArrowLeft" || event.key === "PageUp") {
      event.preventDefault();
      event.stopPropagation();
      go(index - 1);
    } else if (event.key === "ArrowRight" || event.key === "PageDown") {
      event.preventDefault();
      event.stopPropagation();
      go(index + 1);
    } else if (event.key === "Home") {
      event.preventDefault();
      event.stopPropagation();
      go(0);
    } else if (event.key === "End") {
      event.preventDefault();
      event.stopPropagation();
      go(rows.length - 1);
    }
  });

  refresh();
  host.replaceChildren(root);
  return index;
}

/* Durable Flat layouts (one report, one signed-in user).
 *
 * A layout is the column order, the per-column filters and the sort currently
 * shown by a Flat sheet. The implicit Default layout is always available and
 * is applied entirely in the browser, so the reset action still works when the
 * preference endpoint is unavailable. Named layouts are stored server-side by
 * `FlatPreferenceService`, keyed by the authenticated user code and report id.
 *
 * The owning page supplies `getState` and `applyState`; this class owns the
 * compact toolbar control, the dirty marker and the network calls.
 */
const FLAT_DEFAULT_LAYOUT = "Default";

/* A shared link carries the whole Flat layout in `flat` (base64url) plus the
 * report id in `flat_page`. The snapshot is read once at startup: page routing
 * rewrites the query string, so later reads would lose the link.
 */
const FLAT_LINK_PARAM = (() => {
  try {
    const params = new URLSearchParams(window.location.search);
    const density = params.get("density");
    return {
      report: params.get("flat_page") || "",
      layout: flatDecodeLayout(params.get("flat")),
      density: ["compact", "comfortable", "soft", "flat"].includes(density)
        ? density : null,
    };
  } catch {
    return { report: "", layout: null, density: null };
  }
})();

async function flatLayoutsRequest(path, method = "GET", body = undefined) {
  const response = await fetch(path, {
    method,
    credentials: "same-origin",
    headers: body === undefined ? {} : { "Content-Type": "application/json" },
    body: body === undefined ? undefined : JSON.stringify(body),
  });
  let payload = null;
  try {
    payload = await response.json();
  } catch {
    payload = null;
  }
  if (!response.ok) {
    const detail = payload && payload.detail;
    let message = `HTTP ${response.status}`;
    if (typeof detail === "string") {
      message = detail;
    } else if (Array.isArray(detail) && detail.length) {
      message = detail.map((item) => item.msg || String(item)).join("; ");
    }
    throw new Error(message);
  }
  return payload;
}

class FlatPreferences {
  constructor(options = {}) {
    this.options = options;
    this.report = String(options.report || "");
    this.configs = [];
    this.active = FLAT_DEFAULT_LAYOUT;
    this.defaultName = null;
    this.defaultLayout = this.defaultPayload();
    this.dirty = false;
    this.busy = false;
    this.applying = false;
    this.visible = false;
    this.error = "";
    this.loadToken = 0;
    this.root = null;
    this.els = null;
    // The toolbar toggle is coarse (on/off) but must not flatten a custom
    // prefix: remember the last non-zero count so re-checking restores it.
    this.lastFreezeCount = 0;
    this.baseline = this.serialise();
    this.shared = FLAT_LINK_PARAM.report === this.report
      ? FLAT_LINK_PARAM.layout : null;
  }

  defaultPayload() {
    return {
      report: this.report,
      name: FLAT_DEFAULT_LAYOUT,
      column_order: [],
      filters: {},
      sort: null,
      sorts: [],
      column_widths: {},
      hidden_columns: [],
      search: "",
      freeze_columns: true,
      freeze_count: 2,
      panel: false,
      updated_at: null,
      builtin: true,
    };
  }

  state() {
    const raw = this.options.getState?.() || {};
    const order = Array.isArray(raw.column_order)
      ? raw.column_order.filter((key) => typeof key === "string" && key)
      : [];
    const filters = raw.filters && typeof raw.filters === "object"
      && !Array.isArray(raw.filters) ? raw.filters : {};
    const sort = raw.sort && typeof raw.sort.key === "string" && raw.sort.key
      ? { key: raw.sort.key, dir: raw.sort.dir === 1 ? 1 : -1 }
      : null;
    const sorts = Array.isArray(raw.sorts)
      ? raw.sorts.filter((entry) => entry && typeof entry.key === "string"
        && entry.key).slice(0, 4)
        .map((entry) => ({ key: entry.key, dir: entry.dir === 1 ? 1 : -1 }))
      : (sort ? [sort] : []);
    const widths = {};
    Object.keys(raw.column_widths || {}).forEach((key) => {
      const value = Number(raw.column_widths[key]);
      if (Number.isFinite(value)) {
        widths[key] = Math.max(40, Math.min(900, Math.round(value)));
      }
    });
    const hidden = Array.isArray(raw.hidden_columns)
      ? raw.hidden_columns.filter((key) => typeof key === "string" && key)
      : [];
    const freeze = typeof raw.freeze_columns === "boolean"
      ? raw.freeze_columns : true;
    const freezeCount = Number.isInteger(raw.freeze_count)
      ? Math.max(0, Math.min(50, raw.freeze_count))
      : (freeze ? 2 : 0);
    return {
      column_order: order,
      filters,
      sort: sorts[0] || null,
      sorts,
      column_widths: widths,
      hidden_columns: hidden,
      search: String(raw.search || "").slice(0, 200),
      freeze_columns: freeze,
      freeze_count: freezeCount,
      panel: Boolean(raw.panel),
    };
  }

  serialise(value = this.state()) {
    const filters = {};
    Object.keys(value.filters).sort().forEach((key) => {
      const text = String(value.filters[key] ?? "").trim();
      if (text) filters[key] = text;
    });
    const sorts = (value.sorts || (value.sort ? [value.sort] : []))
      .map((entry) => ({
        key: String(entry.key), dir: entry.dir === 1 ? 1 : -1,
      }));
    const widths = {};
    Object.keys(value.column_widths || {}).sort().forEach((key) => {
      widths[key] = Number(value.column_widths[key]);
    });
    return JSON.stringify({
      column_order: value.column_order.map(String),
      filters,
      sort: sorts[0] || null,
      sorts,
      column_widths: widths,
      hidden_columns: [...(value.hidden_columns || [])].sort(),
      search: String(value.search || ""),
      freeze_columns: value.freeze_columns !== false,
      freeze_count: Number.isInteger(value.freeze_count)
        ? value.freeze_count : (value.freeze_columns !== false ? 2 : 0),
      panel: Boolean(value.panel),
    });
  }

  setVisible(visible) {
    this.visible = Boolean(visible);
    if (this.root) this.root.hidden = !this.visible;
  }

  // Absolute URL that reopens this report with the current Flat state. The
  // layout travels as base64url `flat`, the report as `flat_page`, so the link
  // survives routing and needs no server-side saved layout.
  shareUrl() {
    if (!this.report) return "";
    const params = new URLSearchParams();
    params.set("page", this.report);
    if (typeof state === "object" && state) {
      if (state.from) params.set("from", state.from);
      if (state.to) params.set("to", state.to);
      if (state.asOf) params.set("as_of", state.asOf);
      if (state.attribution) params.set("attribution", state.attribution);
    }
    params.set("flat_page", this.report);
    params.set("flat", flatEncodeLayout(flatExportLayout(
      flatServerLayout(this.state(), this.options.getColumns?.() || []))));
    params.set("density", "flat");
    return `${window.location.origin}${window.location.pathname}?${params}`;
  }

  markDirty() {
    if (this.applying) return;
    const dirty = this.serialise() !== this.baseline;
    if (dirty === this.dirty) return;
    this.dirty = dirty;
    this.render();
  }

  mount(container) {
    if (!container) return;
    if (!this.root) this.build();
    if (this.root.parentElement !== container) {
      const density = container.querySelector?.(".density-switch");
      container.insertBefore(this.root, density || null);
    }
    this.setVisible(this.visible);
    this.render();
  }

  build() {
    const root = document.createElement("div");
    root.className = "flat-prefs";
    root.hidden = true;
    root.setAttribute("role", "group");
    root.setAttribute("aria-label", "Saved Flat layouts");

    const caption = document.createElement("span");
    caption.className = "flat-prefs-caption";
    caption.textContent = "Layout";

    const select = document.createElement("select");
    select.className = "flat-prefs-select";
    select.setAttribute("aria-label", "Active Flat layout");
    select.title = "Saved Flat layouts for this report";
    select.addEventListener("change", () => {
      const requested = select.value;
      if (requested !== this.active) void this.activate(requested);
    });

    const freezeLabel = document.createElement("label");
    freezeLabel.className = "flat-prefs-freeze";
    freezeLabel.title = "Keep the leading columns at the left edge while scrolling";
    const freeze = document.createElement("input");
    freeze.type = "checkbox";
    freeze.addEventListener("change", () => {
      if (this.applying || this.busy) return;
      // One source of truth is the count. This toggle releases the prefix and
      // remembers it, so checking again restores the exact saved count instead
      // of silently snapping back to the default two columns.
      if (freeze.checked) {
        this.options.setFreeze?.(this.lastFreezeCount || 2, true);
      } else {
        const count = this.state().freeze_count;
        if (count > 0) this.lastFreezeCount = count;
        this.options.setFreeze?.(0, false);
      }
      this.options.reRender?.();
      this.markDirty();
    });
    const freezeText = document.createElement("span");
    freezeText.textContent = "Freeze";
    freezeLabel.append(freeze, freezeText);

    const status = document.createElement("span");
    status.className = "flat-prefs-status";
    status.setAttribute("aria-live", "polite");

    const makeDefault = document.createElement("button");
    makeDefault.type = "button";
    makeDefault.className = "btn small";
    makeDefault.addEventListener("click", () => void this.toggleDefault());

    // Link / JSON / Import are occasional actions: one compact "Share" menu
    // keeps the dense toolbar from overflowing to a second line.
    const share = document.createElement("button");
    share.type = "button";
    share.className = "btn small flat-prefs-share";
    share.textContent = "Share ▾";
    share.setAttribute("aria-haspopup", "menu");
    share.setAttribute("aria-expanded", "false");
    share.title = "Copy a link to this view, or exchange the layout as JSON";
    const shareMenu = document.createElement("div");
    shareMenu.className = "flat-prefs-menu";
    shareMenu.setAttribute("role", "menu");
    shareMenu.setAttribute("aria-label", "Share layout");
    shareMenu.hidden = true;
    const shareItem = (label, hint, action) => {
      const button = document.createElement("button");
      button.type = "button";
      button.className = "flat-menu-item";
      button.setAttribute("role", "menuitem");
      button.textContent = label;
      button.title = hint;
      button.addEventListener("click", () => {
        this.closeShareMenu();
        action();
      });
      shareMenu.appendChild(button);
      return button;
    };
    shareItem("Copy link to this view",
      "Opens this exact layout, filters and sort for a signed-in colleague",
      () => {
        const url = this.shareUrl();
        if (!url) return;
        void flatCopyText(url).then(() => {
          this.error = "";
          flatAnnounce("Flat view link copied to the clipboard");
          if (typeof showToast === "function") {
            showToast("Link to this Flat view copied.", { type: "success" });
          }
        });
      });
    shareItem("Download layout as JSON",
      "A small file you can send or commit", () => this.exportJson());
    const file = document.createElement("input");
    file.type = "file";
    file.accept = "application/json,.json";
    file.hidden = true;
    file.addEventListener("change", () => {
      const picked = file.files && file.files[0];
      file.value = "";
      if (!picked) return;
      void picked.text().then((text) => this.importJson(text));
    });
    shareItem("Import layout from JSON…",
      "Load a layout another user exported; it stays unsaved until Save as…",
      () => file.click());
    share.addEventListener("click", (event) => {
      event.preventDefault();
      event.stopPropagation();
      this.toggleShareMenu();
    });
    shareMenu.addEventListener("keydown", (event) => {
      if (event.key === "Escape") {
        event.preventDefault();
        this.closeShareMenu();
        share.focus();
      }
    });

    const update = document.createElement("button");
    update.type = "button";
    update.className = "btn small";
    update.textContent = "Update";
    update.title = "Overwrite the active saved layout";
    update.addEventListener("click", () => void this.update());

    const save = document.createElement("button");
    save.type = "button";
    save.className = "btn small";
    save.textContent = "Save as…";
    save.title = "Save the current order, filters and sort as a named layout";
    save.addEventListener("click", () => this.openForm());

    const remove = document.createElement("button");
    remove.type = "button";
    remove.className = "btn small";
    remove.textContent = "Delete";
    remove.title = "Delete the active saved layout";
    remove.addEventListener("click", () => void this.remove());

    const reset = document.createElement("button");
    reset.type = "button";
    reset.className = "btn small";
    reset.textContent = "Clean";
    reset.title = "Built-in layout: clear filters, restore the original "
      + "column order, sort and frozen columns";
    reset.addEventListener("click", () => void this.reset());

    const form = document.createElement("form");
    form.className = "flat-prefs-form";
    form.hidden = true;
    const name = document.createElement("input");
    name.className = "flat-prefs-name";
    name.maxLength = 60;
    name.autocomplete = "off";
    name.placeholder = "Layout name";
    name.setAttribute("aria-label", "New layout name");
    name.addEventListener("keydown", (event) => {
      if (event.key === "Escape") {
        event.preventDefault();
        this.closeForm();
      }
    });
    const confirm = document.createElement("button");
    confirm.type = "submit";
    confirm.className = "btn small primary";
    confirm.textContent = "Save";
    const cancel = document.createElement("button");
    cancel.type = "button";
    cancel.className = "btn small";
    cancel.textContent = "Cancel";
    cancel.addEventListener("click", () => this.closeForm());
    form.addEventListener("submit", (event) => {
      event.preventDefault();
      void this.saveAs(name.value);
    });
    form.append(name, confirm, cancel);

    const error = document.createElement("span");
    error.className = "flat-prefs-error";
    error.setAttribute("role", "alert");
    error.hidden = true;

    root.append(
      caption, select, freezeLabel, status, makeDefault,
      update, save, remove, reset, share, shareMenu, file, form, error);
    this.root = root;
    this.els = {
      select, freeze, status, makeDefault, update, save, remove, reset, share,
      shareMenu, file, form, name, error,
    };
  }

  toggleShareMenu() {
    const menu = this.els?.shareMenu;
    const button = this.els?.share;
    if (!menu || !button) return;
    const open = menu.hidden;
    menu.hidden = !open;
    button.setAttribute("aria-expanded", String(open));
    button.classList.toggle("is-open", open);
    if (open) {
      menu.style.left = "0px";
      const rect = button.getBoundingClientRect();
      menu.style.left = `${Math.max(8, Math.min(
        rect.left, window.innerWidth - menu.offsetWidth - 8))}px`;
      menu.style.top = `${Math.min(
        rect.bottom + 3, window.innerHeight - menu.offsetHeight - 8)}px`;
      menu.querySelector("button")?.focus();
      // A document listener closes the menu on the next outside click, the
      // same contract as the column menu and the value list.
      this.shareOutside = (event) => {
        if (menu.contains(event.target) || button.contains(event.target)) return;
        this.closeShareMenu();
      };
      document.addEventListener("pointerdown", this.shareOutside);
    }
  }

  closeShareMenu() {
    const menu = this.els?.shareMenu;
    if (!menu) return;
    menu.hidden = true;
    this.els?.share?.setAttribute("aria-expanded", "false");
    this.els?.share?.classList.remove("is-open");
    if (this.shareOutside) {
      document.removeEventListener("pointerdown", this.shareOutside);
      this.shareOutside = null;
    }
  }

  render() {
    if (!this.root) return;
    const {
      select, freeze, status, makeDefault, update, save, remove, reset, error,
    } = this.els;
    select.replaceChildren();
    const fallback = document.createElement("option");
    fallback.value = FLAT_DEFAULT_LAYOUT;
    fallback.textContent = `${FLAT_DEFAULT_LAYOUT} (built in)`;
    select.appendChild(fallback);
    this.configs.forEach((config) => {
      const option = document.createElement("option");
      option.value = config.name;
      option.textContent = config.name === this.defaultName
        ? `${config.name} ★` : config.name;
      select.appendChild(option);
    });
    if (select.value !== this.active) {
      select.value = this.configs.some((config) => config.name === this.active)
        || this.active === FLAT_DEFAULT_LAYOUT
        ? this.active : FLAT_DEFAULT_LAYOUT;
    }
    select.disabled = this.busy;
    const freezeCount = this.state().freeze_count;
    freeze.checked = freezeCount > 0;
    if (freezeCount > 0) this.lastFreezeCount = freezeCount;
    freeze.disabled = this.busy;
    save.disabled = this.busy;
    update.disabled = this.busy;
    remove.disabled = this.busy;
    reset.disabled = this.busy;
    makeDefault.disabled = this.busy;
    if (this.els?.share) this.els.share.disabled = this.busy;
    if (this.els?.shareMenu && !this.els.shareMenu.hidden) {
      // The menu floats; keep it anchored when the toolbar re-renders.
      const rect = this.els.share.getBoundingClientRect();
      this.els.shareMenu.style.top = `${Math.min(
        rect.bottom + 3,
        window.innerHeight - this.els.shareMenu.offsetHeight - 8)}px`;
    }
    const named = this.active !== FLAT_DEFAULT_LAYOUT;
    const isDefault = named && this.active === this.defaultName;
    const clearing = isDefault
      || (this.active === FLAT_DEFAULT_LAYOUT && Boolean(this.defaultName));
    makeDefault.hidden = !(named || this.defaultName) || this.dirty;
    makeDefault.textContent = clearing
      ? (this.active === FLAT_DEFAULT_LAYOUT ? "Clear default" : "Default ★")
      : "Set default";
    makeDefault.title = clearing
      ? "Clear the report default; the last used layout will open instead"
      : "Open this saved layout automatically when the report starts";
    status.textContent = this.busy ? "working…"
      : this.dirty ? "unsaved"
        : isDefault ? "default"
          : this.active === FLAT_DEFAULT_LAYOUT ? "" : "saved";
    status.classList.toggle("is-dirty", this.dirty && !this.busy);
    update.hidden = !(named && this.dirty);
    remove.hidden = !named;
    reset.hidden = !named && !this.dirty;
    error.textContent = this.error;
    error.hidden = !this.error;
  }

  applyServerPayload(payload) {
    const configs = payload && Array.isArray(payload.configs)
      ? payload.configs.filter(
        (config) => config && typeof config.name === "string")
      : [];
    this.configs = configs;
    this.defaultLayout = payload && payload.default
      && typeof payload.default === "object"
      ? payload.default : this.defaultPayload();
    const active = payload && typeof payload.active === "string"
      ? payload.active : FLAT_DEFAULT_LAYOUT;
    this.active = active === FLAT_DEFAULT_LAYOUT
      || configs.some((config) => config.name === active)
      ? active : FLAT_DEFAULT_LAYOUT;
    const defaultName = payload && typeof payload.default_name === "string"
      ? payload.default_name : null;
    this.defaultName = defaultName
      && configs.some((config) => config.name === defaultName)
      ? defaultName : null;
  }

  layoutFor(name) {
    if (name === FLAT_DEFAULT_LAYOUT) {
      return {
        column_order: [], filters: {}, sort: null, sorts: [],
        column_widths: {}, hidden_columns: [], search: "",
        freeze_columns: true, freeze_count: 2, panel: false,
      };
    }
    return this.configs.find((config) => config.name === name) || {
      column_order: [], filters: {}, sort: null, sorts: [],
      column_widths: {}, hidden_columns: [], search: "",
      freeze_columns: true, freeze_count: 2, panel: false,
    };
  }

  applyLayout(layout) {
    const order = Array.isArray(layout && layout.column_order)
      ? layout.column_order.filter((key) => typeof key === "string" && key)
      : [];
    const filters = layout && layout.filters
      && typeof layout.filters === "object" && !Array.isArray(layout.filters)
      ? { ...layout.filters } : {};
    Object.keys(filters).forEach((key) => {
      filters[key] = String(filters[key] ?? "");
    });
    const sort = layout && layout.sort && typeof layout.sort.key === "string"
      && layout.sort.key
      ? { key: layout.sort.key, dir: layout.sort.dir === 1 ? 1 : -1 }
      : null;
    const sorts = Array.isArray(layout && layout.sorts)
      ? layout.sorts.filter((entry) => entry && typeof entry.key === "string"
        && entry.key).slice(0, 4)
        .map((entry) => ({ key: entry.key, dir: entry.dir === 1 ? 1 : -1 }))
      : (sort ? [sort] : []);
    const widths = {};
    Object.keys((layout && layout.column_widths) || {}).forEach((key) => {
      const value = Number(layout.column_widths[key]);
      if (Number.isFinite(value)) {
        widths[key] = Math.max(40, Math.min(900, Math.round(value)));
      }
    });
    const hidden = Array.isArray(layout && layout.hidden_columns)
      ? layout.hidden_columns.filter((key) => typeof key === "string" && key)
      : [];
    const freeze = !layout || typeof layout.freeze_columns !== "boolean"
      ? true : layout.freeze_columns;
    const freezeCount = layout && Number.isInteger(layout.freeze_count)
      ? Math.max(0, Math.min(50, layout.freeze_count))
      : (freeze ? 2 : 0);
    this.applying = true;
    try {
      this.options.applyState?.({
        column_order: order, filters, sort, sorts,
        column_widths: widths, hidden_columns: hidden,
        freeze_columns: freeze, freeze_count: freezeCount,
        panel: Boolean(layout && layout.panel),
        // Default must not overwrite the per-report Table/Panel preference;
        // only a saved or shared layout decides Table vs Panel explicitly.
        panelExplicit: layout?.panelExplicit === true
          || this.active !== FLAT_DEFAULT_LAYOUT
          || Boolean(this.shared) || Boolean(layout && layout.panel),
      });
      if (layout && typeof layout.search === "string") {
        this.options.applySearch?.(layout.search);
      }
    } finally {
      this.applying = false;
    }
    this.baseline = this.serialise();
    this.dirty = false;
    this.render();
  }

  async load() {
    if (!this.report) return;
    const token = ++this.loadToken;
    this.busy = true;
    this.error = "";
    this.render();
    try {
      const payload = await flatLayoutsRequest(
        `/api/preferences/flat?report=${encodeURIComponent(this.report)}`);
      if (token !== this.loadToken) return;
      this.applyServerPayload(payload);
      if (this.shared) {
        // A shared link opens exactly the sender's view; it is not saved as
        // anyone's layout and the picker falls back to the built-in Default.
        this.active = FLAT_DEFAULT_LAYOUT;
        this.applyLayout(this.shared);
        this.shared = null;
        this.dirty = true;
      } else {
        const initial = this.defaultName || this.active;
        this.active = initial;
        this.applyLayout(this.layoutFor(initial));
      }
    } catch (err) {
      if (token !== this.loadToken) return;
      this.error = `Layouts unavailable: ${err.message}`;
      this.active = FLAT_DEFAULT_LAYOUT;
      this.defaultName = null;
      this.configs = [];
      this.applyLayout(this.defaultLayout);
    } finally {
      if (token === this.loadToken) {
        this.busy = false;
        this.render();
      }
    }
  }

  async activate(name) {
    if (this.busy) return;
    const target = name === FLAT_DEFAULT_LAYOUT
      || this.configs.some((config) => config.name === name)
      ? name : FLAT_DEFAULT_LAYOUT;
    if (target === this.active && !this.dirty) {
      this.render();
      return;
    }
    if (this.dirty && target !== this.active && !this.confirmDiscard()) {
      this.render();
      return;
    }
    this.busy = true;
    this.error = "";
    this.render();
    try {
      const payload = await flatLayoutsRequest(
        "/api/preferences/flat/activate", "POST",
        { report: this.report, name: target });
      this.applyServerPayload(payload);
      this.applyLayout(this.layoutFor(target));
    } catch (err) {
      if (target === FLAT_DEFAULT_LAYOUT) {
        this.active = FLAT_DEFAULT_LAYOUT;
        this.applyLayout(this.defaultLayout);
        this.error = `Default applied without saving: ${err.message}`;
      } else {
        this.error = err.message;
      }
    } finally {
      this.busy = false;
      this.render();
    }
  }

  async saveAs(name) {
    const clean = String(name || "").trim();
    if (!clean) {
      this.error = "Layout name is required";
      this.render();
      this.els?.name.focus();
      return;
    }
    if (this.busy) return;
    this.busy = true;
    this.error = "";
    this.render();
    try {
      const payload = await flatLayoutsRequest(
        "/api/preferences/flat", "PUT", {
          report: this.report,
          name: clean,
          ...this.state(),
        });
      this.applyServerPayload(payload);
      this.active = clean;
      this.baseline = this.serialise();
      this.dirty = false;
      this.closeForm();
    } catch (err) {
      this.error = err.message;
    } finally {
      this.busy = false;
      this.render();
    }
  }

  async update() {
    if (this.active === FLAT_DEFAULT_LAYOUT) {
      this.openForm();
      return;
    }
    await this.saveAs(this.active);
  }

  async toggleDefault() {
    if (this.busy || this.dirty) return;
    if (this.active === FLAT_DEFAULT_LAYOUT && !this.defaultName) return;
    const name = this.active;
    const clearing = this.defaultName === name
      || (name === FLAT_DEFAULT_LAYOUT && Boolean(this.defaultName));
    this.busy = true;
    this.error = "";
    this.render();
    try {
      const payload = clearing
        ? await flatLayoutsRequest(
          `/api/preferences/flat/default?report=${encodeURIComponent(this.report)}`,
          "DELETE")
        : await flatLayoutsRequest(
          "/api/preferences/flat/default", "POST",
          { report: this.report, name });
      this.applyServerPayload(payload);
      this.active = name;
    } catch (err) {
      this.error = err.message;
    } finally {
      this.busy = false;
      this.render();
    }
  }

  async remove() {
    if (this.active === FLAT_DEFAULT_LAYOUT || this.busy) return;
    if (typeof window.confirm === "function"
        && !window.confirm(`Delete the saved layout “${this.active}”?`)) {
      return;
    }
    this.busy = true;
    this.error = "";
    this.render();
    try {
      const payload = await flatLayoutsRequest(
        "/api/preferences/flat"
        + `?report=${encodeURIComponent(this.report)}`
        + `&name=${encodeURIComponent(this.active)}`, "DELETE");
      this.applyServerPayload(payload);
      this.applyLayout(this.layoutFor(this.active));
    } catch (err) {
      this.error = err.message;
    } finally {
      this.busy = false;
      this.render();
    }
  }

  async reset() {
    if (this.busy) return;
    this.busy = true;
    this.error = "";
    this.active = FLAT_DEFAULT_LAYOUT;
    this.applyLayout(this.defaultLayout);
    this.render();
    try {
      const payload = await flatLayoutsRequest(
        `/api/preferences/flat/reset?report=${encodeURIComponent(this.report)}`,
        "POST");
      this.applyServerPayload(payload);
      this.applyLayout(this.defaultLayout);
    } catch (err) {
      this.error = `Default applied without saving: ${err.message}`;
    } finally {
      this.busy = false;
      this.render();
    }
  }

  openForm() {
    if (!this.els) return;
    this.error = "";
    this.els.form.hidden = false;
    this.els.name.value = "";
    this.els.name.placeholder = this.active === FLAT_DEFAULT_LAYOUT
      ? "Layout name" : `Copy of ${this.active}`;
    this.els.error.hidden = true;
    this.els.name.focus();
    this.render();
  }

  closeForm() {
    if (!this.els) return;
    this.els.form.hidden = true;
    this.els.name.value = "";
    this.error = "";
    this.render();
  }

  confirmDiscard() {
    if (!this.dirty) return true;
    return typeof window.confirm === "function"
      ? window.confirm("Discard unsaved layout changes?") : true;
  }

  // A layout file is deliberately tiny and human-readable: the same state the
  // server stores, without the report/user/updated_at metadata.
  exportJson() {
    const payload = {
      kind: "mis.flat.layout",
      version: 1,
      report: this.report,
      name: this.active,
      ...flatExportLayout(this.state()),
    };
    const blob = new Blob([JSON.stringify(payload, null, 2)],
      { type: "application/json" });
    const link = document.createElement("a");
    link.href = URL.createObjectURL(blob);
    link.download = `flat-${this.report}-${this.active || "view"}.json`
      .replace(/[^\w.-]+/g, "-");
    document.body.appendChild(link);
    link.click();
    link.remove();
    setTimeout(() => URL.revokeObjectURL(link.href), 1000);
    flatAnnounce("Layout downloaded as JSON");
  }

  async importJson(text) {
    let payload = null;
    try {
      payload = JSON.parse(String(text || ""));
    } catch {
      this.error = "That file is not valid JSON";
      this.render();
      return;
    }
    if (!payload || typeof payload !== "object" || Array.isArray(payload)) {
      this.error = "That file does not contain a Flat layout";
      this.render();
      return;
    }
    if (payload.report && payload.report !== this.report) {
      this.error = `That layout belongs to ${payload.report}`;
      this.render();
      return;
    }
    this.error = "";
    // Imported layouts are shown as an unsaved copy; the user decides whether
    // to save, rename or keep it as a one-off view.
    this.active = FLAT_DEFAULT_LAYOUT;
    this.applyLayout({
      ...this.defaultPayload(),
      ...flatExportLayout(payload),
      panelExplicit: true,
      panel: Boolean(payload.panel),
    });
    this.dirty = true;
    this.render();
    flatAnnounce("Layout imported");
    if (typeof showToast === "function") {
      showToast("Layout imported. Use Save as… to keep it.", { type: "success" });
    }
  }
}

/* One binder for both Flat owners. The drill state and every product view
 * expose the same layout fields (flatColumnOrder, flatColumnFilters, flatSorts,
 * flatColumnWidths, flatHiddenColumns, flatFreezeColumns, flatFreezeCount,
 * flatPanel, query, sort); only the column source, header lookup and fallback
 * sort differ, and those are the hooks. Keeping the option objects here means
 * a fix to reorder, filters, freeze or saved layouts lands in both sheets.
 */
function bindFlatState(state, hooks = {}) {
  let prefs = null;
  const markDirty = () => prefs?.markDirty();
  const render = () => hooks.render?.();
  const defaultSort = () => ({ key: hooks.defaultSort || "amount", dir: -1 });

  const tools = new FlatColumnTools({
    getColumns: () => hooks.getColumns?.() || [],
    getOrder: () => state.flatColumnOrder,
    setOrder: (order) => { state.flatColumnOrder = order; },
    getFilters: () => state.flatColumnFilters,
    setFilters: (filters) => { state.flatColumnFilters = filters; },
    getSort: () => state.sort,
    getSorts: () => state.flatSorts || [state.sort],
    setSorts: (sorts) => {
      state.flatSorts = sorts;
      state.sort = sorts[0] || defaultSort();
    },
    getHidden: () => state.flatHiddenColumns,
    getWidth: (key) => state.flatColumnWidths[key],
    onResize: (column, width) => {
      state.flatColumnWidths[column.key] = width;
    },
    onAutofit: (column) => tools.autofit(column),
    onResetWidth: (column) => {
      delete state.flatColumnWidths[column.key];
      markDirty();
      render();
    },
    onHide: (column) => {
      state.flatHiddenColumns = [...state.flatHiddenColumns, column.key];
      markDirty();
      render();
    },
    onShowHidden: () => {
      state.flatHiddenColumns = [];
      markDirty();
      render();
    },
    onSort: (column, dir) => tools.applySort(column, dir),
    onFreezeCount: (column) => {
      const keys = displayKeys();
      state.flatFreezeCount = Math.max(0, keys.indexOf(column.key) + 1);
      state.flatFreezeColumns = state.flatFreezeCount > 0;
      markDirty();
      render();
    },
    // Freezing pins the first N visible columns; the grip and the menu both
    // consult this prefix, and neither reorders to free a column.
    isLocked: (column) => displayKeys()
      .slice(0, state.flatFreezeCount || 0)
      .includes(String(column.key)),
    isFreezeLocked: () => false,
    isHideLocked: (column) => {
      const columns = displayColumns();
      return columns.length <= 1 && columns[0]?.key === column.key;
    },
    getHeaderElement: (key) => hooks.headerElement?.(key),
    // The value list reads the unfiltered leaf snapshot, not the rows left by
    // the previous filter, so a deselected value can always be restored.
    getRows: () => hooks.sourceRows?.() || [],
    valueFor: hooks.valueFor,
    format: (value, fmt, column) => hooks.format?.(value, fmt, column),
    onChange: () => {
      markDirty();
      hooks.export?.();
    },
    reRender: render,
  });

  function displayColumns() {
    const columns = hooks.getColumns?.() || [];
    const hidden = new Set(state.flatHiddenColumns || []);
    return tools.ordered(columns).filter((column) => !hidden.has(column.key));
  }

  function displayKeys() {
    return displayColumns().map((column) => column.key);
  }

  prefs = new FlatPreferences({
    report: hooks.report || state.id,
    getColumns: () => hooks.getColumns?.() || [],
    // Saved layouts and share links only serialize columns the server knows;
    // browser-only custom columns must not leak into the layout payload.
    getState: () => flatServerLayout({
      column_order: state.flatColumnOrder,
      filters: state.flatColumnFilters,
      sort: state.sort,
      sorts: state.flatSorts,
      column_widths: state.flatColumnWidths,
      hidden_columns: state.flatHiddenColumns,
      search: state.query,
      freeze_columns: state.flatFreezeColumns,
      freeze_count: state.flatFreezeCount,
      panel: state.flatPanel,
    }, hooks.getColumns?.() || []),
    // `freeze_columns` is the pre-count layout flag; only the count is writable
    // now, and it drives the legacy flag so old links keep opening.
    setFreeze: (count, legacy) => {
      state.flatFreezeCount = Math.max(0, Number(count) || 0);
      state.flatFreezeColumns = legacy !== false && state.flatFreezeCount > 0;
    },
    applyState: (layout) => {
      state.flatColumnOrder = [...layout.column_order];
      state.flatColumnFilters = { ...layout.filters };
      state.flatColumnWidths = { ...(layout.column_widths || {}) };
      state.flatHiddenColumns = [...(layout.hidden_columns || [])];
      state.flatFreezeColumns = layout.freeze_columns !== false;
      state.flatFreezeCount = Number.isInteger(layout.freeze_count)
        ? layout.freeze_count : (layout.freeze_columns !== false ? 2 : 0);
      state.flatSorts = layout.sorts?.length
        ? layout.sorts.map((entry) => ({ ...entry }))
        : (layout.sort ? [{ ...layout.sort }] : []);
      state.sort = state.flatSorts[0] || defaultSort();
      if (layout.panelExplicit && typeof layout.panel === "boolean") {
        state.flatPanel = layout.panel;
        setFlatPanelPreference(layout.panel, hooks.report || state.id);
      }
      (hooks.onLayoutApplied || render)();
    },
    // Search is part of a saved layout: applying it repaints the input without
    // re-triggering the debounced query.
    applySearch: (text) => {
      state.query = String(text || "");
      hooks.setSearchInput?.(state.query);
      (hooks.onSearchApplied || hooks.onLayoutApplied || render)();
    },
    reRender: render,
  });

  return { tools, prefs, displayColumns, displayKeys };
}

/* ------------------------------ custom (browser-only) columns ------------ */

// A custom column is a formula evaluated against the numeric cells already on
// the page. These columns never reach the API (the Flat layout payload and the
// export links intentionally omit them), so adding or removing one is instant
// and cannot invalidate a server aggregation. Clipboard copy includes them.
const FLAT_CUSTOM_LIMIT = 8;
const FLAT_CUSTOM_FORMATS = new Set(["num", "pct", "eur", "int", "tys"]);
const customFormulaCache = new Map();
const customDecimalFormatters = new Map();

function customColumnId() {
  return `custom_${Date.now().toString(36)}_${Math.random().toString(36).slice(2, 6)}`;
}

function tokenizeCustomFormula(source) {
  const text = String(source ?? "")
    .replace(/[×✕]/g, "*")
    .replace(/[÷]/g, "/")
    .replace(/[−–—]/g, "-");
  const tokens = [];
  let index = 0;
  while (index < text.length) {
    const char = text[index];
    if (/\s/.test(char)) { index += 1; continue; }
    if (/[0-9.]/.test(char)) {
      const match = /^(?:\d+(?:\.\d*)?|\.\d+)/.exec(text.slice(index));
      if (!match) {
        throw new Error(`Unexpected number near “${text.slice(index, index + 8)}”.`);
      }
      tokens.push({ type: "number", value: Number(match[0]) });
      index += match[0].length;
      continue;
    }
    if (char === "[") {
      const end = text.indexOf("]", index + 1);
      if (end === -1) throw new Error("Close the column name with ].");
      const name = text.slice(index + 1, end).trim();
      if (!name) throw new Error("A column reference cannot be empty.");
      tokens.push({ type: "ref", value: name });
      index = end + 1;
      continue;
    }
    if (/[A-Za-z_]/.test(char)) {
      const match = /^[A-Za-z_][A-Za-z0-9_]*/.exec(text.slice(index));
      tokens.push({ type: "ref", value: match[0] });
      index += match[0].length;
      continue;
    }
    if ("+-*/()".includes(char)) {
      tokens.push({ type: char });
      index += 1;
      continue;
    }
    throw new Error(`Unexpected character “${char}”. Use numbers, column names, `
      + "+, −, ×, ÷ and ( ).");
  }
  return tokens;
}

function evaluateCustomNode(node, resolve) {
  if (node.type === "number") return node.value;
  if (node.type === "ref") {
    const value = resolve(node.value);
    return typeof value === "number" && Number.isFinite(value) ? value : null;
  }
  if (node.type === "unary") {
    const value = evaluateCustomNode(node.value, resolve);
    return value === null ? null : (node.op === "-" ? -value : value);
  }
  const left = evaluateCustomNode(node.left, resolve);
  const right = evaluateCustomNode(node.right, resolve);
  if (left === null || right === null) return null;
  let result;
  switch (node.op) {
    case "+": result = left + right; break;
    case "-": result = left - right; break;
    case "*": result = left * right; break;
    case "/":
      if (right === 0) return null;
      result = left / right;
      break;
    default: return null;
  }
  return Number.isFinite(result) ? result : null;
}

// A small recursive-descent parser — deliberately not eval(), so a formula
// stored in localStorage can never execute arbitrary code.
function compileCustomFormula(source) {
  const tokens = tokenizeCustomFormula(source);
  if (!tokens.length) throw new Error("Write a formula first.");
  let index = 0;
  const refs = new Set();

  function parsePrimary() {
    const token = tokens[index];
    if (!token) throw new Error("The formula ends too early.");
    if (token.type === "number") {
      index += 1;
      return { type: "number", value: token.value };
    }
    if (token.type === "ref") {
      index += 1;
      refs.add(token.value);
      return { type: "ref", value: token.value };
    }
    if (token.type === "(") {
      index += 1;
      const node = parseExpression();
      if (tokens[index]?.type !== ")") throw new Error("Missing a closing ).");
      index += 1;
      return node;
    }
    throw new Error(`Unexpected “${token.type}” in the formula.`);
  }

  function parseUnary() {
    const token = tokens[index];
    if (token?.type === "+" || token?.type === "-") {
      index += 1;
      return { type: "unary", op: token.type, value: parseUnary() };
    }
    return parsePrimary();
  }

  function parseTerm() {
    let node = parseUnary();
    while (tokens[index]?.type === "*" || tokens[index]?.type === "/") {
      const op = tokens[index].type;
      index += 1;
      node = { type: "binary", op, left: node, right: parseUnary() };
    }
    return node;
  }

  function parseExpression() {
    let node = parseTerm();
    while (tokens[index]?.type === "+" || tokens[index]?.type === "-") {
      const op = tokens[index].type;
      index += 1;
      node = { type: "binary", op, left: node, right: parseTerm() };
    }
    return node;
  }

  const ast = parseExpression();
  if (index < tokens.length) {
    throw new Error(`Unexpected “${tokens[index].type}” after the formula.`);
  }
  const evaluate = (resolve) => evaluateCustomNode(ast, resolve);
  evaluate.refs = [...refs];
  return evaluate;
}

function customFormulaFunction(source) {
  const formula = String(source ?? "").trim();
  if (!formula) return null;
  if (customFormulaCache.has(formula)) return customFormulaCache.get(formula);
  let compiled = null;
  try { compiled = compileCustomFormula(formula); } catch { compiled = null; }
  customFormulaCache.set(formula, compiled);
  return compiled;
}

// Column references accept the header label, the key, and the EUR spellings
// ("Booked (€)", "[Booked]" ...). The Progress gauge reuses attainment, so its
// toolbar name resolves to that cell.
function customNumericRefs(columns, options = {}) {
  const refs = new Map();
  const register = (alias, key) => {
    const name = String(alias ?? "").trim().toLowerCase();
    if (name) refs.set(name, key);
  };
  for (const column of [...columns, ...(options.extra || [])]) {
    if (!["eur", "int", "pct", "dec"].includes(column.fmt)) continue;
    register(column.label, column.key);
    register(column.key, column.key);
    if (column.fmt === "eur") {
      register(`${column.label} (€)`, column.key);
      register(`${column.label} (EUR)`, column.key);
    }
  }
  if (options.progress) register("progress", "attainment");
  return refs;
}

function customFormulaLookup(cells, refs) {
  return (name) => {
    const key = refs.get(String(name ?? "").trim().toLowerCase());
    if (!key || !cells) return null;
    const value = cells[key];
    return typeof value === "number" && Number.isFinite(value) ? value : null;
  };
}

function customColumnValue(column, cells, refs) {
  const compiled = customFormulaFunction(column.formula);
  if (!compiled || !cells) return null;
  try {
    return compiled(customFormulaLookup(cells, refs));
  } catch {
    return null;
  }
}

function customColumnDecimals(column) {
  const value = Number(column?.decimals);
  return Number.isInteger(value) ? Math.max(0, Math.min(4, value)) : 2;
}

function formatCustomColumnValue(value, column) {
  if (value === null || value === undefined || !Number.isFinite(value)) return "—";
  const locale = typeof numberLocale === "string" ? numberLocale : undefined;
  if (column.fmt === "int") {
    return new Intl.NumberFormat(locale, { maximumFractionDigits: 0 })
      .format(Math.round(value));
  }
  const scaled = column.fmt === "tys" ? value / 1000 : value;
  const decimals = customColumnDecimals(column);
  const cacheKey = `${locale || ""}|${decimals}`;
  if (!customDecimalFormatters.has(cacheKey)) {
    customDecimalFormatters.set(cacheKey, new Intl.NumberFormat(locale, {
      minimumFractionDigits: decimals, maximumFractionDigits: decimals,
    }));
  }
  const text = customDecimalFormatters.get(cacheKey).format(scaled);
  return column.fmt === "pct" ? `${text}%` : text;
}

function normalizeCustomColumns(value) {
  if (!Array.isArray(value)) return [];
  const columns = [];
  const labels = new Set();
  const ids = new Set();
  for (const item of value) {
    if (!item || typeof item !== "object") continue;
    const label = String(item.label ?? "").trim().slice(0, 42);
    const formula = String(item.formula ?? "").trim().slice(0, 200);
    if (!label || !formula || labels.has(label.toLowerCase())) continue;
    if (!customFormulaFunction(formula)) continue;
    const fmt = FLAT_CUSTOM_FORMATS.has(item.fmt) ? item.fmt : "num";
    const decimals = Number(item.decimals);
    let id = typeof item.id === "string" && /^custom_[A-Za-z0-9_]+$/.test(item.id)
      ? item.id : customColumnId();
    while (ids.has(id)) id = customColumnId();
    columns.push({
      id, label, formula, fmt,
      decimals: Number.isInteger(decimals) ? Math.max(0, Math.min(4, decimals)) : 2,
    });
    labels.add(label.toLowerCase());
    ids.add(id);
    if (columns.length >= FLAT_CUSTOM_LIMIT) break;
  }
  return columns;
}

function readCustomColumns(storageKey) {
  if (!storageKey) return [];
  try {
    return normalizeCustomColumns(
      JSON.parse(localStorage.getItem(storageKey) || "[]"));
  } catch {
    return [];
  }
}

function writeCustomColumns(storageKey, columns) {
  if (!storageKey) return;
  try {
    localStorage.setItem(storageKey, JSON.stringify(columns));
  } catch { /* private mode or quota */ }
}

// Toolbar and form markup live here so the drill and every product report use
// the same fields, labels and keyboard behaviour. The prefix keeps ids unique
// when more than one report template is present in the document.
function renderColumnButton(prefix) {
  return `<button class="btn small" id="${prefix}-add-column" type="button"
    aria-expanded="false" aria-controls="${prefix}-column-form"
    title="Add a column calculated in this browser">+ Column</button>`;
}

function renderCustomColumnForm(prefix) {
  const id = (name) => `${prefix}-${name}`;
  return `<form class="drill-column-form" id="${id("column-form")}"
      aria-label="Add a custom column" hidden>
      <div class="dcf-field dcf-name">
        <label for="${id("dcf-label")}">Column name</label>
        <input id="${id("dcf-label")}" maxlength="42" autocomplete="off"
          placeholder="Booked per plan">
      </div>
      <div class="dcf-field dcf-formula">
        <label for="${id("dcf-formula")}">Formula</label>
        <input id="${id("dcf-formula")}" maxlength="200" autocomplete="off"
          spellcheck="false" placeholder="[Booked] / [Plan] * 100">
        <div class="dcf-suggest" id="${id("dcf-suggest")}" role="listbox"
          aria-label="Available columns" hidden></div>
      </div>
      <div class="dcf-field">
        <label for="${id("dcf-insert")}">Insert column</label>
        <select id="${id("dcf-insert")}"><option value="">Choose…</option></select>
      </div>
      <div class="dcf-field">
        <label for="${id("dcf-fmt")}">Format</label>
        <select id="${id("dcf-fmt")}">
          <option value="num">Number</option>
          <option value="pct">Percent</option>
          <option value="eur">EUR</option>
          <option value="int">Integer</option>
          <option value="tys">Thousands (tys, ÷ 1000)</option>
        </select>
      </div>
      <div class="dcf-field dcf-dec">
        <label for="${id("dcf-decimals")}">Decimals</label>
        <select id="${id("dcf-decimals")}">
          <option value="0">0</option><option value="1">1</option>
          <option value="2" selected>2</option><option value="3">3</option>
          <option value="4">4</option>
        </select>
      </div>
      <div class="dcf-actions">
        <button class="btn small" type="button" id="${id("dcf-cancel")}">Cancel</button>
        <button class="btn small primary" type="submit" id="${id("dcf-submit")}">Add column</button>
      </div>
      <div class="dcf-help">Arithmetic on numeric columns:
        <code>+ − × ÷ ( )</code>. Type <code>[</code> to pick a column, or use
        Insert column. Example: <code>[Booked] / [Plan] * 100</code> with format
        Percent. Calculated in this browser — the XLSB exports keep the
        standard server columns.</div>
      <div class="dcf-preview" id="${id("dcf-preview")}" aria-live="polite"></div>
      <div class="dcf-error" id="${id("dcf-error")}" role="alert" hidden></div>
    </form>`;
}

/* One custom-column controller per report.
 *
 * The owner keeps the raw spec array on its own state; this factory owns the
 * formula parser, validation, the shared form and the add/remove flow. It only
 * needs the base columns for references and one sample row for the preview.
 */
function createCustomColumns(config = {}) {
  const prefix = config.prefix || "flat";
  const id = (name) => `${prefix}-${name}`;
  const limit = config.limit ?? FLAT_CUSTOM_LIMIT;
  let cachedSource = null;
  let cachedRefs = null;
  let suggest = { open: false, items: [], index: 0, query: "", start: 0, end: 0 };

  const el = (name) => document.getElementById(id(name));

  function specs() {
    return (config.getState?.() || []).map((column) => ({
      ...column, key: column.id, custom: true,
    }));
  }

  function baseColumns() {
    return config.getColumns?.() || [];
  }

  function refs() {
    const source = baseColumns();
    if (source !== cachedSource) {
      cachedSource = source;
      cachedRefs = customNumericRefs(source, {
        extra: config.getExtraColumns?.() || [],
        progress: Boolean(config.hasProgress),
      });
    }
    return cachedRefs;
  }

  function choices() {
    const seen = new Set();
    const items = [];
    for (const column of [...baseColumns(), ...(config.getExtraColumns?.() || [])]) {
      if (!["eur", "int", "pct", "dec"].includes(column.fmt)) continue;
      if (seen.has(column.label.toLowerCase())) continue;
      seen.add(column.label.toLowerCase());
      items.push({ label: column.label, key: column.key });
    }
    if (config.hasProgress && !seen.has("progress")) {
      items.push({ label: "Progress", key: "progress" });
    }
    return items;
  }

  function value(spec, cells) {
    return customColumnValue(spec, cells, refs());
  }

  function format(valueToFormat, spec) {
    return config.format
      ? config.format(valueToFormat, spec)
      : formatCustomColumnValue(valueToFormat, spec);
  }

  // ---- form -------------------------------------------------------------
  function setFormError(message) {
    const error = el("dcf-error");
    if (!error) return;
    error.hidden = !message;
    error.textContent = message || "";
  }

  function populateInsert() {
    const select = el("dcf-insert");
    if (!select) return;
    const placeholder = document.createElement("option");
    placeholder.value = "";
    placeholder.textContent = "Choose…";
    select.replaceChildren(placeholder);
    for (const choice of choices()) {
      const option = document.createElement("option");
      option.value = choice.label;
      option.textContent = choice.label;
      select.appendChild(option);
    }
  }

  function resetForm() {
    for (const [name, value] of [["dcf-label", ""], ["dcf-formula", ""],
      ["dcf-fmt", "num"], ["dcf-decimals", "2"]]) {
      const field = el(name);
      if (field) field.value = value;
    }
    setFormError("");
    const preview = el("dcf-preview");
    if (preview) {
      preview.textContent = "";
      preview.classList.remove("is-invalid");
    }
  }

  function hideSuggest() {
    const box = el("dcf-suggest");
    if (box) {
      box.hidden = true;
      box.replaceChildren();
    }
    suggest = { open: false, items: [], index: 0, query: "", start: 0, end: 0 };
  }

  function suggestContext() {
    const input = el("dcf-formula");
    if (!input || el("column-form")?.hidden) return null;
    const caret = input.selectionStart ?? input.value.length;
    const before = input.value.slice(0, caret);
    const open = before.lastIndexOf("[");
    if (open === -1) return null;
    if (before.indexOf("]", open) !== -1) return null;
    const close = input.value.indexOf("]", caret);
    const end = close === -1 ? caret : close + 1;
    const query = input.value.slice(open + 1, close === -1 ? caret : close);
    if (/[+\-*/()\[\]]/.test(query)) return null;
    return { start: open, end, query: query.trim() };
  }

  function updateSuggest() {
    const box = el("dcf-suggest");
    if (!box) return;
    const context = suggestContext();
    if (!context) {
      hideSuggest();
      return;
    }
    const query = context.query.toLowerCase();
    const items = choices().filter((choice) => !query
      || choice.label.toLowerCase().includes(query)
      || choice.key.toLowerCase().includes(query));
    const sameQuery = suggest.open && suggest.query === query;
    const index = sameQuery
      ? Math.min(suggest.index, Math.max(0, items.length - 1)) : 0;
    suggest = {
      open: true, items, index, query,
      start: context.start, end: context.end,
    };
    box.replaceChildren();
    if (!items.length) {
      const empty = document.createElement("div");
      empty.className = "dcf-suggest-empty";
      empty.textContent = "No matching numeric column.";
      box.appendChild(empty);
      box.hidden = false;
      return;
    }
    items.forEach((item, itemIndex) => {
      const button = document.createElement("button");
      button.type = "button";
      button.className = "dcf-suggest-item"
        + (itemIndex === index ? " is-active" : "");
      button.setAttribute("role", "option");
      button.setAttribute("aria-selected", String(itemIndex === index));
      const label = document.createElement("span");
      label.textContent = item.label;
      const key = document.createElement("small");
      key.textContent = item.key;
      button.append(label, key);
      button.addEventListener("mousedown", (event) => event.preventDefault());
      button.addEventListener("click", (event) => {
        event.preventDefault();
        applySuggest(itemIndex);
      });
      box.appendChild(button);
    });
    box.hidden = false;
  }

  function moveSuggest(delta) {
    const box = el("dcf-suggest");
    if (!box || box.hidden || !suggest.items.length) return;
    const count = suggest.items.length;
    suggest.index = (suggest.index + delta + count) % count;
    const items = [...box.querySelectorAll(".dcf-suggest-item")];
    items.forEach((item, index) => {
      const active = index === suggest.index;
      item.classList.toggle("is-active", active);
      item.setAttribute("aria-selected", String(active));
    });
    items[suggest.index]?.scrollIntoView({ block: "nearest" });
  }

  function applySuggest(index) {
    const item = suggest.items[index];
    const input = el("dcf-formula");
    if (!item || !input) return;
    const before = input.value.slice(0, suggest.start);
    const after = input.value.slice(suggest.end);
    const token = `[${item.label}]`;
    input.value = before + token + after;
    const caret = before.length + token.length;
    input.focus();
    input.setSelectionRange(caret, caret);
    hideSuggest();
    updatePreview();
  }

  function handleFormulaKeydown(event) {
    const box = el("dcf-suggest");
    const open = Boolean(box && !box.hidden && suggest.open);
    if (!open) return;
    if (event.key === "ArrowDown" || event.key === "ArrowUp") {
      event.preventDefault();
      moveSuggest(event.key === "ArrowDown" ? 1 : -1);
    } else if (event.key === "Enter" || event.key === "Tab") {
      if (!suggest.items.length) return;
      event.preventDefault();
      event.stopPropagation();
      applySuggest(suggest.index);
    } else if (event.key === "Escape") {
      event.preventDefault();
      event.stopPropagation();
      hideSuggest();
    }
  }

  function insertColumnRef(name) {
    const input = el("dcf-formula");
    if (!input || !name) return;
    const start = input.selectionStart ?? input.value.length;
    const end = input.selectionEnd ?? start;
    const token = `[${name}]`;
    input.value = input.value.slice(0, start) + token + input.value.slice(end);
    input.focus();
    input.setSelectionRange(start + token.length, start + token.length);
    hideSuggest();
    updatePreview();
  }

  function updatePreview() {
    const formulaInput = el("dcf-formula");
    const preview = el("dcf-preview");
    if (!formulaInput || !preview) return;
    preview.classList.remove("is-invalid");
    const formula = formulaInput.value.trim();
    if (!formula) { preview.textContent = ""; return; }
    const compiled = customFormulaFunction(formula);
    if (!compiled) {
      preview.textContent = "Formula is not complete yet.";
      preview.classList.add("is-invalid");
      return;
    }
    const sample = config.getSample?.();
    if (!sample?.cells) {
      preview.textContent = "Load the report to preview.";
      return;
    }
    const known = refs();
    const unknown = (compiled.refs || [])
      .filter((name) => !known.has(name.trim().toLowerCase()));
    if (unknown.length) {
      preview.textContent = `Unknown column: ${unknown.join(", ")}`;
      preview.classList.add("is-invalid");
      return;
    }
    const valueToPreview = compiled(customFormulaLookup(sample.cells, known));
    const spec = {
      fmt: el("dcf-fmt")?.value || "num",
      decimals: Number(el("dcf-decimals")?.value ?? 2),
    };
    preview.textContent = `Preview · ${sample.name || "Total"}: `
      + formatCustomColumnValue(valueToPreview, spec);
  }

  function setOpen(open) {
    const form = el("column-form");
    const button = el("add-column");
    if (!form || !button) return;
    form.hidden = !open;
    button.setAttribute("aria-expanded", String(open));
    if (open) {
      populateInsert();
      setFormError("");
      updatePreview();
      el("dcf-label")?.focus();
    }
    hideSuggest();
  }

  function submit(event) {
    event.preventDefault();
    setFormError("");
    const label = String(el("dcf-label")?.value ?? "").trim();
    const formula = String(el("dcf-formula")?.value ?? "").trim();
    const fmtValue = el("dcf-fmt")?.value;
    const fmt = FLAT_CUSTOM_FORMATS.has(fmtValue) ? fmtValue : "num";
    const decimalsValue = Number(el("dcf-decimals")?.value ?? 2);
    const decimals = Number.isInteger(decimalsValue)
      ? Math.max(0, Math.min(4, decimalsValue)) : 2;
    const fail = (message) => setFormError(message);
    if (!label) return fail("Give the column a name.");
    if (label.length > 42) return fail("Keep the name to 42 characters or fewer.");
    if (!formula) return fail("Write a formula, for example [Booked] / [Plan].");
    const current = config.getState?.() || [];
    if (current.length >= limit) {
      return fail(`The table supports up to ${limit} custom columns.`);
    }
    if (current.some(
      (column) => column.label.toLowerCase() === label.toLowerCase())) {
      return fail(`A column named “${label}” already exists.`);
    }
    let compiled;
    try {
      compiled = compileCustomFormula(formula);
    } catch (err) {
      return fail(err.message);
    }
    if (!config.getSample?.()?.cells) return fail("The report is still loading.");
    const known = refs();
    const unknown = (compiled.refs || [])
      .filter((name) => !known.has(name.trim().toLowerCase()));
    if (unknown.length) {
      return fail(`Unknown column: ${unknown.join(", ")}. Use the names from `
        + "the header, for example [Booked], [Plan], [Attainment].");
    }
    const spec = {
      id: customColumnId(), label, formula, fmt, decimals,
    };
    config.setState?.([...current, spec]);
    setOpen(false);
    resetForm();
    config.onChange?.(spec);
    document.querySelector(`th[data-col="${spec.id}"], `
      + `th[data-column-key="${spec.id}"]`)
      ?.scrollIntoView({ block: "nearest", inline: "nearest" });
    if (typeof showToast === "function") {
      showToast(`Added column “${label}”.`, { type: "success" });
    }
    return undefined;
  }

  function remove(columnId) {
    const current = config.getState?.() || [];
    const column = current.find((item) => item.id === columnId);
    if (!column) return;
    config.setState?.(current.filter((item) => item.id !== columnId));
    config.onRemove?.(column.id);
    config.onChange?.(column);
    if (typeof showToast === "function") {
      showToast(`Removed column “${column.label}”.`);
    }
  }

  // Wire the shared form once per rendered page. Templates are rebuilt on
  // navigation, so the guard is per form element, not per controller.
  function mount() {
    const form = el("column-form");
    const button = el("add-column");
    if (!form || !button || form.dataset.customBound === "1") return;
    form.dataset.customBound = "1";
    button.addEventListener("click", () => setOpen(form.hidden));
    el("dcf-cancel")?.addEventListener("click", () => {
      setOpen(false);
      button.focus();
    });
    el("dcf-formula")?.addEventListener("input", () => {
      updatePreview();
      updateSuggest();
    });
    const formulaInput = el("dcf-formula");
    formulaInput?.addEventListener("keydown", handleFormulaKeydown);
    formulaInput?.addEventListener("click", updateSuggest);
    formulaInput?.addEventListener("keyup", (event) => {
      if (["ArrowLeft", "ArrowRight", "Home", "End"].includes(event.key)) {
        updateSuggest();
      }
    });
    formulaInput?.addEventListener("blur", hideSuggest);
    el("dcf-fmt")?.addEventListener("change", updatePreview);
    el("dcf-decimals")?.addEventListener("change", updatePreview);
    el("dcf-insert")?.addEventListener("change", (event) => {
      insertColumnRef(event.target.value);
      event.target.value = "";
    });
    form.addEventListener("submit", submit);
    form.addEventListener("keydown", (event) => {
      if (event.key !== "Escape") return;
      event.preventDefault();
      setOpen(false);
      button.focus();
    });
  }

  return { specs, value, format, refs, remove, mount, open: setOpen };
}
