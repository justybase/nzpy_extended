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
    // Code and Name are frozen by the Flat stylesheet (nth-child offsets);
    // keep them in the locked prefix no matter what an older layout contains.
    const frozen = columns.filter((column) => this.locked(column));
    if (!frozen.length) return result;
    const frozenKeys = new Set(frozen.map((column) => column.key));
    return [...frozen, ...result.filter(
      (column) => !frozenKeys.has(column.key))];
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
    if (["eur", "num", "int", "tys"].includes(column.fmt)) return "#";
    if (["pct", "progress"].includes(column.fmt)) return "%";
    if (column.fmt === "status") return "S";
    if (["date", "datetime"].includes(column.fmt)) return "DT";
    return "TXT";
  }

  decorateHeader(th, column) {
    th.classList.add("flat-col-head");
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
      ? `Filtered: ${filters[column.key]} — click to edit`
      : `Filter “${column.label}”`;
    filter.addEventListener("click", (event) => {
      event.preventDefault();
      event.stopPropagation();
      this.openPopover(filter, column);
    });
    th.appendChild(filter);
  }

  closePopover() {
    if (this.popover) {
      this.popover.remove();
      this.popover = null;
      document.removeEventListener("pointerdown", this.onOutside);
    }
  }

  openPopover(anchor, column) {
    this.closePopover();
    const popover = document.createElement("div");
    popover.className = "flat-filter-pop";
    const label = document.createElement("div");
    label.className = "flat-filter-title";
    label.textContent = `Filter · ${column.label}`;
    const input = document.createElement("input");
    input.type = "text";
    input.placeholder = this.options.filterPlaceholder?.(column)
      || "Text or >100, <=5, =exact";
    const filters = this.options.getFilters?.() || {};
    input.value = filters[column.key] || "";
    const actions = document.createElement("div");
    actions.className = "flat-filter-actions";
    const apply = document.createElement("button");
    apply.type = "button";
    apply.className = "btn small primary";
    apply.textContent = "Apply";
    const clear = document.createElement("button");
    clear.type = "button";
    clear.className = "btn small";
    clear.textContent = "Clear";
    const submit = () => {
      const current = this.options.getFilters?.() || {};
      const before = current[column.key] || "";
      const next = { ...current };
      const value = input.value.trim();
      if (value) next[column.key] = value;
      else delete next[column.key];
      this.options.setFilters?.(next);
      this.closePopover();
      if (before !== value) this.options.onChange?.();
      this.options.reRender?.();
    };
    apply.addEventListener("click", submit);
    input.addEventListener("keydown", (event) => {
      if (event.key === "Enter") submit();
      if (event.key === "Escape") this.closePopover();
    });
    clear.addEventListener("click", () => {
      const current = this.options.getFilters?.() || {};
      const hadFilter = Boolean(current[column.key]);
      const next = { ...current };
      delete next[column.key];
      this.options.setFilters?.(next);
      this.closePopover();
      if (hadFilter) this.options.onChange?.();
      this.options.reRender?.();
    });
    actions.append(apply, clear);
    popover.append(label, input, actions);
    document.body.appendChild(popover);
    const rect = anchor.getBoundingClientRect();
    const width = 220;
    const left = Math.min(
      Math.max(8, rect.left), Math.max(8, window.innerWidth - width - 8));
    const below = rect.bottom + 4;
    popover.style.left = `${left}px`;
    popover.style.top = `${below + 120 > window.innerHeight
      ? Math.max(8, rect.top - 124) : below}px`;
    input.focus();
    this.popover = popover;
    document.addEventListener("pointerdown", this.onOutside);
  }

  matches(row, column, text) {
    const raw = row.cells?.[column.key] ?? row[column.key];
    const display = String(this.options.format?.(raw, column.fmt) ?? raw ?? "");
    const query = text.trim();
    const comparison = /^(>=|<=|!=|>|<|=)\s*(-?[\d.,\s]+)$/.exec(query);
    if (comparison && typeof raw === "number") {
      const target = Number(
        comparison[2].replace(/[\s,]/g, "").replace(",", "."));
      if (!Number.isFinite(target)) return true;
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
    return lower.includes(query.toLowerCase());
  }

  filterRows(rows, filters = null) {
    const active = Object.entries(filters || this.options.getFilters?.() || {})
      .filter(([, value]) => value);
    if (!active.length) return rows;
    const columns = new Map(
      (this.options.getColumns?.() || []).map((column) => [column.key, column]));
    return rows.filter((row) => active.every(([key, text]) => {
      const column = columns.get(key);
      return column ? this.matches(row, column, text) : true;
    }));
  }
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

function readFlatPanelPreference() {
  try {
    return localStorage.getItem(FLAT_PANEL_KEY) === "on";
  } catch {
    return false;
  }
}

function setFlatPanelPreference(value) {
  try {
    localStorage.setItem(FLAT_PANEL_KEY, value ? "on" : "off");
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
          title="First record">« First</button>
        <button type="button" class="btn small" data-nav="prev"
          title="Previous record (←)">‹ Prev</button>
        <span class="flat-panel-pos" aria-live="polite"></span>
        <button type="button" class="btn small" data-nav="next"
          title="Next record (→)">Next ›</button>
        <button type="button" class="btn small" data-nav="last"
          title="Last record">Last »</button>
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
  };

  const columnLabel = (column) =>
    config.columnLabel?.(column) || column.label || column.key || "";
  const columnType = (column) =>
    config.columnType?.(column) || String(column.fmt || "str").toUpperCase();

  const buildField = (column) => {
    const row = rows[index];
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
    const active = config.filters?.[column.key];
    if (active) filter.classList.add("is-active");
    filter.title = active
      ? `Filtered: ${active} — click to edit`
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
    this.baseline = this.serialise();
  }

  defaultPayload() {
    return {
      report: this.report,
      name: FLAT_DEFAULT_LAYOUT,
      column_order: [],
      filters: {},
      sort: null,
      freeze_columns: true,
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
    const freeze = typeof raw.freeze_columns === "boolean"
      ? raw.freeze_columns : true;
    return { column_order: order, filters, sort, freeze_columns: freeze };
  }

  serialise(value = this.state()) {
    const filters = {};
    Object.keys(value.filters).sort().forEach((key) => {
      const text = String(value.filters[key] ?? "").trim();
      if (text) filters[key] = text;
    });
    const sort = value.sort
      ? { key: String(value.sort.key), dir: value.sort.dir === 1 ? 1 : -1 }
      : null;
    return JSON.stringify({
      column_order: value.column_order.map(String),
      filters,
      sort,
      freeze_columns: value.freeze_columns !== false,
    });
  }

  setVisible(visible) {
    this.visible = Boolean(visible);
    if (this.root) this.root.hidden = !this.visible;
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
    freezeLabel.title = "Keep Code and Name at the left edge while scrolling";
    const freeze = document.createElement("input");
    freeze.type = "checkbox";
    freeze.addEventListener("change", () => {
      if (this.applying || this.busy) return;
      this.options.setFreeze?.(freeze.checked);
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
      update, save, remove, reset, form, error);
    this.root = root;
    this.els = {
      select, freeze, status, makeDefault, update, save, remove, reset,
      form, name, error,
    };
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
    freeze.checked = this.state().freeze_columns;
    freeze.disabled = this.busy;
    save.disabled = this.busy;
    update.disabled = this.busy;
    remove.disabled = this.busy;
    reset.disabled = this.busy;
    makeDefault.disabled = this.busy;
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
        column_order: [], filters: {}, sort: null, freeze_columns: true,
      };
    }
    return this.configs.find((config) => config.name === name) || {
      column_order: [], filters: {}, sort: null, freeze_columns: true,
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
    const freeze = !layout || typeof layout.freeze_columns !== "boolean"
      ? true : layout.freeze_columns;
    this.applying = true;
    try {
      this.options.applyState?.({
        column_order: order, filters, sort, freeze_columns: freeze,
      });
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
      const initial = this.defaultName || this.active;
      this.active = initial;
      this.applyLayout(this.layoutFor(initial));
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
}
