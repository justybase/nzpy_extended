/* Sales Network MIS — single-page frontend.
 * Report pages come from /api/report/{id}; exports via /api/export/... (xlspy).
 * Sales ledger: /api/ledger (server-side pagination + filtering).
 * People views: /api/people (advisor panels, my branch / my results).
 */
"use strict";

const MENU = [
  { sep: "Reports" },
  { id: "overview", label: "Overview", type: "report", icon: "grid" },
  { id: "network_cockpit", label: "Network cockpit", type: "cockpit", cockpit: "overview", icon: "gauge" },
  { id: "pipeline_pacing", label: "Pipeline & pacing", type: "cockpit", cockpit: "pipeline", icon: "funnel" },
  { id: "branch_network", label: "Branch network", type: "cockpit", cockpit: "branches", icon: "building" },
  { id: "daily_performance", label: "Daily performance", type: "performance", icon: "pulse" },
  { id: "loans", label: "Loans", type: "report", icon: "banknote" },
  { id: "investments", label: "Investments", type: "report", icon: "trending" },
  { id: "insurance", label: "Insurance", type: "report", icon: "shield" },
  { id: "current_accounts", label: "Current accounts (ROR)", type: "report", icon: "wallet" },
  { id: "ror_balances", label: "ROR balances", type: "report", icon: "layers" },
  { id: "savings_accounts", label: "Savings accounts", type: "report", icon: "coins" },
  { id: "term_deposits", label: "Term deposits", type: "report", icon: "lock" },
  { id: "clients", label: "Client acquisition & churn", type: "report", icon: "users" },
  { id: "penetration", label: "Product penetration", type: "report", icon: "target" },
  { id: "campaigns", label: "Campaign effectiveness", type: "report", icon: "megaphone" },
  { sep: "Sales force" },
  { id: "advisors", label: "Advisor performance", type: "advisors", icon: "usercheck" },
  { id: "champions", label: "Champions League", type: "league", icon: "trophy" },
  { sep: "Organization" },
  { id: "hierarchy_drill", label: "Hierarchy drill", type: "drilltree", icon: "treegrid" },
  { id: "product_drill", label: "Product drill", type: "productdrill", icon: "box" },
  { id: "product_matrix", label: "Product × hierarchy", type: "productmatrix", icon: "matrix" },
  { id: "product_nested", label: "Nested product matrix", type: "productnested", icon: "columns" },
  { sep: "My views" },
  { id: "my_branch", label: "My branch", type: "personal", scope: "branch", icon: "home" },
  { id: "my_results", label: "My results", type: "personal", scope: "advisor", icon: "barchart" },
  { id: "daily_brief", label: "Daily brief", type: "brief", icon: "file" },
  { sep: "Detail" },
  { id: "ledger", label: "Sales ledger", type: "ledger", icon: "list" },
  { sep: "Examples" },
  { id: "progress_gallery", label: "Progress gallery", type: "progressgallery", icon: "barchart" },
  { sep: "Governance" },
  { id: "data_quality", label: "Data quality", type: "quality", icon: "shieldcheck" },
];

// Inline 24x24 stroke icons for the sidebar (trusted, static markup).
const ICONS = {
  grid: '<rect x="3" y="3" width="7" height="7" rx="1.5"/><rect x="14" y="3" width="7" height="7" rx="1.5"/><rect x="3" y="14" width="7" height="7" rx="1.5"/><rect x="14" y="14" width="7" height="7" rx="1.5"/>',
  gauge: '<path d="M12 14l4-4"/><path d="M4 18a8 8 0 1 1 16 0"/>',
  funnel: '<path d="M3 5h18l-7 8v5l-4 2v-7Z"/>',
  building: '<path d="M4 21V6a1 1 0 0 1 1-1h9a1 1 0 0 1 1 1v15"/><path d="M15 21V10h4a1 1 0 0 1 1 1v10M8 9h3M8 13h3M8 17h3M18 14h1M18 17h1M3 21h18"/>',
  pulse: '<path d="M3 12h4l2 6 4-14 2 8h6"/>',
  banknote: '<rect x="2.5" y="6" width="19" height="12" rx="2"/><circle cx="12" cy="12" r="2.4"/><path d="M6 10v4M18 10v4"/>',
  trending: '<path d="M3 17l5-5 4 4 8-8"/><path d="M15 8h5v5"/>',
  shield: '<path d="M12 3l7 3v6c0 4.5-3 7.8-7 9-4-1.2-7-4.5-7-9V6Z"/><path d="M9.5 12l2 2 3.5-4"/>',
  wallet: '<rect x="3" y="6" width="18" height="13" rx="2"/><path d="M3 10h18M16 14h2"/>',
  layers: '<path d="M12 3l9 5-9 5-9-5 9-5Z"/><path d="M3 13l9 5 9-5"/>',
  coins: '<ellipse cx="12" cy="6.5" rx="7" ry="3"/><path d="M5 6.5v5c0 1.7 3.1 3 7 3s7-1.3 7-3v-5"/><path d="M5 11.5v5c0 1.7 3.1 3 7 3s7-1.3 7-3v-5"/>',
  lock: '<rect x="4.5" y="10" width="15" height="10" rx="2"/><path d="M8 10V7.5a4 4 0 0 1 8 0V10M12 14v2"/>',
  users: '<circle cx="9" cy="8" r="3.2"/><path d="M3 20a6 6 0 0 1 12 0"/><path d="M16 5.5a3.2 3.2 0 0 1 0 5M18 14a6 6 0 0 1 3 5"/>',
  target: '<circle cx="12" cy="12" r="8"/><circle cx="12" cy="12" r="3.5"/><path d="M12 2v3M12 19v3M2 12h3M19 12h3"/>',
  megaphone: '<path d="M3 11v2a2 2 0 0 0 2 2h1l4 4V5L6 9H5a2 2 0 0 0-2 2Z"/><path d="M14 8a5 5 0 0 1 0 8M17 5a9 9 0 0 1 0 14"/>',
  usercheck: '<circle cx="9" cy="8" r="3.4"/><path d="M3 20a6 6 0 0 1 11-3.3"/><path d="M16 17l2 2 4-4"/>',
  trophy: '<path d="M8 4h8v5a4 4 0 0 1-8 0Z"/><path d="M8 6H5a3 3 0 0 0 3 4M16 6h3a3 3 0 0 1-3 4"/><path d="M12 13v3M9 20h6M10 20c0-2 .5-3 2-4 1.5 1 2 2 2 4"/>',
  treegrid: '<rect x="3" y="4" width="18" height="16" rx="2"/><path d="M3 10h18M9 10v10M13 14h4M13 17h4"/>',
  box: '<path d="M21 8l-9-5-9 5 9 5 9-5Z"/><path d="M3 8v8l9 5 9-5V8"/><path d="M12 13v8"/>',
  matrix: '<rect x="3" y="3" width="18" height="18" rx="2"/><path d="M3 9h18M3 15h18M9 3v18M15 3v18"/>',
  columns: '<rect x="3" y="4" width="18" height="16" rx="1.5"/><path d="M3 9h18M9 9v11M15 9v11M9 4v5M15 4v5"/>',
  home: '<path d="M4 11l8-7 8 7"/><path d="M6 10v10h12V10"/><path d="M10 20v-5h4v5"/>',
  barchart: '<path d="M4 20V10M10 20V4M16 20v-7M22 20H2"/>',
  file: '<path d="M6 3h8l4 4v14H6Z"/><path d="M14 3v4h4M9 12h6M9 16h6"/>',
  list: '<path d="M8 6h13M8 12h13M8 18h13M3.5 6h.01M3.5 12h.01M3.5 18h.01"/>',
  shieldcheck: '<path d="M12 3l7 3v6c0 4.5-3 7.8-7 9-4-1.2-7-4.5-7-9V6Z"/><path d="M9 12l2 2 4-4"/>',
};

function iconMarkup(name) {
  const body = ICONS[name];
  if (!body) return "";
  return `<svg viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="1.8" stroke-linecap="round" stroke-linejoin="round" aria-hidden="true">${body}</svg>`;
}

const PALETTE = ["#167d8d", "#6775c5", "#d9a44a", "#c86c73", "#6d9b85",
                 "#956daa", "#4f8eb8", "#a08667", "#9da851", "#52a9a0",
                 "#53668a", "#b58fac", "#c48851", "#808995", "#a4baa0"];
const PALETTE_DARK = ["#4fc3cf", "#8f9be8", "#e6bb6b", "#e08d95", "#83c1a3",
                      "#b58fd0", "#6fb0dc", "#c2a37f", "#bcc36f", "#71c9c0",
                      "#8296c4", "#d3aecd", "#dcab72", "#a2abb5", "#bcd6b8"];

const MONTHS = ["January", "February", "March", "April", "May", "June",
                "July", "August", "September", "October", "November", "December"];

const state = { page: "overview", from: null, to: null, dim: null,
                asOf: null, attribution: "historical" };
const charts = [];      // active Chart.js instances
window.addEventListener("beforeprint", () => {
  for (const chart of charts) chart.resize();
});
window.addEventListener("afterprint", () => {
  for (const chart of charts) chart.resize();
});
const sortState = {};   // tableId -> {col, dir}
let pageRequestId = 0;  // prevents an older response replacing a newer view
let ledgerRequestId = 0; // stale guard for ledger pagination/filter/sort
let drillRequestId = 0; // stale guard for drill-down
let panelRequestId = 0; // stale guard for advisor panels
let cumulativeRequestId = 0; // stale guard for cumulative views
let briefRequestId = 0; // stale guard for daily brief
let ALL_MONTHS = [];    // available months from /api/meta
let ALL_SNAPSHOTS = []; // exact reporting cut-offs from the audit ledger
let currentUser = null; // authenticated/effective session user
let inflightRequests = 0; // drives the thin top progress bar
const THEME_KEY = "mis.theme";
const UI_STATE_KEY = "mis.ui.state.v1";
const DRILL_AUTO_EXPAND_KEY = "mis.drillAutoExpand.v1";
const USER_ROLES = [
  "MIS_SQL_DEVELOPER", "NETWORK_HEAD", "HQ_FULL_ACCESS", "APP_TESTER",
  "REGIONAL_DIRECTOR", "AREA_MANAGER", "BRANCH_DIRECTOR", "BRANCH_MANAGER",
  "CUSTOMER_ADVISOR", "ADVISOR",
];

// Row-level drill-through: which reports and which first columns are clickable
const DRILLABLE_PAGES = new Set([
  "loans", "investments", "insurance",
  "current_accounts", "savings_accounts", "term_deposits",
]);
const DRILL_TARGETS = { branch_code: "advisors", advisor_code: "sales", region_code: "branches" };
const DRILL_LABELS = { advisors: "Advisors", sales: "Sales", branches: "Branches" };
const drillState = { open: false, target: null, key: null, label: null, page: null };

// server-side paginated ledger state
const ledgerState = {
  q: "", group: "", channel: "", status: "",
  sort: "sale_date", dir: "desc", page: 1, pageSize: 50, qTimer: null,
};
// person / personal-view state
const personState = { code: null, month: null };
const briefState = { scope: "advisor", code: null, month: null };
// Lazy hierarchy drill: one level is fetched per click and kept in memory.
const drillTreeState = {
  query: "", expanded: new Set(), children: new Map(),
  loading: new Set(), sort: { key: "amount", dir: -1 },
  density: "compact", customColumns: [], loadingAll: false, flatPayload: null,
  expanding: false, expandRun: 0, expandController: null,
  flatColumnOrder: [], flatColumnFilters: {}, flatFreezeColumns: true,
  flatPanel: readFlatPanelPreference("hierarchy_drill"), panelIndex: 0,
  flatSorts: [{ key: "amount", dir: -1 }],
  flatColumnWidths: {}, flatHiddenColumns: [], flatFreezeCount: 2,
};

const $ = (id) => document.getElementById(id);

/* -------------------------------------------------------------- theme */

function cssVar(name, fallback) {
  const value = getComputedStyle(document.documentElement).getPropertyValue(name).trim();
  return value || fallback;
}

function currentTheme() {
  return document.documentElement.getAttribute("data-theme") === "dark" ? "dark" : "light";
}

function applyTheme(theme) {
  document.documentElement.setAttribute("data-theme", theme);
  try { localStorage.setItem(THEME_KEY, theme); } catch { /* private mode */ }
  const meta = $("meta-theme-color");
  if (meta) meta.setAttribute("content", theme === "dark" ? "#0b141c" : "#0f2530");
  const toggle = $("theme-toggle");
  if (toggle) toggle.setAttribute("aria-pressed", String(theme === "dark"));
}

function toggleTheme() {
  applyTheme(currentTheme() === "dark" ? "light" : "dark");
  // Charts read design tokens at build time, so rebuild the current view.
  selectPage(state.page);
}

/* ------------------------------------------------ UI state persistence */

function persistUiState() {
  try {
    localStorage.setItem(UI_STATE_KEY, JSON.stringify({
      from: state.from, to: state.to, dim: state.dim,
      asOf: state.asOf, attribution: state.attribution,
      ledger: {
        q: ledgerState.q, group: ledgerState.group, channel: ledgerState.channel,
        status: ledgerState.status, sort: ledgerState.sort, dir: ledgerState.dir,
        page: ledgerState.page, pageSize: ledgerState.pageSize,
      },
      drill: {
        density: drillTreeState.density,
        customColumns: drillTreeState.customColumns,
      },
    }));
  } catch { /* private mode */ }
}

function readUiState() {
  try { return JSON.parse(localStorage.getItem(UI_STATE_KEY) || "null") || {}; }
  catch { return {}; }
}

/* ---------------------------------------------------- request progress */

function progressStart() {
  inflightRequests += 1;
  const bar = $("progress");
  if (bar) bar.hidden = false;
}

function progressStop() {
  inflightRequests = Math.max(0, inflightRequests - 1);
  if (inflightRequests > 0) return;
  const bar = $("progress");
  if (!bar) return;
  setTimeout(() => { if (inflightRequests === 0) bar.hidden = true; }, 220);
}

/* ------------------------------------------------- loading skeletons */

function skeletonKpis(count = 6) {
  const grid = $("kpis");
  if (!grid) return;
  grid.hidden = false;
  grid.innerHTML = Array.from({ length: count }, () =>
    '<div class="kpi skeleton"><div class="sk sk-label"></div>' +
    '<div class="sk sk-value"></div><div class="sk sk-line"></div></div>').join("");
}

function skeletonTable(container, rows = 6) {
  if (!container) return;
  container.innerHTML = `<div class="sk-table">${
    Array.from({ length: rows }, () => '<div class="sk sk-row"></div>').join("")}</div>`;
}

function renderError(container, message, retry) {
  if (!container) return;
  container.innerHTML = "";
  const box = document.createElement("div");
  box.className = "empty";
  box.textContent = message;
  if (typeof retry === "function") {
    const button = document.createElement("button");
    button.type = "button";
    button.className = "btn";
    button.textContent = "Retry";
    button.addEventListener("click", retry);
    box.appendChild(button);
  }
  container.appendChild(box);
}

$("menu-toggle").addEventListener("click", () => {
  const open = $("sidebar").classList.toggle("menu-open");
  $("menu-toggle").setAttribute("aria-expanded", String(open));
});

// Number locale is a project-level default with a per-user override in the
// toolbar. "auto" follows the browser language; the fallback is Polish, the
// deployment default for this demo. Change NUMBER_LOCALE_DEFAULT (or the
// toolbar selection) to use another system.
const NUMBER_LOCALE_DEFAULT = "pl-PL";
const NUMBER_LOCALE_STORAGE_KEY = "mis.numberLocale.v1";
const NUMBER_LOCALE_OPTIONS = new Set(["auto", "pl-PL", "en-IE"]);
let numberLocalePreference = NUMBER_LOCALE_DEFAULT;
let numberLocale = NUMBER_LOCALE_DEFAULT;
let fmtEur;
let fmtInt;
let drillInteger;
let drillDecimalFormatters = new Map();

function resolveNumberLocale(preference) {
  if (preference !== "auto") return preference;
  const languages = navigator.languages?.length
    ? navigator.languages : [navigator.language || ""];
  for (const language of languages) {
    if (/^pl\b/i.test(language)) return "pl-PL";
    if (/^en\b/i.test(language)) return "en-IE";
  }
  return NUMBER_LOCALE_DEFAULT;
}

function configureNumberLocale(preference, { persist = false, rerender = false } = {}) {
  numberLocalePreference = NUMBER_LOCALE_OPTIONS.has(preference)
    ? preference : NUMBER_LOCALE_DEFAULT;
  numberLocale = resolveNumberLocale(numberLocalePreference);
  fmtEur = new Intl.NumberFormat(numberLocale, {
    style: "currency", currency: "EUR",
    minimumFractionDigits: 0, maximumFractionDigits: 2,
  });
  fmtInt = new Intl.NumberFormat(numberLocale);
  drillInteger = new Intl.NumberFormat(numberLocale, { maximumFractionDigits: 0 });
  drillDecimalFormatters = new Map();
  if (persist) {
    try { localStorage.setItem(NUMBER_LOCALE_STORAGE_KEY, numberLocalePreference); }
    catch { /* private mode */ }
  }
  const select = $("select-number-locale");
  if (select) select.value = numberLocalePreference;
  if (rerender && currentUser && !$("app").hidden) selectPage(state.page);
}

function readNumberLocalePreference() {
  try {
    const saved = localStorage.getItem(NUMBER_LOCALE_STORAGE_KEY);
    if (NUMBER_LOCALE_OPTIONS.has(saved)) return saved;
  } catch { /* private mode */ }
  return NUMBER_LOCALE_DEFAULT;
}

function initNumberLocale() {
  configureNumberLocale(readNumberLocalePreference());
  const select = $("select-number-locale");
  if (!select) return;
  select.addEventListener("change", () => {
    configureNumberLocale(select.value, { persist: true, rerender: true });
  });
}

function decimalFormatter(decimals) {
  if (!drillDecimalFormatters.has(decimals)) {
    drillDecimalFormatters.set(decimals, new Intl.NumberFormat(numberLocale, {
      minimumFractionDigits: decimals, maximumFractionDigits: decimals,
    }));
  }
  return drillDecimalFormatters.get(decimals);
}

function formatNumber(value, decimals = 0) {
  return decimalFormatter(decimals).format(value);
}

function formatPercent(value, decimals = 1) {
  return `${formatNumber(value, decimals)}%`;
}

// Keep precise amounts in tables and expose them on the compact KPI value.
function formatKpiValue(value, fmt) {
  if (typeof value === "number" && Math.abs(value) >= 1000000 && ["eur", "int"].includes(fmt)) {
    return new Intl.NumberFormat(numberLocale, {
      notation: "compact", maximumFractionDigits: 2,
      ...(fmt === "eur" ? { style: "currency", currency: "EUR" } : {}),
    }).format(value);
  }
  return formatValue(value, fmt);
}

function monthLabel(ym) {
  const [y, m] = ym.split("-");
  return `${MONTHS[parseInt(m, 10) - 1]} ${y}`;
}

function formatValue(value, fmt) {
  if (value === null || value === undefined) return "—";
  switch (fmt) {
    case "eur": return fmtEur.format(value);
    case "int": return fmtInt.format(value);
    case "pct": return `${decimalFormatter(2).format(Number(value))}%`;
    case "dec": return decimalFormatter(2).format(Number(value));
    default: return String(value);
  }
}

function showToast(msg, options = 5000) {
  const t = $("toast");
  let ms = 5000;
  let type = "info";
  if (typeof options === "number") ms = options;
  else if (options && typeof options === "object") {
    ms = options.ms ?? 5000;
    type = options.type ?? "info";
  }
  t.className = `toast toast-${type}`;
  t.textContent = msg;
  t.hidden = false;
  clearTimeout(t._timer);
  t._timer = setTimeout(() => { t.hidden = true; }, ms);
}

function showNotice(msg, retry) {
  const n = $("notice");
  n.hidden = !msg;
  n.textContent = msg || "";
  if (msg && typeof retry === "function") {
    const button = document.createElement("button");
    button.type = "button";
    button.className = "btn small";
    button.textContent = "Retry";
    button.addEventListener("click", retry);
    n.appendChild(button);
  }
}

/* ------------------------------------------------------------------ menu */

function renderMenu(activeId) {
  const menu = $("menu");
  menu.innerHTML = "";
  for (const item of MENU) {
    if (item.id === "data_quality" && currentUser && !currentUser.can_view_global_quality) {
      continue;
    }
    if (item.sep) {
      const div = document.createElement("div");
      div.className = "menu-sep";
      div.textContent = item.sep;
      menu.appendChild(div);
      continue;
    }
    const btn = document.createElement("button");
    btn.className = "menu-item" + (item.id === activeId ? " active" : "");
    if (item.id === activeId) btn.setAttribute("aria-current", "page");
    const icon = document.createElement("span");
    icon.className = "menu-icon";
    icon.setAttribute("aria-hidden", "true");
    icon.innerHTML = iconMarkup(item.icon);
    const labelSpan = document.createElement("span");
    labelSpan.className = "menu-label";
    labelSpan.textContent = item.label;
    btn.appendChild(icon);
    btn.appendChild(labelSpan);
    btn.addEventListener("click", () => selectPage(item.id));
    menu.appendChild(btn);
  }
}

function menuItem(id) {
  return MENU.find((m) => m.id === id);
}

function syncUrl() {
  const params = new URLSearchParams();
  params.set("page", state.page);
  if (state.from) params.set("from", state.from);
  if (state.to) params.set("to", state.to);
  if (state.dim) params.set("dim", state.dim);
  if (state.asOf) params.set("as_of", state.asOf);
  params.set("attribution", state.attribution);
  if (state.page === "ledger") {
    if (ledgerState.q) params.set("lq", ledgerState.q);
    if (ledgerState.group) params.set("lg", ledgerState.group);
    if (ledgerState.channel) params.set("lc", ledgerState.channel);
    if (ledgerState.status) params.set("ls", ledgerState.status);
    if (ledgerState.sort !== "sale_date") params.set("lsort", ledgerState.sort);
    if (ledgerState.dir !== "desc") params.set("ldir", ledgerState.dir);
    if (ledgerState.page > 1) params.set("lp", String(ledgerState.page));
    if (ledgerState.pageSize !== 50) params.set("lsize", String(ledgerState.pageSize));
  }
  history.replaceState(null, "", window.location.pathname + "?" + params.toString());
  persistUiState();
}

function restoreUrlState() {
  const params = new URLSearchParams(window.location.search);
  const persisted = readUiState();
  // The landing route always opens Overview; only an explicit URL page wins.
  const page = params.get("page");
  if (page && menuItem(page)) state.page = page;
  state.from = params.get("from") || persisted.from || state.from;
  state.to = params.get("to") || persisted.to || state.to;
  state.dim = params.get("dim") || persisted.dim || state.dim;
  state.asOf = params.get("as_of") || persisted.asOf || state.asOf;
  const attribution = params.get("attribution") || persisted.attribution;
  state.attribution = attribution === "current" ? "current" : "historical";

  // Ledger filters are shareable through the URL and restored from the last visit.
  const stored = persisted.ledger || {};
  const pick = (key, saved, fallback) => {
    if (params.has(key)) return params.get(key);
    return saved === null || saved === undefined ? fallback : saved;
  };
  ledgerState.q = pick("lq", stored.q, ledgerState.q);
  ledgerState.group = pick("lg", stored.group, ledgerState.group);
  ledgerState.channel = pick("lc", stored.channel, ledgerState.channel);
  ledgerState.status = pick("ls", stored.status, ledgerState.status);
  ledgerState.sort = pick("lsort", stored.sort, ledgerState.sort);
  ledgerState.dir = pick("ldir", stored.dir, ledgerState.dir) === "asc" ? "asc" : "desc";
  const pageValue = parseInt(pick("lp", stored.page, ledgerState.page), 10);
  ledgerState.page = Number.isFinite(pageValue) && pageValue > 0 ? pageValue : 1;
  const sizeValue = parseInt(pick("lsize", stored.pageSize, ledgerState.pageSize), 10);
  ledgerState.pageSize = [25, 50, 100, 200].includes(sizeValue) ? sizeValue : 50;

  // Hierarchy drill row density survives reloads, like the ledger filters.
  const storedDensity = persisted.drill?.density;
  drillTreeState.density = ["compact", "comfortable", "flat"].includes(storedDensity)
    ? storedDensity : "compact";
  // A shared Flat link (?density=flat) opens the sheet the sender saw; the
  // product views read FLAT_LINKED_DENSITY at startup, so one link works on
  // all four pages.
  const linkedDensity = params.get("density");
  if (["compact", "comfortable", "flat"].includes(linkedDensity)) {
    drillTreeState.density = linkedDensity;
  }
  drillTreeState.customColumns = normalizeDrillCustomColumns(
    persisted.drill?.customColumns);
}

function selectPage(id) {
  if (id === "data_quality" && currentUser && !currentUser.can_view_global_quality) {
    id = "overview";
  }
  const changed = id !== state.page;
  $("sidebar").classList.remove("menu-open");
  $("menu-toggle").setAttribute("aria-expanded", "false");
  state.page = id;
  syncUrl();
  renderMenu(id);
  const item = menuItem(id);
  $("page-title").textContent = item ? item.label : id;
  document.title = `${item ? item.label : id} · Sales Network MIS`;
  if (changed) {
    const main = $("main");
    if (main) main.focus({ preventScroll: true });
  }
  closeDrill();
  showNotice(null);
  if (item.type === "ledger") loadLedgerPage();
  else if (item.type === "cockpit") loadCockpitPage(item.cockpit);
  else if (item.type === "advisors") loadAdvisorsPage();
  else if (item.type === "performance") loadPerformancePage();
  else if (item.type === "drilltree") loadHierarchyDrillPage();
  else if (item.type === "productdrill") loadProductDrillPage();
  else if (item.type === "productmatrix") loadProductMatrixPage();
  else if (item.type === "productnested") loadProductNestedPage();
  else if (item.type === "league") loadLeaguePage();
  else if (item.type === "quality") loadQualityPage();
  else if (item.type === "progressgallery") loadProgressGalleryPage();
  else if (item.type === "personal") loadPersonalPage(item.scope);
  else if (item.type === "brief") loadBriefPage();
  else loadReportPage();
}

/* ------------------------------------------------------------------ fetch */

async function fetchJSON(url, opts = {}) {
  progressStart();
  try {
    const res = await fetch(url, { credentials: "same-origin", ...opts });
    let body = null;
    try { body = await res.json(); } catch { /* non-JSON */ }
    if (!res.ok) {
      if (res.status === 401 && !url.endsWith("/api/auth/login")) {
        showLogin("Your session has expired. Please sign in again.");
      }
      const detail = body && body.detail ? body.detail : `HTTP ${res.status}`;
      const err = new Error(detail);
      err.status = res.status;
      throw err;
    }
    return body;
  } finally {
    progressStop();
  }
}

function showLogin(message = "") {
  currentUser = null;
  $("app").hidden = true;
  $("login-view").hidden = false;
  $("user-box").hidden = true;
  $("login-error").textContent = message;
  $("login-error").hidden = !message;
  $("login-password").value = "";
  $("login-username").focus();
}

function showDashboard() {
  $("login-view").hidden = true;
  $("app").hidden = false;
  $("user-box").hidden = false;
}

function wireDemoAccounts() {
  document.querySelectorAll(".demo-account-button").forEach((button) => {
    button.addEventListener("click", () => {
      $("login-username").value = button.dataset.demoUsername || "";
      $("login-password").value = button.dataset.demoPassword || "";
      $("login-error").hidden = true;
      $("login-submit").focus();
    });
  });
}

async function submitLogin(event) {
  event.preventDefault();
  const button = $("login-submit");
  const error = $("login-error");
  button.disabled = true;
  error.hidden = true;
  try {
    await fetchJSON("/api/auth/login", {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify({
        username: $("login-username").value,
        password: $("login-password").value,
      }),
    });
    await initSession();
    await initMeta();
    selectPage(state.page || "overview");
  } catch (err) {
    showLogin(err.status === 401 ? "Invalid username or password." :
      `Cannot sign in (${err.message}).`);
  } finally {
    button.disabled = false;
  }
}

async function signOut() {
  try {
    await fetchJSON("/api/auth/logout", { method: "POST" });
  } catch { /* clearing the local UI is still the right logout fallback */ }
  showLogin("You have signed out.");
}

/* ------------------------------------------------------------ layout */

// These pages already ship their own dense BI chrome. Every other report
// inherits the shared dense stylesheet applied through #main.dense-standard.
const DENSE_REPORT_PAGES = new Set([
  "hierarchy_drill", "product_drill", "product_matrix", "product_nested",
  "progress_gallery",
]);

function setLayout({ kpis = false, charts: showCharts = false, synthetic = false,
                     analytic = false, custom = false, fromTo = true,
                     globalPdf = false, insights = false }) {
  $("main").classList.toggle("dense-standard", !DENSE_REPORT_PAGES.has(state.page));
  $("kpis").hidden = !kpis;
  $("charts").hidden = !showCharts;
  $("insights").hidden = !insights;
  $("card-synthetic").hidden = !synthetic;
  $("card-analytic").hidden = !analytic;
  $("custom-page").hidden = !custom;
  $("from-label").hidden = !fromTo;
  $("to-label").hidden = !fromTo;
  $("preset-label").hidden = !fromTo;
  $("dim-label").hidden = true;
  $("btn-charts-pdf").hidden = !globalPdf;
  if (!kpis) $("kpis").innerHTML = "";
  if (!insights) $("insights").innerHTML = "";
  // 'charts' is the global array — the parameter is renamed to avoid shadowing
  if (!showCharts) { for (const c of charts) c.destroy(); charts.length = 0; }
}

/* --------------------------------------------------------- cockpit pages */

async function loadCockpitPage(view) {
  setLayout({ kpis: true, charts: true, custom: true, fromTo: true,
              globalPdf: true, insights: true });
  const requestId = ++pageRequestId;
  const page = $("custom-page");
  const titles = {
    overview: ["Network cockpit", "Executive view of sales performance, plan delivery and network capacity."],
    pipeline: ["Pipeline & pacing", "Manage conversion velocity, business-day pacing and the actions behind the forecast."],
    branches: ["Branch network", "Compare branch productivity, regional coverage and target attainment."],
  };
  const params = new URLSearchParams({ from: state.from, to: state.to });
  if (state.asOf) params.set("as_of", state.asOf);
  params.set("attribution", state.attribution);
  page.innerHTML = `<div class="cockpit-page" data-cockpit="${view}">
    <div class="cockpit-header">
      <div><div class="page-eyebrow">Management information system</div>
        <h2>${titles[view][0]}</h2><p>${titles[view][1]}</p></div>
      <span class="cockpit-context">${monthLabel(state.from)} – ${monthLabel(state.to)}</span>
    </div>
    <div class="cockpit-grid" id="cockpit-content"><div class="empty">Loading cockpit…</div></div>
  </div>`;
  $("page-title").textContent = titles[view][0];
  $("page-subtitle").textContent = titles[view][1] + scopeNote();
  skeletonKpis(6);
  try {
    const payloads = await Promise.all([
      fetchJSON(`/api/report/overview?${params}`),
      view === "pipeline" ? fetchJSON(`/api/report/loans?${params}`) : null,
      view === "branches" ? fetchJSON(`/api/report/overview?${params}&dim=branch`) : null,
    ]);
    if (requestId !== pageRequestId) return;
    const overview = payloads[0];
    renderKpis($("kpis"), overview.kpis || []);
    renderInsights(overview.insights || []);
    renderCharts(view === "overview" ? overview.charts || [] :
      (payloads[1] || payloads[2] || overview).charts || []);
    renderCockpit(view, overview, payloads[1] || payloads[2]);
  } catch (err) {
    if (requestId !== pageRequestId) return;
    renderError($("cockpit-content"), `Could not load cockpit: ${err.message}`,
      () => loadCockpitPage(view));
  }
}

function renderCockpit(view, overview, secondary) {
  const content = $("cockpit-content");
  const synthetic = overview.synthetic || { columns: [], rows: [] };
  const rows = synthetic.rows || [];
  const labels = synthetic.columns || [];
  const table = rows.slice(0, 8).map((row) => `<tr>${row.slice(1).map((cell) =>
    `<td>${formatValue(cell, labels[1]?.fmt || "str")}</td>`).join("")}</tr>`).join("");
  const headers = labels.slice(1).map((column) => `<th>${column.label}</th>`).join("");
  const title = view === "pipeline" ? "Pipeline watchlist" :
    view === "branches" ? "Branch performance ranking" : "Network performance snapshot";
  const copy = view === "pipeline"
    ? "Use the loan report as the operational proxy for current lending velocity."
    : view === "branches"
      ? "Authorized branch results from the same report contract used by the standard overview."
      : "Decision-ready indicators from the live MIS report service.";
  content.innerHTML = `<section class="cockpit-summary card">
      <div class="card-head"><div><h2>${title}</h2><div class="card-sub">${copy}</div></div>
        <a class="btn" href="?page=${view === "branches" ? "overview" : view === "pipeline" ? "loans" : "overview"}">Open detailed report</a></div>
      <div class="table-wrap"><table class="grid"><thead><tr>${headers}</tr></thead><tbody>${table ||
        `<tr><td colspan="${Math.max(labels.length - 1, 1)}" class="empty">No rows in the selected scope.</td></tr>`}</tbody></table></div>
    </section>
    <section class="cockpit-actions card"><div class="card-head"><div><h2>Manager actions</h2>
      <div class="card-sub">Insights are generated by the report service and respect the signed-in scope.</div></div></div>
      <div class="cockpit-action-list">${(overview.insights || []).slice(0, 3).map((item) =>
        `<article class="cockpit-action ${item.severity || "neutral"}"><strong>${item.title}</strong><span>${item.detail}</span>${item.action ? `<b>${item.action}</b>` : ""}</article>`).join("") ||
        `<div class="empty">No actions were returned for this period.</div>`}</div>
    </section>`;
  wireSimpleTable(content.querySelector(".cockpit-summary table.grid"), {
    columns: labels.slice(1),
  });
  void secondary;
}

/* ------------------------------------------------------------- reports */

async function loadReportPage() {
  setLayout({ kpis: true, charts: true, synthetic: true, analytic: true,
              globalPdf: true, insights: true });
  const requestId = ++pageRequestId;
  const params = new URLSearchParams();
  if (state.from) params.set("from", state.from);
  if (state.to) params.set("to", state.to);
  if (state.dim) params.set("dim", state.dim);
  if (state.asOf) params.set("as_of", state.asOf);
  params.set("attribution", state.attribution);
  skeletonKpis(6);
  skeletonTable($("synthetic-table"), 8);
  skeletonTable($("analytic-table"), 8);
  try {
    const payload = await fetchJSON(`/api/report/${state.page}?${params}`);
    if (requestId !== pageRequestId) return;
    renderReport(payload);
  } catch (err) {
    if (requestId !== pageRequestId) return;
    showNotice(`Could not load report "${state.page}": ${err.message}`,
      () => loadReportPage());
    renderError($("synthetic-table"), "Report unavailable.", () => loadReportPage());
    $("analytic-table").innerHTML = "";
    $("insights").innerHTML = "";
  }
}

function scopeNote() {
  if (!currentUser || currentUser.role === "ANALYST") return "";
  return ` · data scoped to your ${currentUser.role_label}`;
}

function renderReport(payload) {
  $("page-subtitle").textContent =
    `${payload.subtitle} · ${monthLabel(payload.period.from)} – ${monthLabel(payload.period.to)}`
    + (payload.comparison
      ? ` · compared with ${monthLabel(payload.comparison.from)} – ${monthLabel(payload.comparison.to)}`
      : "") + scopeNote();
  renderKpis($("kpis"), payload.kpis || []);
  renderInsights(payload.insights || []);
  renderCharts(payload.charts || []);
  renderDimSelect(payload.dims || [], payload.dim);
  if (payload.freshness && payload.freshness.loaded_at) {
    const stale = payload.freshness.stale ? " · stale data" : "";
    $("page-subtitle").textContent += ` · refreshed ${new Date(payload.freshness.loaded_at).toLocaleTimeString("en-IE")}${stale}`;
  }
  if (payload.reporting_context && payload.reporting_context.as_of) {
    $("page-subtitle").textContent +=
      ` · as of ${payload.reporting_context.as_of} · ${payload.reporting_context.attribution} structure`;
  }
  renderTableCard("synthetic", payload.synthetic, payload);
  if (payload.dims && payload.dims.length && payload.analytic &&
      payload.analytic.columns && payload.analytic.columns.length) {
    $("card-analytic").hidden = false;
    const drill = computeDrill(payload);
    renderTableCard("analytic", payload.analytic, payload, drill);
    attachDrillHandler(drill);
  } else {
    $("card-analytic").hidden = true;
  }
}

function computeDrill(payload) {
  if (!DRILLABLE_PAGES.has(payload.id)) return null;
  const columns = (payload.analytic || {}).columns || [];
  const firstKey = columns.length ? columns[0].key : null;
  const target = DRILL_TARGETS[firstKey];
  if (!target) return null;
  return { page: payload.id, target, codeIdx: 0, labelIdx: 1 };
}

function attachDrillHandler(drill) {
  const container = $("analytic-table");
  container._drill = drill;
  if (container._drillListener) return;
  container.addEventListener("click", (e) => {
    const tr = e.target.closest("tr.drillable");
    if (!tr || !container._drill) return;
    openDrill(container._drill, tr.dataset.code, tr.dataset.label);
  });
  container._drillListener = true;
}

function renderKpis(grid, kpis) {
  grid.innerHTML = "";
  for (const kpi of kpis) {
    const card = document.createElement("div");
    card.className = `kpi status-${kpi.status || "neutral"}`;
    const value = formatValue(kpi.value, kpi.fmt);
    const neg = typeof kpi.value === "number" && kpi.value < 0;
    const label = document.createElement("div");
    label.className = "kpi-label";
    label.textContent = kpi.label;
    const valueEl = document.createElement("div");
    valueEl.className = `kpi-value ${kpi.fmt === "pct" ? "pct" : ""} ${neg ? "neg" : ""}`;
    valueEl.textContent = formatKpiValue(kpi.value, kpi.fmt);
    valueEl.title = value;
    valueEl.setAttribute("aria-label", value);
    card.appendChild(label);
    card.appendChild(valueEl);
    if (kpi.delta !== null && kpi.delta !== undefined) {
      const delta = document.createElement("div");
      const improving = typeof kpi.delta === "number" && kpi.delta >= 0;
      delta.className = `kpi-delta ${improving ? "good" : "negative"}`;
      const arrow = document.createElement("span");
      arrow.className = "delta-arrow";
      arrow.setAttribute("aria-hidden", "true");
      arrow.textContent = improving ? "▲" : "▼";
      const deltaText = formatValue(kpi.delta, kpi.delta_fmt || kpi.fmt);
      const pctText = kpi.delta_pct === null || kpi.delta_pct === undefined
        ? "" : ` (${kpi.delta_pct >= 0 ? "+" : ""}${Number(kpi.delta_pct).toFixed(2)}%)`;
      const text = document.createElement("span");
      text.textContent = `${kpi.delta_label || "vs previous period"}: ${deltaText}${pctText}`;
      delta.appendChild(arrow);
      delta.appendChild(text);
      card.appendChild(delta);
    }
    if (kpi.target !== null && kpi.target !== undefined) {
      const target = document.createElement("div");
      target.className = "kpi-target";
      target.textContent = `Target: ${formatValue(kpi.target, kpi.target_fmt || kpi.fmt)}`;
      card.appendChild(target);
      if (typeof kpi.value === "number" && typeof kpi.target === "number" && kpi.target) {
        const ratio = Math.max(0, (kpi.value / kpi.target) * 100);
        const bar = document.createElement("div");
        bar.className = "kpi-bar";
        bar.setAttribute("role", "img");
        bar.setAttribute("aria-label", `${ratio.toFixed(1)}% of target`);
        bar.title = `${ratio.toFixed(1)}% of target`;
        const fill = document.createElement("span");
        fill.style.width = `${Math.min(ratio, 100).toFixed(1)}%`;
        bar.appendChild(fill);
        card.appendChild(bar);
      }
    }
    grid.appendChild(card);
  }
}

function renderInsights(insights) {
  const grid = $("insights");
  grid.innerHTML = "";
  if (!insights.length) {
    grid.hidden = true;
    return;
  }
  grid.hidden = false;
  for (const item of insights) {
    const card = document.createElement("article");
    card.className = `insight ${item.severity || "neutral"}`;
    const title = document.createElement("div");
    title.className = "insight-title";
    title.textContent = item.title;
    const detail = document.createElement("div");
    detail.className = "insight-detail";
    detail.textContent = item.detail;
    card.appendChild(title);
    card.appendChild(detail);
    if (item.action) {
      const action = document.createElement("div");
      action.className = "insight-action";
      action.textContent = item.action;
      card.appendChild(action);
    }
    grid.appendChild(card);
  }
}

function hasChartLib() {
  return typeof window.Chart !== "undefined";
}

function renderCharts(list) {
  for (const c of charts) c.destroy();
  charts.length = 0;
  const grid = $("charts");
  grid.innerHTML = "";
  if (!list.length) { grid.hidden = true; return; }
  grid.hidden = false;
  if (!hasChartLib()) {
    grid.innerHTML = `<div class="empty">Charts are unavailable — the Chart.js CDN failed to load. Tables below still work.</div>`;
    return;
  }
  for (const spec of list) {
    const card = document.createElement("div");
    card.className = "chart-card";
    const head = document.createElement("div");
    head.className = "chart-head";
    const h3 = document.createElement("h3");
    h3.textContent = spec.title;
    const actions = document.createElement("div");
    actions.className = "card-actions";
    head.appendChild(h3);
    head.appendChild(actions);
    const box = document.createElement("div");
    box.className = "chart-box";
    const canvas = document.createElement("canvas");
    canvas.setAttribute("role", "img");
    canvas.setAttribute("aria-label", spec.title || "Chart");
    box.appendChild(canvas);
    card.appendChild(head);
    card.appendChild(box);
    grid.appendChild(card);
    const chart = makeChart(canvas, spec);
    if (chart) {
      charts.push(chart);
      const base = `${state.page}_${spec.id}`;
      addButton(actions, "PNG", () => downloadChartPNG(chart, base));
      addButton(actions, "PDF", () => downloadChartPDF(chart, base));
    }
  }
}

/* ---------------------------------------------------- chart export (PNG/PDF) */

function addButton(container, text, onClick) {
  const b = document.createElement("button");
  b.type = "button";
  b.className = "btn small";
  b.textContent = text;
  b.addEventListener("click", onClick);
  container.appendChild(b);
}

function downloadChartPNG(chart, name) {
  if (!chart) {
    showToast("Chart export is unavailable — the Chart.js CDN failed to load.");
    return;
  }
  const a = document.createElement("a");
  a.href = chart.toBase64Image("image/png");
  a.download = `${name}.png`;
  a.click();
}

function pdfLib() {
  if (!window.jspdf || !window.jspdf.jsPDF) {
    showToast("PDF export needs the jsPDF library (CDN). PNG export still works.");
    return null;
  }
  return window.jspdf.jsPDF;
}

function addChartImageToPDF(pdf, chart, topOffset, center) {
  const img = chart.toBase64Image("image/png");
  const props = pdf.getImageProperties(img);
  const pageW = 297, pageH = 210; // A4 landscape, mm
  const maxW = pageW - 20;
  const maxH = pageH - topOffset - 14;
  let w = maxW;
  let h = (w * props.height) / props.width;
  if (h > maxH) {
    h = maxH;
    w = (h * props.width) / props.height;
  }
  const x = center ? (pageW - w) / 2 : 10;
  pdf.addImage(img, "PNG", x, topOffset, w, h);
}

function downloadChartPDF(chart, name) {
  if (!chart) {
    showToast("Chart export is unavailable — the Chart.js CDN failed to load.");
    return;
  }
  const jsPDF = pdfLib();
  if (!jsPDF) return;
  const pdf = new jsPDF({ orientation: "landscape", unit: "mm", format: "a4" });
  addChartImageToPDF(pdf, chart, 10, false);
  pdf.save(`${name}.pdf`);
}

function downloadAllChartsPDF() {
  const jsPDF = pdfLib();
  if (!jsPDF) return;
  if (!charts.length) return;
  const pdf = new jsPDF({ orientation: "landscape", unit: "mm", format: "a4" });
  const pageLabel = menuItem(state.page)?.label || state.page;
  charts.forEach((chart, i) => {
    if (i > 0) pdf.addPage();
    const canvas = chart.canvas;
    const card = canvas.closest(".chart-card");
    const title = card ? card.querySelector("h3").textContent : "Chart";
    pdf.setFontSize(12);
    pdf.text(`${pageLabel} — ${title}`, 10, 8);
    addChartImageToPDF(pdf, chart, 14, true);
  });
  pdf.save(`${state.page}_charts.pdf`);
}

function chartPalette() {
  return currentTheme() === "dark" ? PALETTE_DARK : PALETTE;
}

function hexToRgba(hex, alpha) {
  const raw = String(hex).replace("#", "");
  const full = raw.length === 3 ? raw.split("").map((c) => c + c).join("") : raw;
  const n = parseInt(full, 16);
  if (!Number.isFinite(n)) return hex;
  return `rgba(${(n >> 16) & 255}, ${(n >> 8) & 255}, ${n & 255}, ${alpha})`;
}

function areaFill(color) {
  return (context) => {
    const { ctx, chartArea } = context.chart;
    if (!chartArea) return hexToRgba(color, 0.18);
    const gradient = ctx.createLinearGradient(0, chartArea.top, 0, chartArea.bottom);
    gradient.addColorStop(0, hexToRgba(color, 0.30));
    gradient.addColorStop(1, hexToRgba(color, 0.01));
    return gradient;
  };
}

function formatChartValue(value) {
  const n = Number(value);
  if (!Number.isFinite(n)) return String(value ?? "");
  if (Math.abs(n) >= 1000) {
    return new Intl.NumberFormat(numberLocale, {
      notation: "compact", maximumFractionDigits: 1,
    }).format(n);
  }
  return Number.isInteger(n) ? fmtInt.format(n) : decimalFormatter(2).format(n);
}

// Draws a total in the middle of a doughnut (registered once, opt-in per chart).
let chartPluginsReady = false;
const centerTextPlugin = {
  id: "centerText",
  afterDraw(chart) {
    const cfg = (chart.options.plugins || {}).centerText;
    if (!cfg || !cfg.text || !chart.chartArea) return;
    const { ctx, chartArea } = chart;
    const x = (chartArea.left + chartArea.right) / 2;
    const y = (chartArea.top + chartArea.bottom) / 2;
    ctx.save();
    ctx.textAlign = "center";
    ctx.textBaseline = "middle";
    ctx.fillStyle = cssVar("--text", "#17252f");
    const size = Math.min(22, Math.max(14, chartArea.height * 0.14));
    ctx.font = `700 ${size}px ${cssVar("--font-sans", "sans-serif")}`;
    ctx.fillText(cfg.text, x, y - (cfg.sub ? 7 : 0));
    if (cfg.sub) {
      ctx.fillStyle = cssVar("--muted", "#61788a");
      ctx.font = `600 10px ${cssVar("--font-sans", "sans-serif")}`;
      ctx.fillText(cfg.sub, x, y + 13);
    }
    ctx.restore();
  },
};

function makeChart(canvas, spec) {
  if (!hasChartLib()) return null;
  if (!chartPluginsReady) {
    Chart.register(centerTextPlugin);
    chartPluginsReady = true;
  }
  const labels = spec.labels || [];
  const seriesList = spec.series || [];
  const palette = chartPalette();
  const colors = seriesList.map((_, i) => palette[i % palette.length]);
  const gridColor = cssVar("--chart-grid", "#e9eef3");
  const tickColor = cssVar("--chart-tick", "#77899a");
  const legendColor = cssVar("--chart-legend", "#61788a");
  const isDark = currentTheme() === "dark";
  let type = spec.type;
  const isHBar = type === "hbar";
  if (isHBar) type = "bar";

  let datasets;
  let centerText = null;
  if (type === "doughnut") {
    const data = seriesList[0] ? seriesList[0].data : [];
    const total = data.reduce((sum, v) => sum + (Number.isFinite(Number(v)) ? Number(v) : 0), 0);
    if (data.length) centerText = { text: formatChartValue(total), sub: "total" };
    datasets = [{
      data,
      backgroundColor: labels.map((_, i) => palette[i % palette.length]),
      hoverBackgroundColor: labels.map((_, i) => palette[i % palette.length]),
      borderWidth: 3,
      borderColor: cssVar("--chart-doughnut-border", "#ffffff"),
      hoverOffset: 6,
    }];
  } else {
    datasets = seriesList.map((s, i) => ({
      label: s.name,
      data: s.data,
      borderColor: colors[i],
      backgroundColor: type === "line" ? areaFill(colors[i]) : hexToRgba(colors[i], isDark ? 0.62 : 0.82),
      hoverBackgroundColor: colors[i],
      borderRadius: type === "bar" ? 5 : 0,
      borderSkipped: false,
      maxBarThickness: 36,
      borderWidth: type === "line" ? 2.4 : 1,
      fill: type === "line",
      tension: 0.32,
      pointRadius: type === "line" ? 2 : 0,
      pointHoverRadius: 5,
      pointBackgroundColor: colors[i],
      pointBorderColor: cssVar("--panel", "#ffffff"),
      pointBorderWidth: 1.5,
    }));
  }

  return new Chart(canvas, {
    type,
    data: { labels, datasets },
    options: {
      responsive: true,
      maintainAspectRatio: false,
      cutout: type === "doughnut" ? "68%" : undefined,
      animation: { duration: window.matchMedia("(prefers-reduced-motion: reduce)").matches ? 0 : 380 },
      indexAxis: isHBar ? "y" : "x",
      interaction: { mode: type === "doughnut" ? "nearest" : "index", intersect: false },
      plugins: {
        centerText,
        legend: {
          display: datasets.length > 1 || type === "doughnut",
          position: "bottom",
          labels: { boxWidth: 8, boxHeight: 8, usePointStyle: true, pointStyle: "circle",
                    padding: 16, color: legendColor, font: { size: 11 } },
        },
        tooltip: {
          backgroundColor: isDark ? "#04141b" : "#17252f",
          titleColor: "#ffffff",
          bodyColor: isDark ? "#dbe8ef" : "#d6e2ea",
          padding: 11,
          cornerRadius: 8,
          boxPadding: 4,
          usePointStyle: true,
          callbacks: {
            label: (ctx) => {
              const value = typeof ctx.parsed === "number"
                ? ctx.parsed : (ctx.parsed ? ctx.parsed.y : null);
              const prefix = ctx.dataset.label ? `${ctx.dataset.label}: ` : "";
              return `${prefix}${formatChartValue(value)}`;
            },
          },
        },
      },
      scales: type === "doughnut" ? {} : (isHBar ? {
        x: {
          beginAtZero: true,
          ticks: { font: { size: 10 }, color: tickColor, callback: compactChartNumber },
          grid: { color: gridColor, drawTicks: false },
          border: { display: false },
        },
        y: {
          type: "category",
          ticks: { autoSkip: false, font: { size: 10.5 }, color: tickColor },
          grid: { display: false },
          border: { display: false },
        },
      } : {
        x: {
          ticks: { maxRotation: 35, font: { size: 10.5 }, color: tickColor },
          grid: { display: false },
          border: { display: false },
        },
        y: {
          beginAtZero: true,
          border: { display: false },
          grid: { color: gridColor, drawTicks: false },
          ticks: { font: { size: 10.5 }, color: tickColor, callback: compactChartNumber },
        },
      }),
    },
  });
}

function compactChartNumber(v) {
  const n = Number(v);
  if (!Number.isFinite(n)) return v;
  return Math.abs(n) >= 1e6 ? `${(n / 1e6).toFixed(1)}M`
    : Math.abs(n) >= 1e3 ? `${(n / 1e3).toFixed(0)}k` : n;
}

function renderDimSelect(dims, current) {
  const label = $("dim-label");
  if (!dims.length) { label.hidden = true; return; }
  label.hidden = false;
  const sel = $("select-dim");
  sel.innerHTML = "";
  for (const d of dims) {
    const opt = document.createElement("option");
    opt.value = d.id;
    opt.textContent = d.label;
    sel.appendChild(opt);
  }
  sel.value = current || dims[0].id;
  sel.onchange = () => {
    state.dim = sel.value;
    syncUrl();
    loadReportPage();
  };
}

function renderTableCard(kind, tableDef, payload, drill) {
  const sub = $(`${kind}-sub`);
  const actions = $(`${kind}-actions`);
  const columns = tableDef.columns || [];
  const rows = tableDef.rows || [];
  const dim = kind === "analytic" ? payload.dim : null;
  const hint = drill ? " — click a row to drill down" : "";
  sub.textContent = (dim
    ? `${rows.length} rows · breakdown by ${menuItem(payload.id)?.label || payload.id} dimension`
    : `${rows.length} rows`) + hint;
  actions.innerHTML = "";
  // a table without columns is a placeholder (e.g. overview has no analytic) —
  // the backend rejects its export with 400, so don't offer the buttons
  if (!columns.length) return;
  const params = new URLSearchParams();
  if (state.from) params.set("from", state.from);
  if (state.to) params.set("to", state.to);
  if (dim) params.set("dim", dim);
  if (state.asOf) params.set("as_of", state.asOf);
  params.set("attribution", state.attribution);
  const exportHref = (layout) => {
    const query = new URLSearchParams(params);
    query.set("layout", layout);
    return `/api/export/${payload.id}/${kind}/xlsb?${query}`;
  };
  // Ordinary report tables have no Flat layout; hierarchy and product views
  // pass their own Flat state through flatAppendLayout.
  renderExportControl(actions, [
    {
      label: "XLSB",
      description: "Styled report — mirrors this table",
      href: exportHref("report"),
      title: "Export this table to XLSB with the report styling",
    },
    {
      label: "XLSB simple",
      description: "Plain filterable table",
      href: exportHref("simple"),
      title: "Export this table to XLSB as a plain filterable table",
    },
  ]);
  renderTable($(`${kind}-table`), columns, rows, `${payload.id}:${kind}`, drill);
}

function renderTable(container, columns, rows, tableId, drill) {
  container.innerHTML = "";
  container.tabIndex = 0;
  container.setAttribute("role", "region");
  container.setAttribute("aria-label", `${tableId.replace(/[:_]/g, " ")} scrollable table`);
  if (!columns.length || !rows.length) {
    container.innerHTML = `<div class="empty">No data for the selected period.</div>`;
    return;
  }
  const sort = sortState[tableId] || { col: -1, dir: 1 };

  const sorted = [...rows];
  if (sort.col >= 0 && sort.col < columns.length) {
    const col = columns[sort.col];
    const numeric = col.fmt !== "str";
    sorted.sort((a, b) => {
      const va = a[sort.col], vb = b[sort.col];
      if (va === null || va === undefined) return 1;
      if (vb === null || vb === undefined) return -1;
      if (numeric) return (va - vb) * sort.dir;
      return String(va).localeCompare(String(vb)) * sort.dir;
    });
  }

  const table = document.createElement("table");
  table.className = "grid";
  table.setAttribute("aria-label", tableId.replace(/[:_]/g, " "));
  const thead = document.createElement("thead");
  const trh = document.createElement("tr");
  columns.forEach((c, i) => {
    const th = document.createElement("th");
    th.scope = "col";
    th.className = c.fmt === "str" ? "" : "num";
    th.tabIndex = 0;
    th.dataset.col = String(i);
    const isSorted = sort.col === i;
    th.setAttribute("aria-sort", isSorted ? (sort.dir === 1 ? "ascending" : "descending") : "none");
    const arrow = isSorted ? (sort.dir === 1 ? " ▲" : " ▼") : "";
    const labelEl = document.createElement("span");
    labelEl.textContent = c.label;
    th.appendChild(labelEl);
    const arrowEl = document.createElement("span");
    arrowEl.className = "arrow";
    arrowEl.setAttribute("aria-hidden", "true");
    arrowEl.textContent = arrow;
    th.appendChild(arrowEl);
    const toggleSort = () => {
      const prev = sortState[tableId] || { col: -1, dir: 1 };
      sortState[tableId] = { col: i, dir: prev.col === i ? -prev.dir : 1 };
      renderTable(container, columns, rows, tableId, drill);
    };
    th.addEventListener("click", toggleSort);
    th.addEventListener("keydown", (e) => {
      if (e.key === "Enter" || e.key === " ") {
        e.preventDefault();
        toggleSort();
      }
    });
    trh.appendChild(th);
  });
  thead.appendChild(trh);
  table.appendChild(thead);

  const tbody = document.createElement("tbody");
  sorted.forEach((row, rowIndex) => {
    const tr = document.createElement("tr");
    tr.dataset.row = String(rowIndex);
    if (drill) {
      tr.className = "drillable";
      tr.title = `Show ${DRILL_LABELS[drill.target] || "details"} for ${row[drill.labelIdx]}`;
      tr.dataset.code = row[drill.codeIdx];
      tr.dataset.label = row[drill.labelIdx];
    }
    row.forEach((v, i) => {
      const td = document.createElement("td");
      const numeric = columns[i].fmt !== "str";
      td.className = numeric ? "num" : "";
      if (numeric && typeof v === "number" && v < 0) td.className += " neg";
      td.textContent = formatValue(v, columns[i].fmt);
      td.dataset.row = String(rowIndex);
      td.dataset.col = String(i);
      td.dataset.fmt = columns[i].fmt || "str";
      td.dataset.copy = v === null || v === undefined ? "" : String(v);
      tr.appendChild(td);
    });
    tbody.appendChild(tr);
  });
  table.appendChild(tbody);
  container.appendChild(table);
  wireSimpleTable(table, { columns });
}

/* -------------------------------------------------------------- drill-down */

async function openDrill(drill, code, label) {
  drillState.open = true;
  drillState.page = drill.page;
  drillState.target = drill.target;
  drillState.key = code;
  drillState.label = label;
  const pageId = pageRequestId;
  const requestId = ++drillRequestId;
  const params = new URLSearchParams({ key: code });
  if (state.from) params.set("from", state.from);
  if (state.to) params.set("to", state.to);
  if (state.asOf) params.set("as_of", state.asOf);
  params.set("attribution", state.attribution);
  try {
    const payload = await fetchJSON(`/api/drill/${drill.page}/${drill.target}?${params}`);
    if (requestId !== drillRequestId || pageId !== pageRequestId) return;
    renderDrill(payload);
  } catch (err) {
    if (requestId !== drillRequestId || pageId !== pageRequestId) return;
    showToast(`Drill-down failed: ${err.message}`);
    closeDrill();
  }
}

function renderDrill(payload) {
  const pageLabel = menuItem(payload.report_id)?.label || payload.report_id;
  $("drill-title").textContent = `${DRILL_LABELS[payload.target]} — ${payload.key}`;
  const drillSub = $("drill-sub");
  drillSub.textContent = "";
  const crumb = document.createElement("span");
  crumb.className = "drill-breadcrumb";
  crumb.textContent = `${pageLabel} → ${payload.key}`;
  drillSub.appendChild(crumb);
  let rest = ` · ${payload.rows.length} rows · ${monthLabel(payload.period.from)} – ${monthLabel(payload.period.to)}`;
  if (payload.reporting_context?.as_of) {
    rest += ` · as of ${payload.reporting_context.as_of} · ${payload.reporting_context.attribution} structure`;
  }
  drillSub.appendChild(document.createTextNode(rest));
  const actions = $("drill-actions");
  const params = new URLSearchParams({
    key: drillState.key, fmt: "xlsb", attribution: state.attribution,
  });
  if (state.from) params.set("from", state.from);
  if (state.to) params.set("to", state.to);
  if (state.asOf) params.set("as_of", state.asOf);
  const exportHref = (layout) => {
    const query = new URLSearchParams(params);
    query.set("layout", layout);
    return `/api/drill/${drillState.page}/${drillState.target}?${query}`;
  };
  renderExportControl(actions, [
    {
      label: "XLSB",
      description: "Styled report — mirrors this drill",
      href: exportHref("report"),
      title: "Export this drill to XLSB with the report styling",
    },
    {
      label: "XLSB simple",
      description: "Plain filterable table",
      href: exportHref("simple"),
      title: "Export this drill to XLSB as a plain filterable table",
    },
  ]);
  renderTable($("drill-table"), payload.columns, payload.rows, "drill");
  const card = $("card-drill");
  card.hidden = false;
  const reduceMotion = window.matchMedia("(prefers-reduced-motion: reduce)").matches;
  card.scrollIntoView({ behavior: reduceMotion ? "auto" : "smooth", block: "nearest" });
}

function closeDrill() {
  drillState.open = false;
  $("card-drill").hidden = true;
  $("drill-table").innerHTML = "";
}

/* --------------------------------------------- point-in-time MIS pages */

function temporalParams(extra) {
  return new URLSearchParams({
    as_of: state.asOf || "",
    attribution: state.attribution,
    ...(extra || {}),
  });
}

function contextText(context) {
  const stateText = context.complete ? "reconciled" : "incomplete";
  const attribution = context.attribution
    ? ` · ${context.attribution} structure` : "";
  return `As of ${context.as_of} · data through ${context.data_through}`
    + `${attribution} · load ${context.load_id} · ${stateText}`;
}

function monthsThroughAsOf() {
  const snapshotMonth = state.asOf ? state.asOf.slice(0, 7) : null;
  return ALL_MONTHS.filter((ym) => !snapshotMonth || ym <= snapshotMonth);
}

async function loadPerformancePage(dim = "branch") {
  setLayout({ kpis: true, charts: true, custom: true, fromTo: false });
  const requestId = ++pageRequestId;
  const page = $("custom-page");
  page.innerHTML = `<div class="person-picker card">
    <label>Breakdown <select id="performance-dim">
      <option value="region">Region</option><option value="branch">Branch</option>
      <option value="advisor">Advisor</option></select></label>
  </div><section id="comparison-grid" class="comparison-grid"></section>
  <section class="card"><div class="card-head"><div><h2>Point-in-time breakdown</h2>
    <div class="card-sub">MTD actual and business-day paced plan</div></div></div>
    <div id="performance-table" class="table-wrap"></div></section>`;
  $("performance-dim").value = dim;
  $("performance-dim").onchange = () => loadPerformancePage($("performance-dim").value);
  skeletonKpis(6);
  skeletonTable($("performance-table"), 8);
  try {
    const payload = await fetchJSON(`/api/performance?${temporalParams({ dim })}`);
    if (requestId !== pageRequestId) return;
    $("page-subtitle").textContent = contextText(payload.reporting_context) + scopeNote();
    renderKpis($("kpis"), payload.kpis || []);
    renderCharts(payload.charts || []);
    const comparisons = $("comparison-grid");
    comparisons.innerHTML = "";
    for (const code of ["DTD", "MTD", "MoM", "YTD", "YoY"]) {
      const value = payload.comparisons[code];
      if (!value) continue;
      const card = document.createElement("article");
      card.className = "comparison-card card";
      const delta = value.delta_pct === null ? "—"
        : `${value.delta_pct >= 0 ? "+" : ""}${formatPercent(value.delta_pct, 2)}`;
      const codeEl = document.createElement("div");
      codeEl.className = "comparison-code";
      codeEl.textContent = code;
      const valueEl = document.createElement("div");
      valueEl.className = "comparison-value";
      valueEl.textContent = formatValue(value.current, "eur");
      const deltaEl = document.createElement("div");
      deltaEl.className = `comparison-delta ${value.delta_pct >= 0 ? "good" : "negative"}`;
      deltaEl.textContent = delta;
      const refEl = document.createElement("div");
      refEl.className = "card-sub";
      refEl.textContent = `vs ${value.reference_period.from} – ${value.reference_period.to}`;
      card.append(codeEl, valueEl, deltaEl, refEl);
      card.title = value.label;
      comparisons.appendChild(card);
    }
    renderTable($("performance-table"), payload.columns, payload.rows, `performance:${dim}`);
  } catch (err) {
    if (requestId !== pageRequestId) return;
    showNotice(`Could not load point-in-time performance: ${err.message}`,
      () => loadPerformancePage(dim));
  }
}

/* --------------------------------------------- hierarchy drill (BI style) */

const DRILL_LEVEL_NAMES = { region: "Region", branch: "Branch", advisor: "Advisor" };
const DRILL_STATUS_LABELS = {
  good: "On plan", warning: "Watch", critical: "Below plan", neutral: "—",
};
// The gauge is a UI-only column: it reuses the attainment value so the API
// and the workbooks keep their existing shape.
const DRILL_EXTRA_COLUMNS = [{
  key: "progress", label: "Progress", fmt: "progress",
  description: "Plan completion as a battery gauge: Booked ÷ Plan. The " +
    "number is the same attainment percentage; the gauge is an alternative " +
    "to the status colour and works without colour vision.",
}];
const drillSelection = { anchor: null, focus: null, dragging: false, dragged: false };
// Every dense grid shares the same mechanics (selection, keyboard, Flat edge
// jumps). The drill grid supplies only its rendering-specific callbacks.
const drillGrid = new GridSelectionController({
  state: drillSelection,
  max: () => drillMaxCell(),
  cellAt: (row, col) => drillCell(row, col),
  apply: () => applyDrillSelection(),
  copy: () => copyDrillSelection(true),
  focusTable: () => drillTableElement()?.focus({ preventScroll: true }),
  focusSearch: () => {
    const input = $("drill-search");
    input?.focus();
    input?.select();
  },
  ensureVisible: (row, col) => ensureDrillCellVisible(row, col),
  isFlat: () => drillTreeState.density === "flat",
  openMenu: (x, y) => openDrillMenu(x, y),
  onCellContext: (row, col) => setDrillFilterContext(row, col),
  beforeMenu: () => hideDrillTip(),
});
// Shared Flat column tools: reorder by dragging the header grip, filter by
// clicking the funnel. State lives on the drill tree so it survives re-renders.
const drillFlatColumns = new FlatColumnTools({
  getColumns: () => drillColumns(),
  getOrder: () => drillTreeState.flatColumnOrder,
  setOrder: (order) => { drillTreeState.flatColumnOrder = order; },
  getFilters: () => drillTreeState.flatColumnFilters,
  setFilters: (filters) => { drillTreeState.flatColumnFilters = filters; },
  getSort: () => drillTreeState.sort,
  getSorts: () => drillTreeState.flatSorts || [drillTreeState.sort],
  setSorts: (sorts) => {
    drillTreeState.flatSorts = sorts;
    drillTreeState.sort = sorts[0] || { key: "amount", dir: -1 };
  },
  getHidden: () => drillTreeState.flatHiddenColumns,
  getWidth: (key) => drillTreeState.flatColumnWidths[key],
  onResize: (column, width) => {
    drillTreeState.flatColumnWidths[column.key] = width;
  },
  onAutofit: (column) => drillFlatColumns.autofit(column),
  onResetWidth: (column) => {
    delete drillTreeState.flatColumnWidths[column.key];
    drillFlatPrefs.markDirty();
    renderDrillTable();
  },
  onHide: (column) => {
    drillTreeState.flatHiddenColumns = [
      ...drillTreeState.flatHiddenColumns, column.key];
    drillFlatPrefs.markDirty();
    // renderDrillTable() repaints the chip bar as part of the Flat sheet.
    renderDrillTable();
  },
  onShowHidden: () => {
    drillTreeState.flatHiddenColumns = [];
    drillFlatPrefs.markDirty();
    renderDrillTable();
  },
  onSort: (column, dir) => drillFlatColumns.applySort(column, dir),
  onFreezeCount: (column) => {
    const keys = drillDisplayKeys();
    drillTreeState.flatFreezeCount = Math.max(
      0, keys.indexOf(column.key) + 1);
    drillTreeState.flatFreezeColumns = drillTreeState.flatFreezeCount > 0;
    drillFlatPrefs.markDirty();
    renderDrillTable();
  },
  // The header drag grip is only meaningful for the identity prefix; the
  // count decides which ones stay pinned. This deliberately does not call
  // ordered() (which itself asks isLocked) to avoid a recursion.
  isLocked: (column) => drillDisplayKeys()
    .slice(0, drillTreeState.flatFreezeCount || 0)
    .includes(String(column.key)),
  isFreezeLocked: () => false,
  isHideLocked: (column) => drillDisplayColumns().length <= 1
    && drillDisplayColumns()[0]?.key === column.key,
  getHeaderElement: (key) => document.querySelector(
    `#dgrid table.is-flat thead th[data-column-key="${key}"]`),
  // The value list must see the unfiltered leaf snapshot, not the rows left
  // by the previous filter, or values could never be re-enabled.
  getRows: () => drillFlatSourceRows,
  // The Progress gauge has no `cells.progress`; it paints `attainment`.
  valueFor: (row, column) => (column.key === "progress"
    ? row.cells?.attainment : undefined),
  format: (value, fmt) => formatDrillValue(value, fmt),
  onChange: () => {
    drillFlatPrefs.markDirty();
    renderDrillExport();
  },
  reRender: () => renderDrillTable(),
});
const drillFlatPrefs = new FlatPreferences({
  report: "hierarchy_drill",
  getState: () => ({
    column_order: drillTreeState.flatColumnOrder,
    filters: drillTreeState.flatColumnFilters,
    sort: drillTreeState.sort,
    sorts: drillTreeState.flatSorts,
    column_widths: drillTreeState.flatColumnWidths,
    hidden_columns: drillTreeState.flatHiddenColumns,
    search: drillTreeState.query,
    freeze_columns: drillTreeState.flatFreezeColumns,
    freeze_count: drillTreeState.flatFreezeCount,
    panel: drillTreeState.flatPanel,
  }),
  setFreeze: (count, legacy) => {
    drillTreeState.flatFreezeCount = Math.max(0, Number(count) || 0);
    drillTreeState.flatFreezeColumns = legacy !== false
      && drillTreeState.flatFreezeCount > 0;
  },
  applyState: (layout) => {
    drillTreeState.flatColumnOrder = [...layout.column_order];
    drillTreeState.flatColumnFilters = { ...layout.filters };
    drillTreeState.flatColumnWidths = { ...(layout.column_widths || {}) };
    drillTreeState.flatHiddenColumns = [...(layout.hidden_columns || [])];
    drillTreeState.flatFreezeColumns = layout.freeze_columns !== false;
    drillTreeState.flatFreezeCount = Number.isInteger(layout.freeze_count)
      ? layout.freeze_count : (layout.freeze_columns !== false ? 2 : 0);
    drillTreeState.flatSorts = layout.sorts?.length
      ? layout.sorts.map((entry) => ({ ...entry }))
      : (layout.sort ? [{ ...layout.sort }] : []);
    drillTreeState.sort = drillTreeState.flatSorts[0]
      || { key: "amount", dir: -1 };
    if (layout.panelExplicit && typeof layout.panel === "boolean") {
      drillTreeState.flatPanel = layout.panel;
      setFlatPanelPreference(layout.panel, "hierarchy_drill");
    }
    if (drillTreeState.children.get("root")) renderDrillTable();
    renderDrillExport();
  },
  // Search text is part of a saved layout; applying it must also repaint the
  // input, but it must not re-trigger the debounced query.
  applySearch: (text) => {
    drillTreeState.query = String(text || "");
    const search = $("drill-search");
    if (search) search.value = drillTreeState.query;
    if (drillTreeState.children.get("root")) renderDrillTable();
  },
  reRender: () => renderDrillTable(),
});
let drillTipElement = null;
let drillMenuWired = false;
let drillDocWired = false;

// Dense management-report numbers: no currency symbol in every cell, no
// unnecessary decimals, tabular alignment handled by the stylesheet.
function formatDrillValue(value, fmt) {
  if (value === null || value === undefined) return "—";
  switch (fmt) {
    case "eur": return drillInteger.format(value);
    case "int": return drillInteger.format(value);
    case "pct": return formatPercent(value, 1);
    case "dec": return decimalFormatter(1).format(Number(value));
    // The Progress gauge prints the same one-decimal attainment number.
    case "progress": return formatPercent(value, 1);
    // The grid paints status as a pill; every other surface (value list,
    // filter chip, panel, copy) uses the same human label, never the key.
    case "status": return DRILL_STATUS_LABELS[value] ?? String(value);
    default: return String(value);
  }
}

// EUR headers carry the currency once instead of repeating it in every cell.
function drillColumnHeader(column) {
  const label = String(column?.label ?? "");
  if (column?.custom && column.fmt === "tys" && !/tys/i.test(label)) {
    return `${label} (tys)`;
  }
  if (column?.fmt === "eur" && !label.includes("€")) return `${label} (€)`;
  return label;
}

/* ------------------------------------------ custom columns (browser only) */

// These columns never reach the API: the formula is evaluated against the
// cells already on the page, so calculations stay instant and the server
// contract is untouched. Clipboard copy includes them; XLSB exports cannot.
const DRILL_CUSTOM_LIMIT = 8;
const DRILL_CUSTOM_FORMATS = new Set(["num", "pct", "eur", "int", "tys"]);
const drillFormulaCache = new Map();
const drillColumnRefsCache = new WeakMap();

function drillCustomId() {
  return `custom_${Date.now().toString(36)}_${Math.random().toString(36).slice(2, 6)}`;
}

function drillCustomColumnSpecs() {
  return drillTreeState.customColumns.map((column) => ({
    ...column, key: column.id, custom: true,
  }));
}

function drillNumericRefs(root) {
  if (!root) return new Map();
  const cached = drillColumnRefsCache.get(root);
  if (cached) return cached;
  const refs = new Map();
  const register = (alias, key) => {
    const name = String(alias ?? "").trim().toLowerCase();
    if (name) refs.set(name, key);
  };
  for (const column of [...(root.columns || []), ...DRILL_EXTRA_COLUMNS]) {
    if (!["eur", "int", "pct", "dec"].includes(column.fmt)) continue;
    register(column.label, column.key);
    register(column.key, column.key);
    if (column.fmt === "eur") {
      register(`${column.label} (€)`, column.key);
      register(`${column.label} (EUR)`, column.key);
    }
  }
  // The Progress gauge repeats attainment, so either name is a valid input.
  register("progress", "attainment");
  drillColumnRefsCache.set(root, refs);
  return refs;
}

function tokenizeDrillFormula(source) {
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

function evaluateDrillNode(node, resolve) {
  if (node.type === "number") return node.value;
  if (node.type === "ref") {
    const value = resolve(node.value);
    return typeof value === "number" && Number.isFinite(value) ? value : null;
  }
  if (node.type === "unary") {
    const value = evaluateDrillNode(node.value, resolve);
    return value === null ? null : (node.op === "-" ? -value : value);
  }
  const left = evaluateDrillNode(node.left, resolve);
  const right = evaluateDrillNode(node.right, resolve);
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
function compileDrillFormula(source) {
  const tokens = tokenizeDrillFormula(source);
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
  const evaluate = (resolve) => evaluateDrillNode(ast, resolve);
  evaluate.refs = [...refs];
  return evaluate;
}

function drillFormulaFunction(source) {
  const formula = String(source ?? "").trim();
  if (!formula) return null;
  if (drillFormulaCache.has(formula)) return drillFormulaCache.get(formula);
  let compiled = null;
  try { compiled = compileDrillFormula(formula); } catch { compiled = null; }
  drillFormulaCache.set(formula, compiled);
  return compiled;
}

function drillFormulaLookup(cells, root) {
  const refs = drillNumericRefs(root);
  return (name) => {
    const key = refs.get(String(name ?? "").trim().toLowerCase());
    if (!key || !cells) return null;
    const value = cells[key];
    return typeof value === "number" && Number.isFinite(value) ? value : null;
  };
}

function drillCustomValue(column, cells) {
  const compiled = drillFormulaFunction(column.formula);
  if (!compiled) return null;
  try {
    return compiled(drillFormulaLookup(cells, drillTreeState.children.get("root")));
  } catch {
    return null;
  }
}

function drillCustomDecimals(column) {
  const value = Number(column?.decimals);
  return Number.isInteger(value) ? Math.max(0, Math.min(4, value)) : 2;
}

function formatDrillCustomValue(value, column) {
  if (value === null || value === undefined || !Number.isFinite(value)) return "—";
  if (column.fmt === "int") return drillInteger.format(Math.round(value));
  const scaled = column.fmt === "tys" ? value / 1000 : value;
  const decimals = drillCustomDecimals(column);
  if (!drillDecimalFormatters.has(decimals)) {
    drillDecimalFormatters.set(decimals, new Intl.NumberFormat(numberLocale, {
      minimumFractionDigits: decimals, maximumFractionDigits: decimals,
    }));
  }
  const text = drillDecimalFormatters.get(decimals).format(scaled);
  return column.fmt === "pct" ? `${text}%` : text;
}

function normalizeDrillCustomColumns(value) {
  if (!Array.isArray(value)) return [];
  const columns = [];
  const labels = new Set();
  const ids = new Set();
  for (const item of value) {
    if (!item || typeof item !== "object") continue;
    const label = String(item.label ?? "").trim().slice(0, 42);
    const formula = String(item.formula ?? "").trim().slice(0, 200);
    if (!label || !formula || labels.has(label.toLowerCase())) continue;
    if (!drillFormulaFunction(formula)) continue;
    const fmt = DRILL_CUSTOM_FORMATS.has(item.fmt) ? item.fmt : "num";
    const decimals = Number(item.decimals);
    let id = typeof item.id === "string" && /^custom_[A-Za-z0-9_]+$/.test(item.id)
      ? item.id : drillCustomId();
    while (ids.has(id)) id = drillCustomId();
    columns.push({
      id, label, formula, fmt,
      decimals: Number.isInteger(decimals) ? Math.max(0, Math.min(4, decimals)) : 2,
    });
    labels.add(label.toLowerCase());
    ids.add(id);
    if (columns.length >= DRILL_CUSTOM_LIMIT) break;
  }
  return columns;
}


function drillTreeParams(level, parent) {
  const params = new URLSearchParams();
  params.set("level", level);
  if (parent) params.set("parent", parent);
  if (state.from) params.set("from", state.from);
  if (state.to) params.set("to", state.to);
  if (state.asOf) params.set("as_of", state.asOf);
  params.set("attribution", state.attribution);
  return params;
}

function drillFlatParams() {
  const params = new URLSearchParams();
  if (state.from) params.set("from", state.from);
  if (state.to) params.set("to", state.to);
  if (state.asOf) params.set("as_of", state.asOf);
  params.set("attribution", state.attribution);
  return params;
}

function drillNodeKey(level, code) {
  return `${level}:${code}`;
}

function drillExportItems() {
  return [
    {
      label: "XLSB",
      description: "Styled report — mirrors this grid",
      href: hierarchyExportUrl("xlsb", "report"),
      title: "Export the full hierarchy to XLSB in the styled report layout",
    },
    {
      label: "XLSB simple",
      description: "Plain filterable table",
      href: hierarchyExportUrl("xlsb", "simple"),
      title: "Export the full hierarchy to XLSB as a plain filterable table",
    },
  ];
}

function renderDrillExport() {
  flatRefreshExport($("dgrid-export"), () => drillExportItems());
}

function hierarchyExportUrl(fmt, layout) {
  const params = new URLSearchParams();
  if (state.from) params.set("from", state.from);
  if (state.to) params.set("to", state.to);
  if (state.asOf) params.set("as_of", state.asOf);
  params.set("attribution", state.attribution);
  params.set("layout", layout);
  if (layout === "report" && drillTreeState.density === "flat") {
    flatAppendLayout(params, {
      column_order: drillTreeState.flatColumnOrder,
      filters: drillTreeState.flatColumnFilters,
      sort: drillTreeState.sort,
      sorts: drillTreeState.flatSorts,
      column_widths: drillTreeState.flatColumnWidths,
      hidden_columns: drillTreeState.flatHiddenColumns,
      freeze_columns: drillTreeState.flatFreezeColumns,
      freeze_count: drillTreeState.flatFreezeCount,
      search: drillTreeState.query,
    });
  }
  return `/api/hierarchy-drill/export/${fmt}?${params}`;
}

function syncDrillDensityButtons() {
  document.querySelectorAll(".density-option").forEach((button) => {
    const active = button.dataset.density === drillTreeState.density;
    button.classList.toggle("is-active", active);
    button.setAttribute("aria-pressed", String(active));
  });
  // Flat has no group rows, so expand/collapse have no meaning there. Hide
  // them in Flat; the layout picker and Panel/Table take their place.
  const flat = drillTreeState.density === "flat";
  drillFlatPrefs.setVisible(flat);
  const panel = $("drill-panel");
  if (panel) {
    panel.hidden = !flat;
    panel.textContent = drillTreeState.flatPanel ? "Table" : "Panel";
    panel.setAttribute("aria-pressed", String(drillTreeState.flatPanel));
    panel.title = drillTreeState.flatPanel
      ? "Show the Excel-style table again"
      : "Browse the filtered rows one at a time in a panel";
  }
  const expand = $("drill-expand");
  const collapse = $("drill-collapse");
  // Flat has no group rows, so Expand/Collapse have no meaning. Hide them
  // instead of leaving dead disabled buttons in the dense Extra-flat toolbar;
  // Panel/Table and the layout picker move into their place.
  if (expand) {
    expand.hidden = flat;
    expand.disabled = drillTreeState.expanding;
    expand.textContent = drillTreeState.expanding ? "Expanding…" : "Expand all";
    expand.title = "";
  }
  if (collapse) {
    collapse.hidden = flat;
    collapse.disabled = false;
    collapse.title = "";
  }
}

function cancelDrillExpansion() {
  drillTreeState.expandRun += 1;
  drillTreeState.expanding = false;
  if (drillTreeState.expandController) {
    drillTreeState.expandController.abort();
    drillTreeState.expandController = null;
  }
  syncDrillDensityButtons();
}

function toggleDrillPanel() {
  if (drillTreeState.density !== "flat") return;
  drillTreeState.flatPanel = !drillTreeState.flatPanel;
  setFlatPanelPreference(drillTreeState.flatPanel, "hierarchy_drill");
  syncDrillDensityButtons();
  renderDrillTable();
  renderDrillExport();
  // Panel mode is part of the saved layout.
  drillFlatPrefs.markDirty();
}

function setDrillDensity(density) {
  const wasFlat = drillTreeState.density === "flat";
  const next = ["comfortable", "flat"].includes(density) ? density : "compact";
  if (next === "flat" && drillTreeState.expanding) {
    // Leaving the grouped table cancels a running Expand all instead of
    // letting its pending batches repaint over the Flat sheet.
    cancelDrillExpansion();
  }
  drillTreeState.density = next;
  syncDrillDensityButtons();
  syncDrillAutoExpand(drillTreeState.children.get("root"));
  persistUiState();
  renderDrillTable();
  if (drillTreeState.density === "flat") {
    void loadDrillFlatLeaves();
  } else if (wasFlat && drillTreeState.query.trim().length >= 2) {
    // Flat search can match ancestor names that are not loaded in the lazy
    // tree; expand once so the same query has something to filter.
    void expandDrillAll();
  }
}

/* ------------------------------------------ custom column form (UI only) */

function populateDrillColumnInsert() {
  const select = $("dcf-insert");
  if (!select) return;
  const options = ['<option value="">Choose…</option>'];
  for (const choice of drillFormulaColumnChoices()) {
    options.push(`<option value="${escAttr(choice.label)}">${escAttr(choice.label)}</option>`);
  }
  select.innerHTML = options.join("");
}

function insertDrillColumnRef(name) {
  const input = $("dcf-formula");
  if (!input || !name) return;
  const start = input.selectionStart ?? input.value.length;
  const end = input.selectionEnd ?? start;
  const token = `[${name}]`;
  input.value = input.value.slice(0, start) + token + input.value.slice(end);
  input.focus();
  input.setSelectionRange(start + token.length, start + token.length);
  hideDrillSuggest();
  updateDrillColumnPreview();
}

/* Type "[" in the formula box and the numeric columns become a picker. */

let drillSuggestState = {
  open: false, items: [], index: 0, query: "", start: 0, end: 0,
};

function drillFormulaColumnChoices() {
  const root = drillTreeState.children.get("root");
  const seen = new Set();
  const choices = [];
  const source = [
    ...(root?.columns || []),
    ...DRILL_EXTRA_COLUMNS,
  ];
  for (const column of source) {
    if (!["eur", "int", "pct", "dec"].includes(column.fmt)) continue;
    if (seen.has(column.label.toLowerCase())) continue;
    seen.add(column.label.toLowerCase());
    choices.push({ label: column.label, key: column.key });
  }
  if (!seen.has("progress")) choices.push({ label: "Progress", key: "progress" });
  return choices;
}

function drillFormulaSuggestContext() {
  const input = $("dcf-formula");
  if (!input || $("drill-column-form")?.hidden) return null;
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

function hideDrillSuggest() {
  const box = $("dcf-suggest");
  if (box) {
    box.hidden = true;
    box.innerHTML = "";
  }
  drillSuggestState = {
    open: false, items: [], index: 0, query: "", start: 0, end: 0,
  };
}

function updateDrillSuggest() {
  const box = $("dcf-suggest");
  if (!box) return;
  const context = drillFormulaSuggestContext();
  if (!context) {
    hideDrillSuggest();
    return;
  }
  const query = context.query.toLowerCase();
  const items = drillFormulaColumnChoices().filter((choice) => !query
    || choice.label.toLowerCase().includes(query)
    || choice.key.toLowerCase().includes(query));
  const sameQuery = drillSuggestState.open
    && drillSuggestState.query === query;
  const index = sameQuery
    ? Math.min(drillSuggestState.index, Math.max(0, items.length - 1)) : 0;
  drillSuggestState = {
    open: true, items, index, query,
    start: context.start, end: context.end,
  };
  box.innerHTML = "";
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
      applyDrillSuggest(itemIndex);
    });
    box.appendChild(button);
  });
  box.hidden = false;
}

function moveDrillSuggest(delta) {
  const box = $("dcf-suggest");
  if (!box || box.hidden || !drillSuggestState.items.length) return;
  const count = drillSuggestState.items.length;
  drillSuggestState.index = (drillSuggestState.index + delta + count) % count;
  const items = [...box.querySelectorAll(".dcf-suggest-item")];
  items.forEach((item, index) => {
    const active = index === drillSuggestState.index;
    item.classList.toggle("is-active", active);
    item.setAttribute("aria-selected", String(active));
  });
  items[drillSuggestState.index]?.scrollIntoView({ block: "nearest" });
}

function applyDrillSuggest(index) {
  const item = drillSuggestState.items[index];
  const input = $("dcf-formula");
  if (!item || !input) return;
  const before = input.value.slice(0, drillSuggestState.start);
  const after = input.value.slice(drillSuggestState.end);
  const token = `[${item.label}]`;
  input.value = before + token + after;
  const caret = before.length + token.length;
  input.focus();
  input.setSelectionRange(caret, caret);
  hideDrillSuggest();
  updateDrillColumnPreview();
}

function handleDrillFormulaKeydown(event) {
  const box = $("dcf-suggest");
  const open = Boolean(box && !box.hidden && drillSuggestState.open);
  if (!open) return;
  if (event.key === "ArrowDown" || event.key === "ArrowUp") {
    event.preventDefault();
    moveDrillSuggest(event.key === "ArrowDown" ? 1 : -1);
  } else if (event.key === "Enter" || event.key === "Tab") {
    if (!drillSuggestState.items.length) return;
    event.preventDefault();
    event.stopPropagation();
    applyDrillSuggest(drillSuggestState.index);
  } else if (event.key === "Escape") {
    event.preventDefault();
    event.stopPropagation();
    hideDrillSuggest();
  }
}


function updateDrillColumnPreview() {
  const formulaInput = $("dcf-formula");
  const preview = $("dcf-preview");
  if (!formulaInput || !preview) return;
  preview.classList.remove("is-invalid");
  const formula = formulaInput.value.trim();
  if (!formula) { preview.textContent = ""; return; }
  const compiled = drillFormulaFunction(formula);
  if (!compiled) {
    preview.textContent = "Formula is not complete yet.";
    preview.classList.add("is-invalid");
    return;
  }
  const root = drillTreeState.children.get("root");
  if (!root) { preview.textContent = "Load the hierarchy to preview."; return; }
  const refs = drillNumericRefs(root);
  const unknown = (compiled.refs || [])
    .filter((name) => !refs.has(name.trim().toLowerCase()));
  if (unknown.length) {
    preview.textContent = `Unknown column: ${unknown.join(", ")}`;
    preview.classList.add("is-invalid");
    return;
  }
  const first = root.rows?.[0] || root.total;
  const cells = first?.cells || root.total?.cells;
  if (!cells) { preview.textContent = ""; return; }
  const sample = {
    fmt: $("dcf-fmt")?.value || "num",
    decimals: Number($("dcf-decimals")?.value ?? 2),
  };
  const value = compiled(drillFormulaLookup(cells, root));
  preview.textContent = `Preview · ${first.name || "Total"}: `
    + formatDrillCustomValue(value, sample);
}

function submitDrillCustomColumn(event) {
  event.preventDefault();
  const error = $("dcf-error");
  const fail = (message) => {
    if (error) {
      error.hidden = false;
      error.textContent = message;
    }
  };
  if (error) { error.hidden = true; error.textContent = ""; }
  const label = String($("dcf-label")?.value ?? "").trim();
  const formula = String($("dcf-formula")?.value ?? "").trim();
  const fmt = DRILL_CUSTOM_FORMATS.has($("dcf-fmt")?.value)
    ? $("dcf-fmt").value : "num";
  const decimalsValue = Number($("dcf-decimals")?.value ?? 2);
  const decimals = Number.isInteger(decimalsValue)
    ? Math.max(0, Math.min(4, decimalsValue)) : 2;
  if (!label) return fail("Give the column a name.");
  if (label.length > 42) return fail("Keep the name to 42 characters or fewer.");
  if (!formula) return fail("Write a formula, for example [Booked] / [Plan].");
  if (drillTreeState.customColumns.length >= DRILL_CUSTOM_LIMIT) {
    return fail(`The table supports up to ${DRILL_CUSTOM_LIMIT} custom columns.`);
  }
  if (drillTreeState.customColumns.some(
    (column) => column.label.toLowerCase() === label.toLowerCase())) {
    return fail(`A column named “${label}” already exists.`);
  }
  let compiled;
  try {
    compiled = compileDrillFormula(formula);
  } catch (err) {
    return fail(err.message);
  }
  const root = drillTreeState.children.get("root");
  if (!root) return fail("The hierarchy is still loading.");
  const refs = drillNumericRefs(root);
  const unknown = (compiled.refs || [])
    .filter((name) => !refs.has(name.trim().toLowerCase()));
  if (unknown.length) {
    return fail(`Unknown column: ${unknown.join(", ")}. Use the names from ` +
      "the header, for example [Booked], [Plan], [Attainment].");
  }
  const custom = {
    id: drillCustomId(),
    label,
    formula,
    fmt,
    decimals,
  };
  drillTreeState.customColumns.push(custom);
  persistUiState();
  setDrillColumnForm(false);
  resetDrillColumnForm();
  renderDrillTable();
  document.querySelector(`th[data-column-key="${custom.id}"]`)
    ?.scrollIntoView({ block: "nearest", inline: "nearest" });
  showToast(`Added column “${label}”.`, { type: "success" });
  return undefined;
}

function removeDrillCustomColumn(id) {
  const column = drillTreeState.customColumns.find((item) => item.id === id);
  if (!column) return;
  drillTreeState.customColumns = drillTreeState.customColumns
    .filter((item) => item.id !== id);
  if (drillTreeState.sort.key === id) {
    drillTreeState.sort = { key: "amount", dir: -1 };
  }
  persistUiState();
  renderDrillTable();
  showToast(`Removed column “${column.label}”.`);
}

function setDrillColumnForm(open) {
  const form = $("drill-column-form");
  const button = $("drill-add-column");
  if (!form || !button) return;
  form.hidden = !open;
  button.setAttribute("aria-expanded", String(open));
  if (open) {
    populateDrillColumnInsert();
    const error = $("dcf-error");
    if (error) { error.hidden = true; error.textContent = ""; }
    updateDrillColumnPreview();
    $("dcf-label")?.focus();
  }
  hideDrillSuggest();
}

function resetDrillColumnForm() {
  if ($("dcf-label")) $("dcf-label").value = "";
  if ($("dcf-formula")) $("dcf-formula").value = "";
  if ($("dcf-fmt")) $("dcf-fmt").value = "num";
  if ($("dcf-decimals")) $("dcf-decimals").value = "2";
  const error = $("dcf-error");
  if (error) { error.hidden = true; error.textContent = ""; }
  const preview = $("dcf-preview");
  if (preview) { preview.textContent = ""; preview.classList.remove("is-invalid"); }
}

function wireDrillColumnForm() {
  const form = $("drill-column-form");
  const button = $("drill-add-column");
  if (!form || !button) return;
  button.addEventListener("click", () => setDrillColumnForm(form.hidden));
  $("dcf-cancel")?.addEventListener("click", () => {
    setDrillColumnForm(false);
    button.focus();
  });
  $("dcf-formula")?.addEventListener("input", () => {
    updateDrillColumnPreview();
    updateDrillSuggest();
  });
  const formulaInput = $("dcf-formula");
  formulaInput?.addEventListener("keydown", handleDrillFormulaKeydown);
  formulaInput?.addEventListener("click", updateDrillSuggest);
  formulaInput?.addEventListener("keyup", (event) => {
    if (["ArrowLeft", "ArrowRight", "Home", "End"].includes(event.key)) {
      updateDrillSuggest();
    }
  });
  formulaInput?.addEventListener("blur", hideDrillSuggest);
  $("dcf-fmt")?.addEventListener("change", updateDrillColumnPreview);
  $("dcf-decimals")?.addEventListener("change", updateDrillColumnPreview);
  $("dcf-insert")?.addEventListener("change", (event) => {
    insertDrillColumnRef(event.target.value);
    event.target.value = "";
  });
  form.addEventListener("submit", submitDrillCustomColumn);
  form.addEventListener("keydown", (event) => {
    if (event.key !== "Escape") return;
    event.preventDefault();
    setDrillColumnForm(false);
    button.focus();
  });
}

function drillTableElement() {
  return document.querySelector("#dgrid table.drill-table");
}

function drillCell(row, col) {
  const table = drillTableElement();
  if (!table) return null;
  const tr = table.querySelector(`tbody tr[data-row="${row}"]`);
  return tr ? tr.querySelector(`td[data-col="${col}"]`) : null;
}

function drillMaxCell() {
  return { rows: drillDisplaySnapshot.length, cols: drillDisplayColumns().length };
}

function drillSelectionBounds() {
  return drillGrid.bounds();
}

function applyDrillSelection() {
  const table = drillTableElement();
  if (!table) return;
  const bounds = drillSelectionBounds();
  table.querySelectorAll("tbody td[data-col]").forEach((td) => {
    const row = Number(td.parentElement.dataset.row);
    const col = Number(td.dataset.col);
    const selected = Boolean(bounds)
      && row >= bounds.r1 && row <= bounds.r2
      && col >= bounds.c1 && col <= bounds.c2;
    const active = Boolean(bounds) && Boolean(drillSelection.focus)
      && drillSelection.focus.row === row && drillSelection.focus.col === col;
    td.classList.toggle("is-selected", selected);
    td.classList.toggle("is-active", active);
  });
  const boundsForHeaders = bounds;
  const columnCount = drillDisplayColumns().length;
  const rowCount = drillDisplaySnapshot.length;
  table.querySelectorAll("tbody th.flat-rownum").forEach((th) => {
    const row = Number(th.dataset.row);
    const selected = Boolean(boundsForHeaders)
      && boundsForHeaders.c1 === 0 && boundsForHeaders.c2 === columnCount - 1
      && row >= boundsForHeaders.r1 && row <= boundsForHeaders.r2;
    th.classList.toggle("is-selected", selected);
  });
  table.querySelectorAll("thead th.flat-letter").forEach((th) => {
    const col = Number(th.dataset.col);
    const selected = Boolean(boundsForHeaders)
      && boundsForHeaders.r1 === 0 && boundsForHeaders.r2 === rowCount - 1
      && col >= boundsForHeaders.c1 && col <= boundsForHeaders.c2;
    th.classList.toggle("is-selected", selected);
  });
}

function selectDrillCell(row, col, extend = false) {
  drillGrid.selectCell(row, col, extend);
}

function clearDrillSelection(apply = true) {
  drillGrid.clear(apply);
}

function selectAllDrillCells() {
  drillGrid.selectAll();
}

function moveDrillSelection(deltaRow, deltaCol, extend = false) {
  drillGrid.move(deltaRow, deltaCol, extend);
}

function jumpDrillSelectionToEdge(deltaRow, deltaCol, extend = false) {
  drillGrid.jumpToEdge(deltaRow, deltaCol, extend);
}

function drillColumns() {
  const root = drillTreeState.children.get("root");
  return [
    ...(root?.columns || []),
    ...DRILL_EXTRA_COLUMNS,
    ...drillCustomColumnSpecs(),
  ];
}

function drillFlatFilterBarConfig() {
  return {
    columns: drillColumns(),
    hidden: drillTreeState.flatHiddenColumns,
    filters: drillTreeState.flatColumnFilters,
    search: drillTreeState.query,
    onClearFilter: (key) => {
      const next = { ...drillTreeState.flatColumnFilters };
      delete next[key];
      drillTreeState.flatColumnFilters = next;
      drillFlatPrefs.markDirty();
      renderDrillTable();
    },
    onClearSearch: () => {
      drillTreeState.query = "";
      const search = $("drill-search");
      if (search) search.value = "";
      renderDrillTable();
    },
    onUnhide: (key) => {
      drillTreeState.flatHiddenColumns = drillTreeState.flatHiddenColumns
        .filter((item) => item !== key);
      drillFlatPrefs.markDirty();
      renderDrillTable();
    },
    onClearAll: () => {
      drillTreeState.flatColumnFilters = {};
      drillTreeState.flatHiddenColumns = [];
      drillTreeState.query = "";
      const search = $("drill-search");
      if (search) search.value = "";
      drillFlatPrefs.markDirty();
      renderDrillTable();
    },
  };
}

// Flat renders columns in the user's saved order, so selection, copy and the
// keyboard edge jumps must use the same list the table shows. Hidden columns
// are removed after ordering.
function drillOrderedColumns() {
  const hidden = new Set(drillTreeState.flatHiddenColumns || []);
  return drillFlatColumns.ordered(drillColumns())
    .filter((column) => !hidden.has(column.key));
}

function drillDisplayColumns() {
  const columns = drillColumns();
  return drillTreeState.density === "flat"
    ? drillOrderedColumns() : columns;
}

// Keys in display order, used by freeze counts without recursing through
// isLocked/ordered (ordered no longer consults isLocked).
function drillDisplayKeys() {
  if (drillTreeState.density !== "flat") {
    return drillColumns().map((column) => column.key);
  }
  return drillOrderedColumns().map((column) => column.key);
}

function drillSelectionMatrix() {
  const bounds = drillSelectionBounds();
  if (!bounds) return null;
  const columns = drillDisplayColumns();
  const display = drillDisplaySnapshot;
  if (!display.length || !columns.length) return null;
  const clean = (value) => String(value ?? "").replace(/[\t\r\n]+/g, " ");
  const header = columns.slice(bounds.c1, bounds.c2 + 1).map((column) => ({
    value: clean(drillColumnHeader(column)),
    numeric: false,
  }));
  const rows = [];
  for (let row = bounds.r1; row <= bounds.r2; row += 1) {
    const item = display[row];
    if (!item) continue;
    const cells = [];
    for (let col = bounds.c1; col <= bounds.c2; col += 1) {
      const column = columns[col];
      if (!column) continue;
      const value = clean(drillCopyValue(column, item.cells, item));
      cells.push({
        value,
        numeric: column.fmt !== "str" && column.fmt !== "status" && value !== "",
      });
    }
    if (cells.length) rows.push(cells);
  }
  return rows.length ? { header, rows } : null;
}

async function copyDrillSelection(notify = true) {
  const selection = drillSelectionMatrix();
  if (!selection) {
    if (notify) showToast("Select cells first, then copy.");
    return false;
  }
  const rows = [selection.header, ...selection.rows];
  const cellHtml = (cell) => (cell.numeric
    ? `<td x:num="${escAttr(cell.value)}">${escAttr(cell.value)}</td>`
    : `<td>${escAttr(cell.value)}</td>`);
  const tsv = rows.map((row) => row.map((cell) => cell.value).join("\t"))
    .join("\r\n");
  const html = "<html><head><meta charset=\"utf-8\"></head><body><table>"
    + "<thead><tr>" + selection.header.map(
      (cell) => `<th>${escAttr(cell.value)}</th>`).join("") + "</tr></thead><tbody>"
    + selection.rows.map((row) => "<tr>" + row.map(cellHtml).join("") + "</tr>").join("")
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
  if (notify) {
    if (copied) {
      showToast(`Copied ${selection.rows.length} × ${selection.header.length} `
        + `cells with headers`, { type: "success" });
    } else {
      showToast("Could not copy the selection.", { type: "error" });
    }
  }
  return copied;
}

function ensureDrillTip() {
  if (!drillTipElement) {
    drillTipElement = document.createElement("div");
    drillTipElement.className = "drill-tip";
    drillTipElement.setAttribute("role", "tooltip");
    drillTipElement.hidden = true;
    document.body.appendChild(drillTipElement);
  }
  return drillTipElement;
}

function showDrillTip(target, text) {
  if (!text) return;
  const tip = ensureDrillTip();
  tip.hidden = false;
  tip.classList.remove("is-visible");
  tip.textContent = text;
  const targetRect = target.getBoundingClientRect();
  const tipRect = tip.getBoundingClientRect();
  let left = targetRect.left + targetRect.width / 2 - tipRect.width / 2;
  left = Math.max(8, Math.min(left, window.innerWidth - tipRect.width - 8));
  let top = targetRect.bottom + 7;
  if (top + tipRect.height > window.innerHeight - 8) {
    top = targetRect.top - tipRect.height - 7;
  }
  tip.style.left = `${left}px`;
  tip.style.top = `${top}px`;
  requestAnimationFrame(() => tip.classList.add("is-visible"));
}

function hideDrillTip() {
  if (!drillTipElement) return;
  drillTipElement.classList.remove("is-visible");
  drillTipElement.hidden = true;
}

function bindDrillTip(th, text) {
  if (!text) return;
  th.dataset.tip = text;
  th.addEventListener("mouseenter", () => showDrillTip(th, text));
  th.addEventListener("mouseleave", hideDrillTip);
  th.addEventListener("click", hideDrillTip);
}

function openDrillMenu(x, y) {
  const menu = $("drill-menu");
  if (!menu) return;
  hideDrillTip();
  menu.hidden = false;
  menu.style.left = "0px";
  menu.style.top = "0px";
  const rect = menu.getBoundingClientRect();
  menu.style.left = `${Math.max(8, Math.min(x, window.innerWidth - rect.width - 8))}px`;
  menu.style.top = `${Math.max(8, Math.min(y, window.innerHeight - rect.height - 8))}px`;
  const hasSelection = Boolean(drillSelection.anchor);
  menu.querySelectorAll('[data-action="copy"], [data-action="clear"]').forEach(
    (item) => { item.disabled = !hasSelection; });
  const flat = drillTreeState.density === "flat";
  menu.querySelectorAll('[data-action="expand"], [data-action="collapse"]').forEach(
    (item) => { item.hidden = flat; });
  const filterable = flat && Boolean(drillMenuCell);
  menu.querySelectorAll('[data-action="filter-value"], [data-action="exclude-value"]')
    .forEach((item) => { item.hidden = !filterable; });
  menu.querySelectorAll(".flat-only.menu-sep").forEach(
    (item) => { item.hidden = !filterable; });
  const filterItem = menu.querySelector('[data-action="filter-value"]');
  if (filterable && filterItem) {
    const label = drillMenuCell.blank ? "(Blanks)" : drillMenuCell.display;
    filterItem.textContent = `Filter by “${label}”`;
    menu.querySelector('[data-action="exclude-value"]').textContent =
      `Exclude “${label}”`;
  }
  menu.querySelector('[role="menuitem"]:not([disabled]):not([hidden])')?.focus();
}

function closeDrillMenu(returnFocus = false) {
  const menu = $("drill-menu");
  if (!menu || menu.hidden) return;
  menu.hidden = true;
  if (returnFocus) drillTableElement()?.focus({ preventScroll: true });
}

function exportDrillExcel() {
  const link = document.createElement("a");
  link.href = hierarchyExportUrl("xlsb", "report");
  link.rel = "noopener";
  document.body.appendChild(link);
  link.click();
  link.remove();
}

async function runDrillMenuAction(action) {
  if (action === "copy") await copyDrillSelection(true);
  else if (action === "select-all") selectAllDrillCells();
  else if (action === "expand") {
    if (drillTreeState.density !== "flat") await expandDrillAll();
  } else if (action === "collapse") {
    if (drillTreeState.density !== "flat") collapseDrillAll();
  } else if (action === "export-excel") exportDrillExcel();
  else if (action === "filter-value" || action === "exclude-value") {
    if (drillMenuCell) {
      drillFlatColumns.filterByCell(
        drillMenuCell.column, drillMenuCell.display,
        action === "exclude-value");
    }
  } else if (action === "find") {
    const input = $("drill-search");
    input?.focus();
    input?.select();
  } else if (action === "clear") clearDrillSelection();
}

function wireDrillMenu() {
  const menu = $("drill-menu");
  if (!menu || menu.dataset.wired === "1") return;
  menu.dataset.wired = "1";
  menu.addEventListener("click", async (event) => {
    const item = event.target.closest("[data-action]");
    if (!item || item.disabled) return;
    const action = item.dataset.action;
    closeDrillMenu(false);
    await runDrillMenuAction(action);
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
      closeDrillMenu(true);
    } else if (event.key === "Tab") {
      closeDrillMenu(false);
    }
  });
}

function ensureDrillDocumentListeners() {
  if (drillDocWired) return;
  drillDocWired = true;
  document.addEventListener("pointerup", () => { drillSelection.dragging = false; });
  document.addEventListener("pointerdown", (event) => {
    const menu = $("drill-menu");
    if (menu && !menu.hidden && !event.target.closest("#drill-menu")) {
      closeDrillMenu(false);
    }
  });
  window.addEventListener("scroll", () => {
    hideDrillTip();
    closeDrillMenu(false);
  }, true);
  window.addEventListener("resize", () => {
    hideDrillTip();
    closeDrillMenu(false);
  });
}

function wireDrillInteractions() {
  const host = $("dgrid");
  if (!host || host.dataset.drillWired === "1") return;
  host.dataset.drillWired = "1";
  drillGrid.wire(host, {
    cellFromEvent: (event) => event.target.closest("td[data-col]"),
    coordsFromCell: (td) => ({
      row: Number(td.parentElement.dataset.row),
      col: Number(td.dataset.col),
    }),
    onContextMenu: (event) => {
      const rowHead = event.target.closest("th.flat-rownum");
      const letterHead = event.target.closest("th.flat-letter");
      if (rowHead) {
        drillGrid.selectRow(Number(rowHead.dataset.row), event.shiftKey);
        return true;
      }
      if (letterHead) {
        drillGrid.selectColumn(Number(letterHead.dataset.col), event.shiftKey);
        return true;
      }
      return false;
    },
  });
}

function drillDefaultExpansionTargets(root) {
  const policy = root?.default_expansion;
  if (!policy?.enabled || !Array.isArray(policy.codes) || !policy.codes.length) {
    return [];
  }
  const codes = new Set(policy.codes.map(String));
  return (root.rows || []).filter((row) =>
    row.has_children && row.code && codes.has(String(row.code)));
}

function drillAutoExpandPreference() {
  try {
    return localStorage.getItem(DRILL_AUTO_EXPAND_KEY) !== "off";
  } catch {
    return true;
  }
}

function syncDrillAutoExpand(root) {
  const wrap = $("drill-auto-wrap");
  const input = $("drill-auto-expand");
  if (!wrap || !input) return;
  const available = drillTreeState.density !== "flat"
    && drillDefaultExpansionTargets(root).length > 0;
  wrap.hidden = !available;
  input.checked = available && drillAutoExpandPreference();
}

async function expandDrillDefaults(root, pageId) {
  if (drillTreeState.density === "flat") return false;
  const targets = drillDefaultExpansionTargets(root);
  if (!targets.length) return false;
  try {
    for (const row of targets) {
      const key = drillNodeKey(row.level, row.code);
      if (!drillTreeState.children.has(key)) {
        await loadDrillChildren(row);
        if (pageId !== pageRequestId) return false;
      }
      drillTreeState.expanded.add(key);
    }
    return true;
  } catch (err) {
    if (pageId === pageRequestId) {
      showToast(`Could not auto-expand ${targets.map((row) => row.name).join(", ")}: ${err.message}`);
    }
    return false;
  }
}

async function loadHierarchyDrillPage() {
  setLayout({ custom: true, fromTo: true });
  const pageId = ++pageRequestId;
  drillTreeState.query = "";
  drillTreeState.expanded.clear();
  drillTreeState.children.clear();
  drillTreeState.loading.clear();
  drillTreeState.sort = { key: "amount", dir: -1 };
  drillTreeState.flatSorts = [{ key: "amount", dir: -1 }];
  drillTreeState.flatColumnWidths = {};
  drillTreeState.flatHiddenColumns = [];
  drillTreeState.flatFreezeCount = 2;
  drillTreeState.loadingAll = false;
  drillFlatLoadPromise = null;
  drillTreeState.flatPayload = null;
  drillTreeState.flatPanel = readFlatPanelPreference("hierarchy_drill");
  drillTreeState.panelIndex = 0;
  drillFlatState = null;
  drillFlatResizeObserver?.disconnect();
  drillFlatResizeObserver = null;
  drillDisplaySnapshot = [];
  $("custom-page").innerHTML = `<section class="card drill-report">
    <div class="card-head"><div><h2>Hierarchy measures</h2>
      <div class="card-sub" id="dgrid-sub"></div></div>
      <div class="card-actions">
        <span id="dgrid-export"></span>
      </div>
    </div>
    <div class="drill-toolbar">
      <input id="drill-search" class="drill-search" type="search"
        placeholder="Find a region, branch or advisor" aria-label="Filter hierarchy">
      <span class="drill-hint" id="drill-hint"></span>
      <label class="drill-auto" id="drill-auto-wrap" hidden
        title="Expand your region when this report opens; remembered in this browser">
        <input id="drill-auto-expand" type="checkbox"> Auto-expand
      </label>
      <span class="drill-toolbar-spacer"></span>
      <button class="btn small" id="drill-add-column" type="button"
        aria-expanded="false" aria-controls="drill-column-form"
        title="Add a column calculated in this browser">+ Column</button>
      <div class="density-switch" role="group" aria-label="Row density" title="Table row density">
        <button class="density-option" type="button" data-density="compact"
          aria-pressed="true" title="Compact rows">Compact</button>
        <button class="density-option" type="button" data-density="comfortable"
          aria-pressed="false" title="Slightly looser rows">Comfortable</button>
        <button class="density-option" type="button" data-density="flat"
          aria-pressed="false" title="Excel-style sheet with row numbers, column letters and virtualised rows">Flat</button>
      </div>
      <button class="btn small flat-panel-toggle" id="drill-panel" type="button"
        aria-pressed="false" hidden>Panel</button>
      <button class="btn small" id="drill-expand" type="button"
        data-role="expand">Expand all</button>
      <button class="btn small" id="drill-collapse" type="button"
        data-role="collapse">Collapse all</button>
    </div>
    <form class="drill-column-form" id="drill-column-form"
      aria-label="Add a custom column" hidden>
      <div class="dcf-field dcf-name">
        <label for="dcf-label">Column name</label>
        <input id="dcf-label" maxlength="42" autocomplete="off" placeholder="Booked per plan">
      </div>
      <div class="dcf-field dcf-formula">
        <label for="dcf-formula">Formula</label>
        <input id="dcf-formula" maxlength="200" autocomplete="off" spellcheck="false"
          placeholder="[Booked] / [Plan] * 100">
        <div class="dcf-suggest" id="dcf-suggest" role="listbox"
          aria-label="Available columns" hidden></div>
      </div>
      <div class="dcf-field">
        <label for="dcf-insert">Insert column</label>
        <select id="dcf-insert"><option value="">Choose…</option></select>
      </div>
      <div class="dcf-field">
        <label for="dcf-fmt">Format</label>
        <select id="dcf-fmt">
          <option value="num">Number</option>
          <option value="pct">Percent</option>
          <option value="eur">EUR</option>
          <option value="int">Integer</option>
          <option value="tys">Thousands (tys, ÷ 1000)</option>
        </select>
      </div>
      <div class="dcf-field dcf-dec">
        <label for="dcf-decimals">Decimals</label>
        <select id="dcf-decimals">
          <option value="0">0</option><option value="1">1</option>
          <option value="2" selected>2</option><option value="3">3</option>
          <option value="4">4</option>
        </select>
      </div>
      <div class="dcf-actions">
        <button class="btn small" type="button" id="dcf-cancel">Cancel</button>
        <button class="btn small primary" type="submit" id="dcf-submit">Add column</button>
      </div>
      <div class="dcf-help">Arithmetic on numeric columns:
        <code>+ − × ÷ ( )</code>. Type <code>[</code> to pick a column, or use
        Insert column. Example: <code>[Booked] / [Plan] * 100</code> with format
        Percent. Calculated in this browser — the XLSB exports keep the
        standard server columns.</div>
      <div class="dcf-preview" id="dcf-preview" aria-live="polite"></div>
      <div class="dcf-error" id="dcf-error" role="alert" hidden></div>
    </form>
    <div class="table-wrap dgrid-wrap" id="dgrid"></div>
    <footer class="drill-legend" aria-label="How to read this table">
      <div class="drill-legend-head">
        <span class="drill-legend-title">How to read</span>
        <span class="drill-legend-hint">Booked ÷ Plan = attainment · amounts in EUR</span>
      </div>
      <div class="drill-legend-grid">
        <p><span class="dstatus dstatus-good">On plan</span> ≥ 100% ·
          <span class="dstatus dstatus-warning">Watch</span> 95–99.9% ·
          <span class="dstatus dstatus-critical">Below plan</span> &lt; 95%.</p>
        <p><b>Progress</b> repeats attainment as a battery gauge — the same
          signal as the status colour, readable without relying on colour.</p>
        <p><b>Share</b> is measured within the total in scope; <b>MoM</b>
          compares the preceding period of the same length.</p>
      </div>
    </footer>
    <div class="table-menu" id="drill-menu" role="menu" aria-label="Table actions" hidden>
      <button type="button" role="menuitem" data-action="copy">Copy<span class="menu-shortcut">Ctrl+C</span></button>
      <button type="button" role="menuitem" data-action="select-all">Select all<span class="menu-shortcut">Ctrl+A</span></button>
      <div class="menu-sep" role="separator"></div>
      <button type="button" role="menuitem" data-action="filter-value" class="flat-only">Filter by this value</button>
      <button type="button" role="menuitem" data-action="exclude-value" class="flat-only">Exclude this value</button>
      <div class="menu-sep flat-only" role="separator"></div>
      <button type="button" role="menuitem" data-action="expand">Expand all</button>
      <button type="button" role="menuitem" data-action="collapse">Collapse all</button>
      <button type="button" role="menuitem" data-action="export-excel">Export XLSB (styled)</button>
      <button type="button" role="menuitem" data-action="find">Find…<span class="menu-shortcut">Ctrl+F</span></button>
      <div class="menu-sep" role="separator"></div>
      <button type="button" role="menuitem" data-action="clear">Clear selection<span class="menu-shortcut">Esc</span></button>
    </div>
  </section>`;
  document.querySelectorAll(".density-option").forEach((button) => {
    button.addEventListener("click", () => setDrillDensity(button.dataset.density));
  });
  syncDrillDensityButtons();
  ensureDrillDocumentListeners();
  wireDrillMenu();
  wireDrillColumnForm();
  wireDrillInteractions();
  drillFlatPrefs.mount(document.querySelector("#custom-page .drill-toolbar"));
  drillFlatPrefs.setVisible(drillTreeState.density === "flat");
  void drillFlatPrefs.load().then(() => renderDrillExport());
  $("drill-search").addEventListener("input", (event) => {
    drillTreeState.query = event.target.value;
    if (drillTreeState.density === "flat") {
      drillSearchDebounced();
      return;
    }
    // Grouped densities need the tree expanded to match ancestor names, but
    // doing that on every keystroke rebuilt the whole 190k-row aggregation.
    // Debounce the query first, then expand once.
    drillSearchDebounced();
  });
  $("drill-expand").addEventListener("click", () => expandDrillAll());
  $("drill-collapse").addEventListener("click", () => collapseDrillAll());
  $("drill-panel").addEventListener("click", () => toggleDrillPanel());
  flatRefreshExport($("dgrid-export"), () => drillExportItems());
  $("drill-auto-expand").addEventListener("change", async (event) => {
    try {
      localStorage.setItem(DRILL_AUTO_EXPAND_KEY, event.target.checked ? "on" : "off");
    } catch { /* private mode */ }
    if (!event.target.checked) return;
    const root = drillTreeState.children.get("root");
    if (!root) return;
    const pageId = pageRequestId;
    await expandDrillDefaults(root, pageId);
    if (pageId === pageRequestId) renderDrillTable();
  });
  wireDrillScrollSnap();
  try {
    const payload = await fetchJSON(`/api/hierarchy-drill?${drillTreeParams("region", null)}`);
    if (pageId !== pageRequestId) return;
    drillTreeState.children.set("root", payload);
    syncDrillAutoExpand(payload);
    if (drillAutoExpandPreference()) {
      // Fetch the first level before the first paint, so a region head sees
      // the expanded hierarchy without a collapsed flash.
      await expandDrillDefaults(payload, pageId);
      if (pageId !== pageRequestId) return;
    }
    renderDrillTable();
    if (drillTreeState.density === "flat") void loadDrillFlatLeaves();
  } catch (err) {
    if (pageId !== pageRequestId) return;
    renderError($("dgrid"), `Could not load hierarchy: ${err.message}`,
      () => loadHierarchyDrillPage());
  }
}

async function loadDrillChildren(row, signal = null) {
  const key = drillNodeKey(row.level, row.code);
  const cached = drillTreeState.children.get(key);
  if (cached) return cached;
  const childLevel = row.level === "region" ? "branch" : "advisor";
  const payload = await fetchJSON(
    `/api/hierarchy-drill?${drillTreeParams(childLevel, row.code)}`,
    signal ? { signal } : {});
  drillTreeState.children.set(key, payload);
  return payload;
}

function drillSortValue(row, key) {
  if (key === "progress") return row.cells.attainment;
  const custom = drillTreeState.customColumns.find((column) => column.id === key);
  if (custom) return drillCustomValue(custom, row.cells);
  return row.cells[key];
}

function flattenDrillRows() {
  const root = drillTreeState.children.get("root");
  if (!root) return [];
  const sort = drillTreeState.sort;
  const sortKey = sort.key;
  const rows = [];
  const arrange = (nodes) => {
    const ordered = [...nodes];
    if (sortKey) {
      ordered.sort((a, b) => {
        const va = drillSortValue(a, sortKey);
        const vb = drillSortValue(b, sortKey);
        if (va === null || va === undefined) return 1;
        if (vb === null || vb === undefined) return -1;
        if (typeof va === "number" && typeof vb === "number") return (va - vb) * sort.dir;
        return String(va).localeCompare(String(vb)) * sort.dir;
      });
    }
    return ordered;
  };
  const walk = (nodes, depth, parentKey) => {
    for (const node of arrange(nodes)) {
      const key = drillNodeKey(node.level, node.code);
      rows.push({ ...node, depth, parentKey });
      if (drillTreeState.expanded.has(key)) {
        const child = drillTreeState.children.get(key);
        if (child) walk(child.rows || [], depth + 1, key);
      }
    }
  };
  walk(root.rows || [], 0, "root");
  return rows;
}

function filterDrillRows(rows) {
  const query = drillTreeState.query.trim().toLowerCase();
  if (!query) return rows;
  const byKey = new Map(rows.map((row) => [drillNodeKey(row.level, row.code), row]));
  const keep = new Set();
  for (const row of rows) {
    if (!`${row.name} ${row.code}`.toLowerCase().includes(query)) continue;
    keep.add(drillNodeKey(row.level, row.code));
    let parentKey = row.parentKey;
    while (parentKey && parentKey !== "root") {
      keep.add(parentKey);
      parentKey = byKey.get(parentKey)?.parentKey || null;
    }
  }
  return rows.filter((row) => keep.has(drillNodeKey(row.level, row.code)));
}

/* -------------------------------------------- flat mode: leaves, not groups */

// Flat intentionally ignores the tree. It walks every cached child level and
// keeps only nodes without children, so the sheet is one homogeneous list of
// leaf rows (advisors in the demo) with no region/branch group rows.
function flattenAllDrillRows() {
  const root = drillTreeState.children.get("root");
  if (!root) return [];
  const rows = [];
  const walk = (nodes, depth, parentKey) => {
    for (const node of nodes) {
      const key = drillNodeKey(node.level, node.code);
      rows.push({ ...node, depth, parentKey });
      const child = drillTreeState.children.get(key);
      if (child) walk(child.rows || [], depth + 1, key);
    }
  };
  walk(root.rows || [], 0, "root");
  return rows;
}

function drillCachedHierarchyComplete() {
  const root = drillTreeState.children.get("root");
  if (!root) return false;
  let complete = true;
  const walk = (nodes) => {
    for (const node of nodes) {
      if (!node.has_children) continue;
      const key = drillNodeKey(node.level, node.code);
      const child = drillTreeState.children.get(key);
      if (!child) { complete = false; return; }
      walk(child.rows || []);
      if (!complete) return;
    }
  };
  walk(root.rows || []);
  return complete;
}

function filterDrillFlatRows(rows, allNodes = flattenAllDrillRows()) {
  const query = drillTreeState.query.trim().toLowerCase();
  if (!query) return rows;
  const byKey = new Map(allNodes.map((row) => [drillNodeKey(row.level, row.code), row]));
  return rows.filter((row) => {
    const parts = [row.name, row.code, row.subtitle, row.path];
    let parentKey = row.parentKey;
    const seen = new Set();
    while (parentKey && parentKey !== "root" && !seen.has(parentKey)) {
      seen.add(parentKey);
      const parent = byKey.get(parentKey);
      if (!parent) break;
      parts.push(parent.name, parent.code);
      parentKey = parent.parentKey;
    }
    return parts.filter(Boolean).join(" ").toLowerCase().includes(query);
  });
}

// No sibling scope in Flat: the leaf list sorts globally by the chosen headers.
// Multiple keys come from Shift-click in the column menu (see FlatColumnTools).
function sortDrillFlatRows(rows) {
  const sorts = drillTreeState.flatSorts?.length
    ? drillTreeState.flatSorts : [drillTreeState.sort];
  return flatSortRows(rows, sorts, drillSortValue);
}

// Entering Flat loads all levels once, four nodes at a time, entirely from the
// existing per-level API and cache. Compact/Comfortable remain lazy.
async function loadDrillFlatLeaves() {
  if (drillFlatLoadPromise) return drillFlatLoadPromise;
  const root = drillTreeState.children.get("root");
  if (!root) return undefined;
  if (drillTreeState.flatPayload) {
    if (drillTreeState.loadingAll) {
      drillTreeState.loadingAll = false;
      if (drillTreeState.density === "flat") renderDrillTable();
    }
    return undefined;
  }
  if (drillCachedHierarchyComplete()) {
    if (drillTreeState.loadingAll) {
      drillTreeState.loadingAll = false;
      if (drillTreeState.density === "flat") renderDrillTable();
    }
    return undefined;
  }
  const pageId = pageRequestId;
  drillTreeState.loadingAll = true;
  if (drillTreeState.density === "flat") renderDrillTable();
  drillFlatLoadPromise = (async () => {
    try {
      const payload = await fetchJSON(
        `/api/hierarchy-drill/flat?${drillFlatParams()}`);
      if (pageId !== pageRequestId) return;
      drillTreeState.flatPayload = payload;
      return;
    } catch {
      // If the bulk endpoint is unavailable, fall back to the cached
      // one-level API instead of leaving Flat empty.
    }
    const queue = [...(root.rows || [])];
    while (queue.length) {
      const batch = queue.splice(0, 4);
      const lists = await Promise.all(batch.map(async (row) => {
        if (!row.has_children) return [];
        const key = drillNodeKey(row.level, row.code);
        const payload = drillTreeState.children.get(key)
          || await loadDrillChildren(row);
        return payload.rows || [];
      }));
      if (pageId !== pageRequestId) return;
      for (const list of lists) queue.push(...list);
    }
  })();
  try {
    await drillFlatLoadPromise;
  } catch (err) {
    if (pageId === pageRequestId) {
      showNotice(`Could not load all hierarchy rows: ${err.message}`);
    }
  } finally {
    drillFlatLoadPromise = null;
    drillTreeState.loadingAll = false;
    if (pageId === pageRequestId && drillTreeState.density === "flat") {
      renderDrillTable();
    }
  }
  return undefined;
}


// Flat geometry is owned by grid-mechanics.js (FLAT_ROW_HEIGHT and friends),
// so the hierarchy and product sheets can never drift apart. The values below
// are still measured after insert; a font or density change corrects the
// window instead of losing one pixel per row.
const DRILL_FLAT_ROW_HEIGHT = FLAT_ROW_HEIGHT;
const DRILL_FLAT_HEADER_HEIGHT = FLAT_HEADER_HEIGHT;
const DRILL_FLAT_OVERSCAN = FLAT_OVERSCAN;
let drillDisplaySnapshot = [];
let drillFlatSourceRows = [];
let drillFlatState = null;
let drillFlatFrame = 0;
let drillFlatResizeObserver = null;
let drillFlatLoadPromise = null;
// The cell under the right-click, so the context menu can offer
// "Filter by this value" without asking the user which column they meant.
let drillMenuCell = null;

function drillCellValue(item, column) {
  if (!item) return null;
  if (column?.key === "progress") return item.cells?.attainment ?? null;
  if (column?.custom) return drillCustomValue(column, item.cells);
  return item.cells?.[column.key] ?? null;
}

function setDrillFilterContext(row, col) {
  const item = drillDisplaySnapshot[row];
  const column = drillDisplayColumns()[col];
  if (!item || !column) {
    drillMenuCell = null;
    return;
  }
  const raw = drillCellValue(item, column);
  const blank = raw === null || raw === undefined || raw === "";
  drillMenuCell = {
    column,
    display: blank ? "" : String(formatDrillValue(raw, column.fmt) ?? ""),
    blank,
  };
}

function buildDrillDisplayRows(root, rows, includeTotal = true) {
  const display = [];
  if (includeTotal && root?.total?.cells) {
    display.push({
      level: "total", code: "__total__", name: "Total in scope",
      cells: root.total.cells, total: true, depth: 0, subtitle: "",
    });
  }
  display.push(...rows);
  return display;
}

function drillCopyValue(column, cells, row) {
  if (!cells) return "";
  if (column.fmt === "status") {
    return DRILL_STATUS_LABELS[cells[column.key]] || "—";
  }
  if (column.key === "name") {
    return [cells[column.key], row?.subtitle].filter(Boolean).join(" ");
  }
  if (column.custom) {
    let value = drillCustomValue(column, cells);
    if (value === null) return "";
    if (column.fmt === "tys") value /= 1000;
    return String(Number(value.toFixed(6)));
  }
  if (column.fmt === "progress") {
    const value = cells.attainment;
    return value === null || value === undefined ? "" : String(value);
  }
  const value = cells[column.key];
  return value === null || value === undefined ? "" : String(value);
}

function buildDrillCell(column, cells, row, columnIndex) {
  const td = document.createElement("td");
  td.dataset.col = String(columnIndex);
  td.dataset.fmt = column.fmt;
  const value = cells ? cells[column.key] : null;
  if (column.fmt === "status") {
    const label = DRILL_STATUS_LABELS[value] || "—";
    const pill = document.createElement("span");
    pill.className = `dstatus dstatus-${value || "neutral"}`;
    pill.textContent = label;
    td.appendChild(pill);
  } else if (column.key === "name" && row) {
    td.className = "dgrid-name";
    if (drillTreeState.density === "flat") {
      // Flat has no hierarchy levels to indent; every row is a leaf.
      td.style.paddingLeft = "6px";
    } else {
      td.style.paddingLeft = `${4 + row.depth * 13}px`;
      if (row.has_children) {
        td.classList.add("is-expandable");
        td.title = "Click to expand or collapse; drag to select cells";
        td.addEventListener("click", (event) => {
          if (event.detail > 1 || event.shiftKey || event.ctrlKey
              || event.metaKey || drillSelection.dragged) return;
          event.stopPropagation();
          toggleDrillRow(row);
        });
        const toggle = document.createElement("button");
        toggle.type = "button";
        toggle.className = "drill-chevron"
          + (drillTreeState.expanded.has(drillNodeKey(row.level, row.code)) ? " open" : "");
        toggle.setAttribute("aria-expanded",
          String(drillTreeState.expanded.has(drillNodeKey(row.level, row.code))));
        toggle.setAttribute("aria-label",
          `${drillTreeState.expanded.has(drillNodeKey(row.level, row.code)) ? "Collapse" : "Expand"} ${row.name}`);
        toggle.addEventListener("click", (event) => {
          event.stopPropagation();
          toggleDrillRow(row);
        });
        td.appendChild(toggle);
      } else {
        const spacer = document.createElement("span");
        spacer.className = "drill-chevron drill-leaf";
        td.appendChild(spacer);
      }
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
  } else if (column.custom) {
    const numeric = cells ? drillCustomValue(column, cells) : null;
    td.className = "num";
    if (numeric !== null && numeric < 0) td.classList.add("neg");
    td.textContent = formatDrillCustomValue(numeric, column);
  } else if (column.fmt === "progress") {
    td.className = "num dgrid-progress";
    const pct = cells ? cells.attainment : null;
    const numeric = pct === null || pct === undefined ? null : Number(pct);
    const width = numeric === null ? 0 : Math.max(0, Math.min(100, numeric));
    const wrap = document.createElement("span");
    wrap.className = "dprogress";
    const number = document.createElement("b");
    number.textContent = numeric === null ? "—" : decimalFormatter(1).format(numeric);
    const battery = document.createElement("span");
    battery.className = "dbattery" + (numeric !== null && numeric >= 100 ? " is-complete" : "");
    battery.setAttribute("role", "img");
    battery.setAttribute("aria-label", numeric === null
      ? "No plan to compare"
      : `Plan progress ${numeric.toFixed(1)} percent`);
    const fill = document.createElement("i");
    fill.style.width = `${width}%`;
    battery.appendChild(fill);
    wrap.append(number, battery);
    td.appendChild(wrap);
    if (numeric !== null && numeric < 0) td.classList.add("neg");
  } else {
    td.className = column.fmt === "str" ? "" : "num";
    if (typeof value === "number" && value < 0) td.classList.add("neg");
    td.textContent = formatDrillValue(value, column.fmt);
  }
  td.dataset.copy = drillCopyValue(column, cells, row);
  return td;
}

function drillColumnWidth(column) {
  if (column.key === "code") return 64;
  if (column.key === "name") return 230;
  if (column.custom) return 112;
  if (column.fmt === "status") return 96;
  if (column.fmt === "progress") return 88;
  if (column.fmt === "eur") return 104;
  if (column.fmt === "pct") return 96;
  return 86;
}

function drillColumnLetter(index) {
  let value = index + 1;
  let label = "";
  while (value > 0) {
    const remainder = (value - 1) % 26;
    label = String.fromCharCode(65 + remainder) + label;
    value = Math.floor((value - 1) / 26);
  }
  return label;
}

function buildDrillHeaderCell(column) {
  const th = document.createElement("th");
  th.scope = "col";
  th.className = column.fmt === "str" ? "" : "num";
  th.dataset.columnKey = column.key;
  th.textContent = drillColumnHeader(column);
  if (drillTreeState.density === "flat") {
    drillFlatColumns.decorateHeader(th, column);
  }
  if (column.custom) {
    th.classList.add("dgrid-custom-head");
    const remove = document.createElement("button");
    remove.type = "button";
    remove.className = "drill-col-remove";
    remove.textContent = "×";
    remove.title = `Remove the custom column “${column.label}”`;
    remove.setAttribute("aria-label", `Remove the custom column ${column.label}`);
    remove.addEventListener("click", (event) => {
      event.preventDefault();
      event.stopPropagation();
      removeDrillCustomColumn(column.id);
    });
    th.appendChild(remove);
  }
  if (column.description || column.custom) {
    const description = column.custom
      ? `= ${column.formula}. Calculated in this browser from the visible `
        + "hierarchy values; clipboard copy includes it, XLSB exports do not."
      : column.description;
    th.setAttribute("aria-label", `${column.label}. ${description}`);
    bindDrillTip(th, description);
  }
  if (column.fmt !== "status") {
    const sort = drillTreeState.sort;
    const arrow = document.createElement("span");
    arrow.className = "arrow";
    arrow.textContent = drillTreeState.density === "flat"
      ? flatSortArrow(drillTreeState.flatSorts?.length
        ? drillTreeState.flatSorts : [sort], column.key)
      : (sort.key === column.key
        ? (sort.dir === 1 ? " ▲" : " ▼") : "");
    th.appendChild(arrow);
    th.addEventListener("click", (event) => {
      if (drillTreeState.density === "flat") {
        // Shift-click appends a secondary key, exactly like the column menu.
        drillFlatColumns.applySort(column, event.shiftKey ? 0 : null);
        return;
      }
      const current = drillTreeState.sort;
      drillTreeState.sort = {
        key: column.key,
        dir: current.key === column.key ? -current.dir : -1,
      };
      // Flat shares the active sort; entering Flat must not resurrect an old
      // multi-key list that contradicts the arrow just clicked here.
      drillTreeState.flatSorts = [{ ...drillTreeState.sort }];
      renderDrillTable();
    });
  }
  return th;
}


function renderDrillTable() {
  const host = $("dgrid");
  const root = drillTreeState.children.get("root");
  if (!host || !root) return;
  const scrollTop = host.scrollTop;
  const scrollLeft = host.scrollLeft;
  const flat = drillTreeState.density === "flat";
  const columns = drillDisplayColumns();
  let allRows;
  let rows;
  if (flat) {
    if (drillTreeState.flatPayload) {
      allRows = drillTreeState.flatPayload.rows.map((row) => ({
        ...row, depth: 0, parentKey: "root",
      }));
      rows = sortDrillFlatRows(filterDrillFlatRows(allRows, []));
    } else {
      const allNodes = flattenAllDrillRows();
      allRows = allNodes.filter((row) => !row.has_children);
      rows = sortDrillFlatRows(filterDrillFlatRows(allRows, allNodes));
    }
    rows = drillFlatColumns.filterRows(rows, null, columns);
  } else {
    allRows = flattenDrillRows();
    rows = filterDrillRows(allRows);
  }
  drillDisplaySnapshot = buildDrillDisplayRows(root, rows, !flat);
  if (flat) drillFlatSourceRows = allRows;
  const customCount = drillTreeState.customColumns.length;
  const groups = (root.groups || []).map((group) => ({ ...group }));
  if (groups.length) {
    groups[groups.length - 1].span += DRILL_EXTRA_COLUMNS.length;
  } else {
    groups.push({
      label: "Assessment", start: 0, span: columns.length - customCount,
      description: "Hierarchy measures.",
    });
  }
  if (customCount) {
    groups.push({
      label: "Custom", start: groups.reduce((sum, group) => sum + group.span, 0),
      span: customCount,
      description: "Columns you calculate in this browser from the visible "
        + "hierarchy values. They are not sent to the server and do not change "
        + "the XLSB exports.",
    });
  }
  clearDrillSelection(false);
  hideDrillTip();
  host.innerHTML = "";
  drillFlatState = null;
  if (flat && drillTreeState.flatPanel) {
    renderFlatFilterBar(
      host.closest(".drill-report"), drillFlatFilterBarConfig());
    drillTreeState.panelIndex = renderDrillPanel(host, root, columns, rows);
    updateDrillSummary(root, rows, allRows);
    return;
  }
  if (flat) {
    renderDrillFlatTable(host, root, columns, scrollTop, scrollLeft);
    updateDrillSummary(root, rows, allRows);
    return;
  }

  const table = document.createElement("table");
  table.className = "grid dgrid-table drill-table"
    + (drillTreeState.density === "comfortable" ? " is-comfortable" : "");
  table.tabIndex = 0;
  table.setAttribute("aria-label",
    "Hierarchy measures. Drag across cells to select, then Ctrl+C to copy.");
  const thead = document.createElement("thead");
  const groupRow = document.createElement("tr");
  groupRow.className = "dgrid-group-row";
  for (const group of groups) {
    const th = document.createElement("th");
    th.colSpan = group.span;
    th.className = group.start === 0 ? "" : "num";
    th.textContent = group.label;
    th.dataset.columnKey = `group:${group.label}`;
    if (group.description) th.setAttribute("aria-label", group.description);
    bindDrillTip(th, group.description);
    groupRow.appendChild(th);
  }
  const colRow = document.createElement("tr");
  colRow.className = "dgrid-col-row";
  columns.forEach((column) => {
    colRow.appendChild(buildDrillHeaderCell(column));
  });
  thead.append(groupRow, colRow);
  table.appendChild(thead);

  const tbody = document.createElement("tbody");
  const appendCells = (tr, cells, row) => {
    columns.forEach((column, columnIndex) => {
      tr.appendChild(buildDrillCell(column, cells, row, columnIndex));
    });
  };

  let renderedRow = 0;
  if (root.total && root.total.cells) {
    const tr = document.createElement("tr");
    tr.className = "drill-total";
    tr.dataset.row = String(renderedRow);
    renderedRow += 1;
    appendCells(tr, root.total.cells, null);
    tbody.appendChild(tr);
  }
  for (const row of rows) {
    const tr = document.createElement("tr");
    const key = drillNodeKey(row.level, row.code);
    tr.className = `drill-row drill-row-${row.level}`;
    tr.dataset.row = String(renderedRow);
    renderedRow += 1;
    if (drillTreeState.expanded.has(key)) tr.classList.add("is-expanded");
    if (drillTreeState.loading.has(key)) tr.classList.add("is-loading");
    tr.dataset.key = key;
    appendCells(tr, row.cells, row);
    tbody.appendChild(tr);
  }
  if (!rows.length) {
    const tr = document.createElement("tr");
    const td = document.createElement("td");
    td.colSpan = columns.length;
    td.className = "empty";
    td.textContent = drillTreeState.query
      ? "No hierarchy member matches the filter."
      : "No members in your scope.";
    tr.appendChild(td);
    tbody.appendChild(tr);
  }
  table.appendChild(tbody);
  host.appendChild(table);
  host.scrollTop = scrollTop;
  host.scrollLeft = scrollLeft;
  updateDrillSummary(root, rows, allRows);
}

function updateDrillSummary(root, rows, allRows) {
  const period = `${monthLabel(root.period.from)} – ${monthLabel(root.period.to)}`;
  let sub = `${rows.length} of ${allRows.length} rows · ${period}`;
  if (root.reporting_context && root.reporting_context.as_of) {
    sub += ` · as of ${root.reporting_context.as_of}`;
  }
  if (drillTreeState.density === "flat" && drillTreeState.loadingAll) {
    sub = `loading all leaf rows… · ${period}`;
  }
  $("dgrid-sub").textContent = sub + scopeNote();
  if (drillTreeState.density === "flat") {
    const mode = drillTreeState.flatPanel ? "Panel" : "Flat";
    $("drill-hint").textContent = drillTreeState.query
      ? `${mode} · filtered · ${rows.length} leaf rows`
      : `${mode} · ${rows.length} leaf rows`;
  } else {
    $("drill-hint").textContent = drillTreeState.query
      ? `filtered · ${drillTreeState.expanded.size} expanded`
      : `${drillTreeState.expanded.size} expanded`;
  }
}

/* --------------------------------------------------- flat panel (one row) */

function buildDrillPanelValue(column, row) {
  const value = document.createElement("div");
  value.className = "flat-panel-value";
  if (!row) {
    value.textContent = "—";
    return value;
  }
  const cell = buildDrillCell(column, row.cells, row, 0);
  if (cell.classList.contains("num")) value.classList.add("is-num");
  if (cell.classList.contains("neg")) value.classList.add("is-neg");
  while (cell.firstChild) value.appendChild(cell.firstChild);
  return value;
}

function renderDrillPanel(host, root, columns, rows) {
  const loading = drillTreeState.loadingAll && !rows.length;
  return renderFlatPanel(host, {
    rows, columns,
    index: drillTreeState.panelIndex,
    label: "Hierarchy record panel",
    title: (row) => row.name,
    subtitle: (row) => [
      DRILL_LEVEL_NAMES[row.level] || row.level,
      row.subtitle,
      row.path,
    ].filter(Boolean).join(" · "),
    columnLabel: (column) => drillColumnHeader(column),
    columnType: (column) => drillFlatColumns.typeLabel(column),
    sort: drillTreeState.sort,
    filters: drillTreeState.flatColumnFilters,
    renderValue: (column, row) => buildDrillPanelValue(column, row),
    onIndex: (index) => { drillTreeState.panelIndex = index; },
    onSort: (column) => {
      // Panel labels share the Flat multi-key sort; a plain click toggles the
      // primary key just like a header click on the sheet.
      drillFlatColumns.applySort(column, null);
    },
    onFilter: (button, column) => drillFlatColumns.openValueList(
      button, column, drillFlatSourceRows),
    emptyTitle: loading ? "Loading leaf rows" : "No hierarchy rows",
    emptyMessage: loading
      ? "Loading all leaf rows…"
      : (drillTreeState.query
        ? "No hierarchy member matches the filter."
        : "No members in your scope."),
  });
}

/* ------------------------------------------ Excel-style flat/virtual table */

function renderDrillFlatTable(host, root, columns, scrollTop, scrollLeft) {
  const table = document.createElement("table");
  table.className = "grid dgrid-table drill-table is-flat"
    + (drillTreeState.flatFreezeColumns ? "" : " is-unfrozen");
  table.tabIndex = 0;
  table.setAttribute("aria-label",
    "Excel-style hierarchy measures. Row numbers and column letters select " +
    "whole rows or columns; drag across cells and press Ctrl+C to copy.");
  table.setAttribute("aria-rowcount",
    String(drillDisplaySnapshot.length + 2));
  table.setAttribute("aria-colcount", String(columns.length + 1));
  renderFlatFilterBar(
    host.closest(".drill-report"), drillFlatFilterBarConfig());

  const colgroup = document.createElement("colgroup");
  const gutter = document.createElement("col");
  gutter.style.width = `${FLAT_GUTTER}px`;
  colgroup.appendChild(gutter);
  const widths = columns.map((column) => drillFlatColumns.widthFor(
    column, drillColumnWidth(column)));
  columns.forEach((column, index) => {
    const col = document.createElement("col");
    col.style.width = `${widths[index]}px`;
    colgroup.appendChild(col);
  });
  table.appendChild(colgroup);
  const freezeCount = drillTreeState.flatFreezeColumns
    ? drillTreeState.flatFreezeCount : 0;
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
  corner.addEventListener("click", () => selectAllDrillCells());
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
      selectDrillColumn(index, event.shiftKey);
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
    const th = buildDrillHeaderCell(column);
    if (flatZoneStart(index)) th.classList.add("flat-zone-start");
    flatDecorateFrozen(th, index, offsets, 7);
    colRow.appendChild(th);
  });
  thead.append(letterRow, colRow);
  table.appendChild(thead);

  const tbody = document.createElement("tbody");
  table.appendChild(tbody);
  host.appendChild(table);
  host.scrollTop = scrollTop;
  host.scrollLeft = scrollLeft;

  drillFlatState = {
    host, table, tbody, columns, rowCount: drillDisplaySnapshot.length,
    start: -1, end: -1, empty: false,
    headerHeight: flatMeasureHeader(thead, DRILL_FLAT_HEADER_HEIGHT),
    rowHeight: DRILL_FLAT_ROW_HEIGHT,
    offsets,
  };
  renderDrillFlatBody(true);
  const firstRow = tbody.querySelector("tr.drill-row");
  const measured = flatMeasureRow(firstRow, DRILL_FLAT_ROW_HEIGHT);
  if (measured !== drillFlatState.rowHeight) {
    drillFlatState.rowHeight = measured;
    renderDrillFlatBody(true);
  }
  // The wrapper is content-sized until enough rows exist (and the card can
  // finish layout after a filter or Expand all), so re-window on resize.
  drillFlatResizeObserver?.disconnect();
  if (typeof ResizeObserver !== "undefined") {
    drillFlatResizeObserver = new ResizeObserver(() => {
      if (drillTreeState.density === "flat" && drillFlatState?.host === host) {
        renderDrillFlatBody(false);
      }
    });
    drillFlatResizeObserver.observe(host);
  } else {
    requestAnimationFrame(() => {
      if (drillFlatState?.host === host) renderDrillFlatBody(false);
    });
  }
}

function buildDrillFlatSpacer(height, columnCount) {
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

function buildDrillFlatRow(item, rowIndex, columns, offsets = []) {
  const tr = document.createElement("tr");
  tr.dataset.row = String(rowIndex);
  if (item.total) {
    tr.className = "drill-total";
  } else {
    tr.className = `drill-row drill-row-${item.level}`;
    const key = drillNodeKey(item.level, item.code);
    tr.dataset.key = key;
    if (drillTreeState.expanded.has(key)) tr.classList.add("is-expanded");
    if (drillTreeState.loading.has(key)) tr.classList.add("is-loading");
  }
  const gutter = document.createElement("th");
  gutter.className = "flat-rownum";
  gutter.scope = "row";
  gutter.dataset.row = String(rowIndex);
  gutter.textContent = String(rowIndex + 1);
  gutter.title = `Select row ${rowIndex + 1}`;
  gutter.setAttribute("aria-label", `Select row ${rowIndex + 1}`);
  gutter.addEventListener("click", (event) => {
    event.preventDefault();
    selectDrillRow(rowIndex, event.shiftKey);
  });
  tr.appendChild(gutter);
  columns.forEach((column, columnIndex) => {
    const td = buildDrillCell(column, item.cells,
      item.total ? null : item, columnIndex);
    if (flatZoneStart(columnIndex)) td.classList.add("flat-zone-start");
    flatDecorateFrozen(td, columnIndex, offsets, 3);
    tr.appendChild(td);
  });
  return tr;
}

// Render only the rows in the scroll window plus a small overscan. Spacer rows
// keep the native scrollbar honest, so filtering, selection and keyboard
// navigation behave exactly as they do on a fully mounted table.
function renderDrillFlatBody(force = false) {
  const state = drillFlatState;
  if (!state) return;
  const { host, tbody, columns, rowCount } = state;
  const rowHeight = state.rowHeight || DRILL_FLAT_ROW_HEIGHT;
  const headerHeight = state.headerHeight || DRILL_FLAT_HEADER_HEIGHT;
  if (!rowCount) {
    if (!force && state.empty) return;
    state.empty = true;
    state.start = 0;
    state.end = 0;
    const tr = document.createElement("tr");
    const td = document.createElement("td");
    td.colSpan = columns.length + 1;
    td.className = "empty";
    td.textContent = drillTreeState.loadingAll
      ? "Loading all leaf rows…"
      : (drillTreeState.query
        ? "No hierarchy member matches the filter."
        : "No members in your scope.");
    tr.appendChild(td);
    tbody.replaceChildren(tr);
    return;
  }
  state.empty = false;
  const scrollTop = Math.max(0, host.scrollTop);
  const viewport = Math.max(rowHeight, host.clientHeight - headerHeight);
  const first = Math.min(rowCount - 1, Math.floor(scrollTop / rowHeight));
  const visible = Math.ceil(viewport / rowHeight);
  const start = Math.max(0, first - DRILL_FLAT_OVERSCAN);
  const end = Math.min(rowCount, first + visible + DRILL_FLAT_OVERSCAN);
  if (!force && start === state.start && end === state.end) {
    return;
  }
  state.start = start;
  state.end = end;
  const fragment = document.createDocumentFragment();
  if (start > 0) {
    fragment.appendChild(buildDrillFlatSpacer(
      start * rowHeight, columns.length + 1));
  }
  for (let row = start; row < end; row += 1) {
    fragment.appendChild(buildDrillFlatRow(
      drillDisplaySnapshot[row], row, columns, state.offsets));
  }
  if (end < rowCount) {
    fragment.appendChild(buildDrillFlatSpacer(
      (rowCount - end) * rowHeight, columns.length + 1));
  }
  tbody.replaceChildren(fragment);
  applyDrillSelection();
}

function scheduleDrillFlatBody() {
  if (drillTreeState.density !== "flat" || !drillFlatState) return;
  if (drillFlatFrame) return;
  drillFlatFrame = requestAnimationFrame(() => {
    drillFlatFrame = 0;
    renderDrillFlatBody(false);
  });
}

// The search box filters 10k rows. Keep the input responsive, then re-render
// once the user pauses; flat mode never needs the tree expansion above.
const drillSearchDebounced = flatDebounce(() => {
  if (drillTreeState.density === "flat"
      || drillTreeState.query.trim().length < 2
      || drillCachedHierarchyComplete()) {
    renderDrillTable();
    return;
  }
  void expandDrillAll();
}, 140);

function ensureDrillCellVisible(row, col) {
  if (drillTreeState.density !== "flat" || !drillFlatState) return false;
  const state = drillFlatState;
  if (!state.rowCount) return false;
  const host = state.host;
  const rowHeight = state.rowHeight || DRILL_FLAT_ROW_HEIGHT;
  const headerHeight = state.headerHeight || DRILL_FLAT_HEADER_HEIGHT;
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
    renderDrillFlatBody(true);
  }
  return moved;
}

function selectDrillRow(row, extend = false) {
  drillGrid.selectRow(row, extend);
}

function selectDrillColumn(column, extend = false) {
  drillGrid.selectColumn(column, extend);
}

function wireDrillScrollSnap() {
  const host = $("dgrid");
  if (!host || host.dataset.snapWired === "1") return;
  host.dataset.snapWired = "1";
  let timer = null;
  host.addEventListener("scroll", () => {
    scheduleDrillFlatBody();
    if (drillTreeState.density === "flat") return;
    if (timer) clearTimeout(timer);
    timer = setTimeout(() => snapDrillScroll(host), 140);
  }, { passive: true });
}

// Snap horizontal scrolling to column boundaries so a partially hidden
// column never leaves half a header or half a number against the pinned edge.
function snapDrillScroll(host) {
  if (drillTreeState.density === "flat") return;
  const table = host.querySelector("table.drill-table");
  if (!table) return;
  const cells = [...table.querySelectorAll("thead .dgrid-col-row th")];
  if (cells.length < 4) return;
  const max = host.scrollWidth - host.clientWidth;
  if (max <= 1) return;
  const sticky = cells[0].offsetWidth + cells[1].offsetWidth;
  const boundaries = [0];
  let cumulative = sticky;
  for (let i = 2; i < cells.length; i += 1) {
    boundaries.push(Math.min(max, cumulative - sticky));
    cumulative += cells[i].offsetWidth;
  }
  boundaries.push(max);
  const current = host.scrollLeft;
  const target = boundaries.reduce((best, value) =>
    Math.abs(value - current) < Math.abs(best - current) ? value : best, boundaries[0]);
  if (Math.abs(target - current) > 1) host.scrollLeft = target;
}

async function toggleDrillRow(row) {
  if (!row.has_children) return;
  const key = drillNodeKey(row.level, row.code);
  if (drillTreeState.expanded.has(key)) {
    cancelDrillExpansion();
    drillTreeState.expanded.delete(key);
    renderDrillTable();
    return;
  }
  if (drillTreeState.children.has(key)) {
    drillTreeState.expanded.add(key);
    renderDrillTable();
    return;
  }
  const pageId = pageRequestId;
  drillTreeState.loading.add(key);
  renderDrillTable();
  try {
    await loadDrillChildren(row);
    if (pageId !== pageRequestId) return;
    drillTreeState.expanded.add(key);
  } catch (err) {
    showToast(`Could not expand ${row.name}: ${err.message}`);
  } finally {
    drillTreeState.loading.delete(key);
    if (pageId === pageRequestId) renderDrillTable();
  }
}

// Fallback for a backend without the bulk tree endpoint: load children one
// level at a time. Kept for compatibility; the normal path fetches once.
async function expandDrillAllBatched(controller, cancelled) {
  for (let pass = 0; pass < 2; pass += 1) {
    if (cancelled()) return;
    const rows = flattenDrillRows();
    const pending = rows.filter((row) => row.has_children
      && !drillTreeState.expanded.has(drillNodeKey(row.level, row.code))
      && !drillTreeState.children.has(drillNodeKey(row.level, row.code)));
    if (!pending.length) break;
    for (let i = 0; i < pending.length; i += 4) {
      await Promise.all(pending.slice(i, i + 4)
        .map((row) => loadDrillChildren(row, controller.signal)));
      if (cancelled()) return;
    }
    for (const row of pending) {
      drillTreeState.expanded.add(drillNodeKey(row.level, row.code));
    }
    renderDrillTable();
  }
  if (cancelled()) return;
  for (const row of flattenDrillRows()) {
    if (row.has_children) {
      drillTreeState.expanded.add(drillNodeKey(row.level, row.code));
    }
  }
  renderDrillTable();
}

async function expandDrillAll() {
  if (drillTreeState.density === "flat") return;
  const pageId = pageRequestId;
  drillTreeState.expandController?.abort();
  const run = ++drillTreeState.expandRun;
  const controller = new AbortController();
  drillTreeState.expanding = true;
  drillTreeState.expandController = controller;
  syncDrillDensityButtons();
  const cancelled = () => run !== drillTreeState.expandRun
    || pageId !== pageRequestId;
  try {
    // One bulk request replaces the old 48 level requests; every level request
    // rebuilt the 190k-row aggregation and made Expand all take tens of seconds.
    const tree = await fetchJSON(
      `/api/hierarchy-drill/tree?${drillFlatParams()}`,
      { signal: controller.signal });
    if (cancelled()) return;
    for (const [key, payload] of Object.entries(tree.levels || {})) {
      drillTreeState.children.set(key, payload);
    }
    let changed = true;
    while (changed) {
      changed = false;
      for (const row of flattenDrillRows()) {
        const key = drillNodeKey(row.level, row.code);
        if (row.has_children && !drillTreeState.expanded.has(key)) {
          drillTreeState.expanded.add(key);
          changed = true;
        }
      }
    }
    renderDrillTable();
  } catch (err) {
    if (err?.name === "AbortError") return;
    try {
      await expandDrillAllBatched(controller, cancelled);
    } catch (batchErr) {
      if (batchErr?.name !== "AbortError" && run === drillTreeState.expandRun) {
        showToast(`Could not expand the hierarchy: ${batchErr.message}`);
      }
    }
  } finally {
    if (run === drillTreeState.expandRun) {
      drillTreeState.expanding = false;
      drillTreeState.expandController = null;
      syncDrillDensityButtons();
    }
  }
}

function collapseDrillAll() {
  if (drillTreeState.density === "flat") return;
  // Cancel a running Expand all first; otherwise its pending batches would
  // re-add the nodes we are about to collapse (the old code could look stuck
  // for the whole expansion, tens of seconds on a cold cache).
  cancelDrillExpansion();
  drillTreeState.expanded.clear();
  drillTreeState.query = "";
  if ($("drill-search")) $("drill-search").value = "";
  renderDrillTable();
}

async function loadLeaguePage(level = "advisor") {
  setLayout({ custom: true, fromTo: false });
  const requestId = ++pageRequestId;
  $("custom-page").innerHTML = `<div class="person-picker card"><label>League
    <select id="league-level"><option value="advisor">Advisors</option>
    <option value="branch">Branches</option></select></label></div>
    <section id="league-top3" class="comparison-grid" aria-label="Top 3" hidden></section>
    <div class="league-rules card" id="league-rules"></div>
    <section class="card"><div class="card-head"><div><h2>Champions League</h2>
    <div class="card-sub">Qualified leaders first; non-qualified entries remain explainable</div></div></div>
    <div id="league-table" class="table-wrap"></div></section>`;
  $("league-level").value = level;
  $("league-level").onchange = () => loadLeaguePage($("league-level").value);
  try {
    const payload = await fetchJSON(`/api/league?${temporalParams({ level })}`);
    if (requestId !== pageRequestId) return;
    $("page-subtitle").textContent = contextText(payload.reporting_context) + scopeNote();
    const rules = payload.rules;
    const rulesEl = $("league-rules");
    rulesEl.textContent = "";
    const boldScore = document.createElement("b");
    boldScore.textContent = "Transparent score:";
    rulesEl.append(
      boldScore,
      document.createTextNode(
        ` attainment ${rules.weights.attainment}% · PMTD growth ${rules.weights["PMTD growth"]}% · ` +
        `quality ${rules.weights.quality}% · activity ${rules.weights.activity}%  `),
    );
    const boldElig = document.createElement("b");
    boldElig.textContent = "Eligibility:";
    rulesEl.append(
      boldElig,
      document.createTextNode(
        ` ≥${rules.minimum_sales} sales, quality ≥${rules.minimum_quality}, ` +
        `attainment capped at ${rules.attainment_cap}%.`),
    );
    renderLeagueTop3(payload);
    renderTable($("league-table"), payload.columns, payload.rows, `league:${level}`);
  } catch (err) {
    if (requestId !== pageRequestId) return;
    showNotice(`Could not load Champions League: ${err.message}`);
  }
}

// Top 3 in the same quiet card language as the Daily performance comparisons:
// no medals, no colours — just rank, score and who holds it.
function renderLeagueTop3(payload) {
  const grid = $("league-top3");
  if (!grid) return;
  grid.innerHTML = "";
  const cols = payload.columns || [];
  const colIdx = (key) => cols.findIndex((c) => c.key === key);
  const iName = colIdx("name");
  const iScore = colIdx("score");
  const iElig = colIdx("eligible");
  const iAtt = colIdx("attainment");
  const top = (payload.rows || []).slice(0, 3);
  if (!top.length) {
    grid.hidden = true;
    return;
  }
  grid.hidden = false;
  top.forEach((row, i) => {
    const card = document.createElement("article");
    card.className = "comparison-card card";
    const codeEl = document.createElement("div");
    codeEl.className = "comparison-code";
    codeEl.textContent = `Rank ${i + 1}`;
    const valueEl = document.createElement("div");
    valueEl.className = "comparison-value";
    valueEl.textContent = `${formatNumber(Number(row[iScore]), 2)} pts`;
    const nameEl = document.createElement("div");
    nameEl.className = "card-sub";
    nameEl.textContent = String(row[iName]);
    const stateEl = document.createElement("div");
    stateEl.className = "card-sub";
    stateEl.textContent = row[iElig] === true
      ? `Qualified · attainment ${Number(row[iAtt]).toFixed(2)}%`
      : `Not qualified · attainment ${Number(row[iAtt]).toFixed(2)}%`;
    card.append(codeEl, valueEl, nameEl, stateEl);
    grid.appendChild(card);
  });
}

async function loadQualityPage() {
  setLayout({ custom: true, fromTo: false });
  const requestId = ++pageRequestId;
  try {
    const payload = await fetchJSON(`/api/quality?${temporalParams()}`);
    if (requestId !== pageRequestId) return;
    $("page-subtitle").textContent = contextText(payload.reporting_context);
    $("custom-page").innerHTML = `<div class="quality-banner status-${payload.overall_status.toLowerCase()}">
      Reporting gate: ${payload.overall_status}</div><div class="quality-grid">${payload.checks.map((check) =>
        `<article class="card quality-check status-${check.status.toLowerCase()}">
          <div class="quality-status">${check.status}</div><h2>${escAttr(check.label)}</h2>
          <div class="quality-value">${escAttr(String(check.value))}</div>
          <div class="card-sub">${escAttr(check.detail)}</div></article>`).join("")}</div>`;
  } catch (err) {
    if (requestId !== pageRequestId) return;
    showNotice(`Could not load data quality: ${err.message}`);
  }
}

/* ------------------------------------------------------- progress gallery */

const PROGRESS_METHOD_KEY = "mis.progressMethod.v1";
const PROGRESS_SAMPLES = [
  { label: "Below plan", value: 82.6 },
  { label: "Watch", value: 97.4 },
  { label: "On plan", value: 104.8 },
];

const progressLabState = {
  method: "battery",
  rows: [],
  total: null,
};

function progressLabNumeric(value) {
  if (value === null || value === undefined || value === "") return null;
  const numeric = Number(value);
  return Number.isFinite(numeric) ? numeric : null;
}

function progressLabText(value) {
  const numeric = progressLabNumeric(value);
  return numeric === null ? "—" : `${decimalFormatter(1).format(numeric)}%`;
}

function progressLabTone(value) {
  const numeric = progressLabNumeric(value);
  if (numeric === null) return "neutral";
  if (numeric >= 100) return "good";
  if (numeric >= 95) return "warning";
  return "critical";
}

function progressLabStatus(value) {
  return DRILL_STATUS_LABELS[progressLabTone(value)] || "—";
}

function progressLabClamp(value, max = 100) {
  const numeric = progressLabNumeric(value);
  if (numeric === null) return 0;
  return Math.max(0, Math.min(max, numeric));
}

function progressLabMethod(id) {
  return PROGRESS_METHODS.find((method) => method.id === id) || PROGRESS_METHODS[0];
}

function progressLabWrap(methodId, value, plot, options = {}) {
  const method = progressLabMethod(methodId);
  const wrap = document.createElement("span");
  wrap.className = `pg-visual pg-visual-${method.id} is-${progressLabTone(value)}`;
  wrap.title = `${method.label}: ${progressLabText(value)} · ${progressLabStatus(value)}`;
  if (options.withNumber === false) {
    wrap.appendChild(plot);
    return wrap;
  }
  plot.classList.add("pg-graphic");
  plot.setAttribute("aria-hidden", "true");
  const text = document.createElement("span");
  text.className = "pg-value";
  text.textContent = progressLabText(value);
  wrap.append(plot, text);
  return wrap;
}

// Each treatment is a small DOM renderer, so the gallery and the live table
// share one definition. Add a method here and it appears in both places.
const PROGRESS_METHODS = [
  {
    id: "battery", label: "Battery", tag: "Dense",
    description: "Cell outline with a terminal cap; the fill is the percentage.",
    bestFor: "Dense table cells and print.",
    draw(value) {
      const plot = document.createElement("span");
      plot.className = "pg-battery-shell";
      const fill = document.createElement("i");
      fill.style.width = `${progressLabClamp(value)}%`;
      plot.appendChild(fill);
      return progressLabWrap("battery", value, plot);
    },
  },
  {
    id: "bar", label: "Solid bar", tag: "Linear",
    description: "One filled track, clamped at 100%; the number keeps any over-target detail.",
    bestFor: "Rankings and compact dashboards.",
    draw(value) {
      const plot = document.createElement("span");
      plot.className = "pg-track";
      const fill = document.createElement("i");
      fill.style.width = `${progressLabClamp(value)}%`;
      plot.appendChild(fill);
      return progressLabWrap("bar", value, plot);
    },
  },
  {
    id: "segments", label: "Segmented bar", tag: "Stepped",
    description: "Ten equal blocks. The fill follows the nearest completed tenth.",
    bestFor: "Coarse bands and quick scanning.",
    draw(value) {
      const plot = document.createElement("span");
      plot.className = "pg-segments";
      const filled = Math.floor(progressLabClamp(value) / 10);
      for (let index = 0; index < 10; index += 1) {
        const block = document.createElement("i");
        if (index < filled) block.className = "is-on";
        plot.appendChild(block);
      }
      return progressLabWrap("segments", value, plot);
    },
  },
  {
    id: "dots", label: "Dot matrix", tag: "Discrete",
    description: "Ten dots instead of a bar — a lighter mark that still shows position.",
    bestFor: "Quiet status columns.",
    draw(value) {
      const plot = document.createElement("span");
      plot.className = "pg-dots";
      const filled = Math.floor(progressLabClamp(value) / 10);
      for (let index = 0; index < 10; index += 1) {
        const dot = document.createElement("i");
        if (index < filled) dot.className = "is-on";
        plot.appendChild(dot);
      }
      return progressLabWrap("dots", value, plot);
    },
  },
  {
    id: "signal", label: "Signal bars", tag: "Ranked",
    description: "Four ascending bars; the lit count reads like a signal-strength icon.",
    bestFor: "Rounded, non-numeric summaries.",
    draw(value) {
      const plot = document.createElement("span");
      plot.className = "pg-signal";
      const lit = Math.min(4, Math.floor(progressLabClamp(value) / 25));
      for (let index = 0; index < 4; index += 1) {
        const bar = document.createElement("i");
        if (index < lit) bar.className = "is-on";
        plot.appendChild(bar);
      }
      return progressLabWrap("signal", value, plot);
    },
  },
  {
    id: "ring", label: "Ring", tag: "Compact",
    description: "A circular sweep around the cell; useful where height is limited.",
    bestFor: "KPI tiles and card headers.",
    draw(value) {
      const plot = document.createElement("span");
      plot.className = "pg-ring";
      plot.innerHTML = `<svg viewBox="0 0 32 32" role="presentation">
        <circle cx="16" cy="16" r="12" fill="none"
          stroke="var(--panel-3)" stroke-width="4"/>
        <circle cx="16" cy="16" r="12" fill="none"
          stroke="var(--pg-color)" stroke-width="4" pathLength="100"
          stroke-dasharray="${progressLabClamp(value)} 100"
          stroke-linecap="round" transform="rotate(-90 16 16)"/>
      </svg>`;
      return progressLabWrap("ring", value, plot);
    },
  },
  {
    id: "gauge", label: "Gauge", tag: "Angular",
    description: "A semi-circular arc; the same sweep as the ring with a wider footprint.",
    bestFor: "Headline KPIs and summary tiles.",
    draw(value) {
      const plot = document.createElement("span");
      plot.className = "pg-gauge";
      plot.innerHTML = `<svg viewBox="0 0 64 36" role="presentation">
        <path d="M7 32 A 25 25 0 0 1 57 32" fill="none"
          stroke="var(--panel-3)" stroke-width="7" stroke-linecap="round"/>
        <path d="M7 32 A 25 25 0 0 1 57 32" fill="none"
          stroke="var(--pg-color)" stroke-width="7" pathLength="100"
          stroke-dasharray="${progressLabClamp(value)} 100" stroke-linecap="round"/>
      </svg>`;
      return progressLabWrap("gauge", value, plot);
    },
  },
  {
    id: "bullet", label: "Bullet", tag: "Target",
    description: "Actual bar plus a 100% target tick on a 0–120% track.",
    bestFor: "Actual-versus-plan comparisons.",
    draw(value) {
      const plot = document.createElement("span");
      plot.className = "pg-track pg-bullet-track";
      const fill = document.createElement("i");
      fill.style.width = `${progressLabClamp(value, 120) / 120 * 100}%`;
      const target = document.createElement("b");
      target.className = "pg-target";
      plot.append(fill, target);
      return progressLabWrap("bullet", value, plot);
    },
  },
  {
    id: "heat", label: "Heat tile", tag: "Colour",
    description: "A tinted tile with the status word and the number inside it.",
    bestFor: "Exception lists and status-first views.",
    draw(value) {
      const plot = document.createElement("span");
      plot.className = "pg-heat";
      const number = document.createElement("b");
      number.textContent = progressLabText(value);
      const label = document.createElement("span");
      label.textContent = progressLabStatus(value);
      plot.append(number, label);
      return progressLabWrap("heat", value, plot, { withNumber: false });
    },
  },
  {
    id: "threshold", label: "Threshold band", tag: "Zoned",
    description: "Red, amber and green zones with a marker at the actual value.",
    bestFor: "Where the threshold matters more than the exact fill.",
    draw(value) {
      const plot = document.createElement("span");
      plot.className = "pg-threshold";
      for (const zone of ["critical", "warning", "good"]) {
        const band = document.createElement("span");
        band.className = `pg-zone-${zone}`;
        plot.appendChild(band);
      }
      const marker = document.createElement("i");
      marker.className = "pg-marker";
      marker.style.left = `${progressLabClamp(value, 120) / 120 * 100}%`;
      plot.appendChild(marker);
      return progressLabWrap("threshold", value, plot);
    },
  },
  {
    id: "status", label: "Status chip", tag: "Text",
    description: "A labelled pill plus the number — the full status without relying on hue.",
    bestFor: "Colour-blind safe summaries.",
    draw(value) {
      const wrap = document.createElement("span");
      wrap.className = `pg-visual pg-visual-status is-${progressLabTone(value)}`;
      wrap.title = `Status chip: ${progressLabText(value)} · ${progressLabStatus(value)}`;
      const chip = document.createElement("span");
      chip.className = "pg-status";
      chip.textContent = progressLabStatus(value);
      const number = document.createElement("span");
      number.className = "pg-value";
      number.textContent = progressLabText(value);
      wrap.append(chip, number);
      return wrap;
    },
  },
  {
    id: "thermo", label: "Thermometer", tag: "Vertical",
    description: "A vertical fill with a bulb; the smallest footprint when width is scarce.",
    bestFor: "Narrow columns and mobile cards.",
    draw(value) {
      const plot = document.createElement("span");
      plot.className = "pg-thermo";
      const fill = document.createElement("i");
      fill.style.height = `${progressLabClamp(value)}%`;
      const bulb = document.createElement("b");
      bulb.className = "pg-thermo-bulb";
      plot.append(fill, bulb);
      return progressLabWrap("thermo", value, plot);
    },
  },
];

function savedProgressMethod() {
  try {
    const saved = localStorage.getItem(PROGRESS_METHOD_KEY);
    return PROGRESS_METHODS.some((method) => method.id === saved) ? saved : "battery";
  } catch {
    return "battery";
  }
}

function setProgressLabMethod(id) {
  const method = progressLabMethod(id);
  progressLabState.method = method.id;
  try { localStorage.setItem(PROGRESS_METHOD_KEY, method.id); } catch { /* private mode */ }
  const select = $("progress-method-select");
  if (select) select.value = method.id;
  document.querySelectorAll("#progress-gallery .pg-card").forEach((card) => {
    card.classList.toggle("is-active", card.dataset.method === method.id);
  });
  renderProgressLabPreview();
}

function appendProgressLabRow(tbody, row, method, isTotal = false) {
  const tr = document.createElement("tr");
  if (isTotal) tr.className = "is-total";
  const nameCell = document.createElement("td");
  const name = document.createElement("span");
  name.className = "pg-entity";
  name.textContent = isTotal ? "Total in scope" : (row.name || "—");
  nameCell.appendChild(name);
  const detail = isTotal ? "All regions visible to you" : row.subtitle;
  if (detail) {
    const small = document.createElement("small");
    small.textContent = detail;
    nameCell.appendChild(small);
  }
  tr.appendChild(nameCell);
  for (const key of ["amount", "plan"]) {
    const cell = document.createElement("td");
    cell.className = "num pg-optional";
    cell.textContent = formatValue(row[key], "eur");
    tr.appendChild(cell);
  }
  const progressCell = document.createElement("td");
  progressCell.className = "num pg-progress-cell";
  progressCell.appendChild(method.draw(row.attainment));
  tr.appendChild(progressCell);
  tbody.appendChild(tr);
}

function renderProgressLabPreview() {
  const tbody = $("progress-preview-body");
  if (!tbody) return;
  const method = progressLabMethod(progressLabState.method);
  tbody.innerHTML = "";
  for (const row of progressLabState.rows) {
    appendProgressLabRow(tbody, row, method);
  }
  if (progressLabState.total) {
    appendProgressLabRow(tbody, progressLabState.total, method, true);
  }
  if (!progressLabState.rows.length) {
    const empty = document.createElement("tr");
    const cell = document.createElement("td");
    cell.colSpan = 4;
    cell.className = "empty";
    cell.textContent = "No regions are visible in the current scope and period.";
    empty.appendChild(cell);
    tbody.appendChild(empty);
  }
  wireSimpleTable(tbody.closest("table"));
}

function renderProgressLabGallery() {
  const gallery = $("progress-gallery");
  if (!gallery) return;
  gallery.innerHTML = "";
  PROGRESS_METHODS.forEach((method, index) => {
    const card = document.createElement("article");
    card.className = "pg-card" + (method.id === progressLabState.method ? " is-active" : "");
    card.dataset.method = method.id;
    card.innerHTML = `<div class="pg-card-head">
        <span class="pg-index">${String(index + 1).padStart(2, "0")}</span>
        <div class="pg-card-title"><h3>${escAttr(method.label)}</h3>
          <span class="pg-tag">${escAttr(method.tag)}</span></div>
      </div>
      <p class="pg-desc">${escAttr(method.description)}</p>
      <div class="pg-samples"></div>
      <div class="pg-card-foot">
        <span class="pg-best">${escAttr(method.bestFor)}</span>
        <button class="btn pg-use" type="button">Preview</button>
      </div>`;
    const samples = card.querySelector(".pg-samples");
    for (const sample of PROGRESS_SAMPLES) {
      const row = document.createElement("div");
      row.className = "pg-sample";
      const label = document.createElement("span");
      label.className = "pg-sample-label";
      label.textContent = sample.label;
      row.append(label, method.draw(sample.value));
      samples.appendChild(row);
    }
    card.querySelector(".pg-use").addEventListener("click", () => {
      setProgressLabMethod(method.id);
      $("progress-preview").scrollIntoView({ behavior: "smooth", block: "start" });
    });
    gallery.appendChild(card);
  });
}

function renderProgressGallery() {
  const page = $("custom-page");
  $("page-subtitle").textContent =
    `Twelve ways to show plan attainment · ${monthLabel(state.from)} – ${monthLabel(state.to)}`
    + scopeNote();
  page.innerHTML = `<section class="card progress-preview" id="progress-preview">
      <div class="card-head">
        <div><h2>Live preview</h2>
          <div class="card-sub" id="progress-preview-sub"></div></div>
        <label class="pg-picker" for="progress-method-select">Method
          <select id="progress-method-select"></select></label>
      </div>
      <div class="table-wrap">
        <table class="pg-table">
          <thead><tr><th>Region</th><th class="num pg-optional">Booked</th>
            <th class="num pg-optional">Plan</th><th class="num">Progress</th></tr></thead>
          <tbody id="progress-preview-body"></tbody>
        </table>
      </div>
    </section>
    <section class="pg-section">
      <div class="pg-section-head">
        <div><h2>Method gallery</h2>
          <p>Illustrative samples: 82.6% below plan, 97.4% in the watch band,
            104.8% on plan. Every treatment keeps the number visible and uses the
            same 95 / 100 thresholds.</p></div>
        <div class="pg-legend" aria-label="Progress status thresholds">
          <span class="dstatus dstatus-critical">Below plan &lt; 95%</span>
          <span class="dstatus dstatus-warning">Watch 95–99.9%</span>
          <span class="dstatus dstatus-good">On plan ≥ 100%</span>
        </div>
      </div>
      <div class="pg-gallery" id="progress-gallery"></div>
    </section>`;
  $("progress-preview-sub").textContent =
    "Live region attainment from the hierarchy drill; the selected method changes presentation only.";
  const select = $("progress-method-select");
  select.innerHTML = PROGRESS_METHODS.map((method) =>
    `<option value="${escAttr(method.id)}">${escAttr(method.label)}</option>`).join("");
  select.value = progressLabState.method;
  select.addEventListener("change", () => setProgressLabMethod(select.value));
  renderProgressLabPreview();
  renderProgressLabGallery();
}

async function loadProgressGalleryPage() {
  setLayout({ custom: true, fromTo: true });
  const requestId = ++pageRequestId;
  const page = $("custom-page");
  progressLabState.method = savedProgressMethod();
  $("page-subtitle").textContent =
    "Twelve visual treatments for the same plan-attainment signal.";
  page.innerHTML = `<div class="empty">Loading progress gallery…</div>`;
  try {
    const payload = await fetchJSON(`/api/hierarchy-drill?${drillTreeParams("region", null)}`);
    if (requestId !== pageRequestId) return;
    progressLabState.rows = (payload.rows || []).map((row) => ({
      name: row.name,
      subtitle: row.subtitle,
      amount: row.cells?.amount,
      plan: row.cells?.plan,
      attainment: row.cells?.attainment,
    }));
    progressLabState.total = payload.total?.cells || null;
    renderProgressGallery();
  } catch (err) {
    if (requestId !== pageRequestId) return;
    showNotice(`Could not load the progress gallery: ${err.message}`,
      () => loadProgressGalleryPage());
    renderError(page, "Progress gallery unavailable.", () => loadProgressGalleryPage());
  }
}

/* ------------------------------------------------------- sales ledger */

function ledgerParams(extra) {
  const p = new URLSearchParams(extra || {});
  if (state.from) p.set("from", state.from);
  if (state.to) p.set("to", state.to);
  if (state.asOf) p.set("as_of", state.asOf);
  p.set("attribution", state.attribution);
  if (ledgerState.q) p.set("q", ledgerState.q);
  if (ledgerState.group) p.set("group", ledgerState.group);
  if (ledgerState.channel) p.set("channel", ledgerState.channel);
  if (ledgerState.status) p.set("status", ledgerState.status);
  p.set("sort", ledgerState.sort);
  p.set("dir", ledgerState.dir);
  p.set("page", ledgerState.page);
  p.set("page_size", ledgerState.pageSize);
  return p;
}

async function loadLedgerPage() {
  setLayout({ custom: true });
  const requestId = ++pageRequestId;
  $("page-subtitle").textContent = "Full sales detail — server-side pagination and filtering";
  try {
    const first = await fetchJSON("/api/ledger?" + ledgerParams());
    if (requestId !== pageRequestId) return;
    renderLedger(first);
  } catch (err) {
    if (requestId !== pageRequestId) return;
    showNotice(`Could not load the sales ledger: ${err.message}`);
    $("custom-page").innerHTML = "";
  }
}

function ledgerHasFilters() {
  return Boolean(ledgerState.q || ledgerState.group || ledgerState.channel || ledgerState.status);
}

function fillSelect(sel, values, current) {
  sel.innerHTML = "";
  const none = document.createElement("option");
  none.value = "";
  none.textContent = "All";
  sel.appendChild(none);
  for (const v of values) {
    const opt = document.createElement("option");
    opt.value = v;
    opt.textContent = v;
    sel.appendChild(opt);
  }
  sel.value = current || "";
}

function renderLedger(payload) {
  const page = $("custom-page");
  page.innerHTML = `
    <div class="ledger-toolbar">
      <input id="ledger-q" class="ledger-search" type="search"
             placeholder="Search customer, branch, advisor, product, status…"
             value="${escAttr(ledgerState.q)}">
      <label>Product group <select id="ledger-group"></select></label>
      <label>Channel <select id="ledger-channel"></select></label>
      <label>Status <select id="ledger-status"></select></label>
      <label>Rows <select id="ledger-size">
        <option value="25">25</option><option value="50">50</option>
        <option value="100">100</option><option value="200">200</option>
      </select></label>
      <span class="ledger-exports" id="ledger-export"></span>
      ${ledgerHasFilters() ? '<button class="btn small" id="ledger-clear" type="button" title="Reset search and filters">Clear filters</button>' : ''}
    </div>
    <div class="card">
      <div class="table-wrap ledger-table" id="ledger-table"></div>
      <div class="ledger-foot">
        <span id="ledger-info"></span>
        <div class="pager">
          <button class="btn small" id="pg-first" type="button">First</button>
          <button class="btn small" id="pg-prev" type="button">Prev</button>
          <span id="ledger-pages"></span>
          <button class="btn small" id="pg-next" type="button">Next</button>
          <button class="btn small" id="pg-last" type="button">Last</button>
        </div>
      </div>
    </div>`;

  fillSelect($("ledger-group"), payload.filters.groups, ledgerState.group);
  fillSelect($("ledger-channel"), payload.filters.channels, ledgerState.channel);
  fillSelect($("ledger-status"), payload.filters.statuses, ledgerState.status);
  $("ledger-size").value = String(ledgerState.pageSize);

  const q = $("ledger-q");
  clearTimeout(ledgerState.qTimer);
  q.addEventListener("input", () => {
    clearTimeout(ledgerState.qTimer);
    ledgerState.q = q.value.trim();
    ledgerState.page = 1;
    ledgerState.qTimer = setTimeout(() => {
      fetchLedgerPage().catch((err) => showNotice(`Search failed: ${err.message}`));
    }, 300);
  });
  q.addEventListener("keydown", (e) => {
    if (e.key === "Escape" && ledgerState.q) {
      q.value = "";
      ledgerState.q = "";
      ledgerState.page = 1;
      loadLedgerPage();
    }
  });
  const clear = $("ledger-clear");
  if (clear) {
    clear.onclick = () => {
      ledgerState.q = "";
      ledgerState.group = "";
      ledgerState.channel = "";
      ledgerState.status = "";
      ledgerState.page = 1;
      loadLedgerPage();
    };
  }
  $("ledger-group").onchange = () => { ledgerState.group = $("ledger-group").value; ledgerState.page = 1; fetchLedgerPage(); };
  $("ledger-channel").onchange = () => { ledgerState.channel = $("ledger-channel").value; ledgerState.page = 1; fetchLedgerPage(); };
  $("ledger-status").onchange = () => { ledgerState.status = $("ledger-status").value; ledgerState.page = 1; fetchLedgerPage(); };
  $("ledger-size").onchange = () => {
    ledgerState.pageSize = parseInt($("ledger-size").value, 10);
    ledgerState.page = 1;
    fetchLedgerPage();
  };

  $("pg-first").onclick = () => { ledgerState.page = 1; fetchLedgerPage(); };
  $("pg-prev").onclick = () => { ledgerState.page = Math.max(1, ledgerState.page - 1); fetchLedgerPage(); };
  $("pg-next").onclick = () => { ledgerState.page = Math.min(payload.pages, ledgerState.page + 1); fetchLedgerPage(); };
  $("pg-last").onclick = () => { ledgerState.page = payload.pages; fetchLedgerPage(); };

  renderLedgerTable(payload);
}

function escAttr(s) {
  return String(s).replace(/&/g, "&amp;").replace(/"/g, "&quot;")
    .replace(/</g, "&lt;").replace(/>/g, "&gt;");
}

async function fetchLedgerPage() {
  const pageId = pageRequestId;
  const requestId = ++ledgerRequestId;
  try {
    const payload = await fetchJSON("/api/ledger?" + ledgerParams());
    if (requestId !== ledgerRequestId || pageId !== pageRequestId) return;
    renderLedgerTable(payload);
  } catch (err) {
    if (requestId !== ledgerRequestId || pageId !== pageRequestId) return;
    showNotice(`Could not load the sales ledger: ${err.message}`);
  }
}

function renderLedgerTable(payload) {
  // keep the URL shareable and the last-used filters persisted
  if (state.page === "ledger") syncUrl();
  // export links always reflect the current filters
  const exportHost = $("ledger-export");
  if (exportHost) {
    const params = ledgerParams();
    const href = (layout) => {
      const query = new URLSearchParams(params);
      query.set("layout", layout);
      return "/api/ledger/export/xlsb?" + query;
    };
    renderExportControl(exportHost, [
      {
        label: "XLSB",
        description: "Styled report — mirrors the ledger",
        href: href("report"),
        title: "Export the filtered ledger to XLSB with report styling",
      },
      {
        label: "XLSB simple",
        description: "Plain filterable table",
        href: href("simple"),
        title: "Export the filtered ledger to XLSB as a plain filterable table",
      },
    ]);
  }
  const container = $("ledger-table");
  container.innerHTML = "";
  container.tabIndex = 0;
  container.setAttribute("role", "region");
  container.setAttribute("aria-label", "Sales ledger scrollable table");
  const columns = payload.columns;
  const rows = payload.rows;
  if (!rows.length) {
    container.innerHTML = `<div class="empty">No rows match the current filters.</div>`;
    $("ledger-info").textContent = `0 of ${fmtInt.format(payload.total)} rows`;
    return;
  }
  const table = document.createElement("table");
  table.className = "grid";
  table.tabIndex = 0;
  table.setAttribute("aria-label", "Sales ledger");
  const thead = document.createElement("thead");
  const trh = document.createElement("tr");
  columns.forEach((c, i) => {
    const th = document.createElement("th");
    th.scope = "col";
    th.className = c.fmt === "str" ? "" : "num";
    th.tabIndex = 0;
    th.dataset.col = String(i);
    const active = ledgerState.sort === c.key;
    th.setAttribute("aria-sort", active ? (ledgerState.dir === "asc" ? "ascending" : "descending") : "none");
    const arrow = active ? (ledgerState.dir === "asc" ? " ▲" : " ▼") : "";
    const labelEl = document.createElement("span");
    labelEl.textContent = c.label;
    th.appendChild(labelEl);
    const arrowEl = document.createElement("span");
    arrowEl.className = "arrow";
    arrowEl.setAttribute("aria-hidden", "true");
    arrowEl.textContent = arrow;
    th.appendChild(arrowEl);
    const toggleLedgerSort = () => {
      if (active) {
        ledgerState.dir = ledgerState.dir === "asc" ? "desc" : "asc";
      } else {
        ledgerState.sort = c.key;
        ledgerState.dir = c.key === "sale_date" ? "desc" : "asc";
      }
      ledgerState.page = 1;
      fetchLedgerPage().catch((err) => showNotice(`Sort failed: ${err.message}`));
    };
    th.addEventListener("click", toggleLedgerSort);
    th.addEventListener("keydown", (e) => {
      if (e.key === "Enter" || e.key === " ") {
        e.preventDefault();
        toggleLedgerSort();
      }
    });
    trh.appendChild(th);
  });
  thead.appendChild(trh);
  table.appendChild(thead);

  const tbody = document.createElement("tbody");
  rows.forEach((row, rowIndex) => {
    const tr = document.createElement("tr");
    tr.dataset.row = String(rowIndex);
    row.forEach((v, i) => {
      const td = document.createElement("td");
      const numeric = columns[i].fmt !== "str";
      td.className = numeric ? "num" : "";
      if (numeric && typeof v === "number" && v < 0) td.className += " neg";
      td.textContent = formatValue(v, columns[i].fmt);
      td.dataset.row = String(rowIndex);
      td.dataset.col = String(i);
      td.dataset.fmt = columns[i].fmt || "str";
      td.dataset.copy = v === null || v === undefined ? "" : String(v);
      tr.appendChild(td);
    });
    tbody.appendChild(tr);
  });
  table.appendChild(tbody);
  container.appendChild(table);
  wireSimpleTable(table, { columns });

  const from = (payload.page - 1) * payload.page_size + 1;
  const to = from + rows.length - 1;
  $("ledger-info").textContent =
    `${fmtInt.format(from)}–${fmtInt.format(to)} of ${fmtInt.format(payload.total)} rows`;
  $("ledger-pages").textContent = `Page ${payload.page} of ${fmtInt.format(payload.pages)}`;
  $("pg-first").disabled = payload.page <= 1;
  $("pg-prev").disabled = payload.page <= 1;
  $("pg-next").disabled = payload.page >= payload.pages;
  $("pg-last").disabled = payload.page >= payload.pages;
}

/* ------------------------------------------------------ advisor panels */

async function loadAdvisorsPage() {
  setLayout({ charts: true, custom: true, fromTo: false });
  const requestId = ++pageRequestId;
  $("page-subtitle").textContent = "Select an advisor to see their profile, scores and ratings";
  const page = $("custom-page");
  page.innerHTML = `
    <div class="person-picker card">
      <label>Advisor
        <select id="advisor-select" class="person-select"></select>
      </label>
      <label class="check"><input type="checkbox" id="advisor-active" checked> Active only</label>
    </div>
    <div id="advisor-panel"></div>`;
  try {
    const data = await fetchJSON("/api/people/advisors");
    if (requestId !== pageRequestId) return;
    const advisors = data.advisors || [];
    const sel = $("advisor-select");
    sel.innerHTML = "";
    for (const a of advisors) {
      const opt = document.createElement("option");
      opt.value = a.code;
      opt.dataset.status = a.status || "";
      opt.textContent = `${a.name} — ${a.role || ""} · ${a.branch_name || a.branch_code}`;
      sel.appendChild(opt);
    }
    sel.onchange = () => { personState.code = sel.value; loadAdvisorPanel(); };
    $("advisor-active").onchange = () => { fillAdvisorSelect(); };
    personState.code = resetCodeIfOutOfScope(advisors, personState.code);
    sel.value = personState.code;
    // role-based scope may lock the picker to a single advisor
    sel.disabled = advisors.length <= 1;
    if (advisors.length === 1) {
      sel.title = `Your role (${currentUser.role_label}) restricts this picker`;
    }
    fillAdvisorSelect();
    if (personState.code) await loadAdvisorPanel();
  } catch (err) {
    if (requestId !== pageRequestId) return;
    showNotice(`Could not load advisors: ${err.message}`);
  }
}

function fillAdvisorSelect() {
  const sel = $("advisor-select");
  const activeOnly = $("advisor-active").checked;
  for (const opt of sel.options) {
    opt.hidden = activeOnly && opt.dataset.status !== "ACTIVE";
  }
}

async function loadAdvisorPanel() {
  const panel = $("advisor-panel");
  if (!panel) return;
  const pageId = pageRequestId;
  const requestId = ++panelRequestId;
  panel.innerHTML = `<div class="empty">Loading…</div>`;
  try {
    const params = state.asOf ? `?as_of=${encodeURIComponent(state.asOf)}` : "";
    const payload = await fetchJSON(`/api/people/advisors/${personState.code}${params}`);
    if (requestId !== panelRequestId || pageId !== pageRequestId) return;
    renderAdvisorPanel(payload);
  } catch (err) {
    if (requestId !== panelRequestId || pageId !== pageRequestId) return;
    panel.innerHTML = `<div class="empty">Could not load advisor: ${err.message}</div>`;
  }
}

function renderAdvisorPanel(payload) {
  const info = payload.info;
  const s = payload.summary;
  const initials = (info.first_name || "?").charAt(0) + (info.last_name || "").charAt(0);
  const panel = $("advisor-panel");
  if (payload.reporting_context?.as_of) {
    $("page-subtitle").textContent = `Advisor performance · ${contextText(payload.reporting_context)}`;
  }
  panel.innerHTML = `
    <div class="profile card">
      <div class="avatar">${escAttr(initials)}</div>
      <div class="profile-main">
        <div class="profile-name">${escAttr(info.name)}</div>
        <div class="profile-role">${escAttr(info.role || "")}</div>
        <div class="profile-meta">
          ${info.branch_name ? `${escAttr(info.branch_name)} (${escAttr(info.branch_code)})` : ""}
          ${info.city ? ` · ${escAttr(info.city)}` : ""}
          ${info.region_name ? ` · ${escAttr(info.region_name)}` : ""}
        </div>
        <div class="profile-meta muted">
          Hired ${info.hire_date || "—"}
          ${info.tenure_years != null ? ` · ${info.tenure_years} years of service` : ""}
          · ${escAttr(info.status || "")}
        </div>
      </div>
      <div class="profile-rating">
        <div class="rating-badge r${s.latest_rating || 0}">${s.latest_rating || "—"}<span>/5</span></div>
        <div class="rating-note">${escAttr(s.latest_note || "")}</div>
        <div class="rating-sub">latest month ${s.latest_month ? escAttr(monthLabel(s.latest_month)) : "—"}</div>
      </div>
    </div>
    <div class="score-grid">
      <div class="score card"><div class="score-label">Plan attainment</div>
        <div class="score-value">${s.latest_attainment != null ? formatValue(s.latest_attainment, "pct") : "—"}</div>
        <div class="score-sub">avg ${s.avg_attainment != null ? formatValue(s.avg_attainment, "pct") : "—"}</div></div>
      <div class="score card"><div class="score-label">Average rating</div>
        <div class="score-value">${s.avg_rating != null ? s.avg_rating : "—"}</div>
        <div class="score-sub">best month ${s.best_month ? escAttr(monthLabel(s.best_month)) : "—"}</div></div>
      <div class="score card"><div class="score-label">Sales score</div>
        <div class="score-value" id="scr-sales">—</div>
        <div class="score-sub">latest month</div></div>
      <div class="score card"><div class="score-label">Conversion</div>
        <div class="score-value" id="scr-conv">—</div>
        <div class="score-sub">latest month</div></div>
      <div class="score card"><div class="score-label">Quality</div>
        <div class="score-value" id="scr-qual">—</div>
        <div class="score-sub">latest month</div></div>
      <div class="score card"><div class="score-label">Activity</div>
        <div class="score-value" id="scr-act">—</div>
        <div class="score-sub">latest month</div></div>
    </div>
    <div class="card">
      <div class="card-head">
        <div>
          <h2>Monthly ratings</h2>
          <div class="card-sub">Plan vs achieved, KPI scores and rating per month</div>
        </div>
        <div class="card-actions" id="panel-actions"></div>
      </div>
      <div class="table-wrap" id="panel-table"></div>
    </div>`;

  const last = payload.rows.length ? payload.rows[payload.rows.length - 1] : null;
  if (last) {
    $("scr-sales").textContent = formatValue(last[5], "int");
    $("scr-conv").textContent = formatValue(last[6], "int");
    $("scr-qual").textContent = formatValue(last[7], "int");
    $("scr-act").textContent = formatValue(last[8], "int");
  }

  // export buttons for the ratings table (xlspy)
  const actions = $("panel-actions");
  const exportParams = new URLSearchParams();
  if (state.asOf) exportParams.set("as_of", state.asOf);
  const exportHref = (layout) => {
    const query = new URLSearchParams(exportParams);
    query.set("layout", layout);
    return `/api/people/advisors/${encodeURIComponent(payload.code)}`
      + `/export/xlsb?${query}`;
  };
  renderExportControl(actions, [
    {
      label: "XLSB",
      description: "Styled report — mirrors the ratings table",
      href: exportHref("report"),
      title: "Export the advisor ratings to XLSB with report styling",
    },
    {
      label: "XLSB simple",
      description: "Plain filterable table",
      href: exportHref("simple"),
      title: "Export the advisor ratings to XLSB as a plain table",
    },
  ]);

  renderCharts(payload.charts || []);
  // the first column is the hidden 'ym' sort key — drop it for display
  const cols = payload.columns.slice(1);
  renderTable($("panel-table"), cols, payload.rows.map((r) => r.slice(1)),
              `panel:${payload.code}`);
}

/* --------------------------------------------- personal views (my branch / my results) */

async function loadPersonalPage(scope) {
  setLayout({ kpis: true, charts: true, custom: true, fromTo: false });
  const requestId = ++pageRequestId;
  const label = scope === "branch" ? "branch" : "advisor";
  $("page-subtitle").textContent =
    `Cumulative ${scope === "branch" ? "branch" : "advisor"} sales within the month — vs plan and vs previous month`;
  const page = $("custom-page");
  page.innerHTML = `
    <div class="person-picker card">
      <label>${scope === "branch" ? "Branch" : "Advisor"}
        <select id="entity-select" class="person-select"></select>
      </label>
      <label>Month <select id="entity-month"></select></label>
    </div>
    <div class="card" id="personal-table-placeholder"></div>
    <div id="personal-table-card" class="card" hidden>
      <div class="card-head">
        <div>
          <h2>Day-by-day cumulative</h2>
          <div class="card-sub" id="personal-sub"></div>
        </div>
        <div class="card-actions" id="personal-actions"></div>
      </div>
      <div class="table-wrap" id="personal-table"></div>
    </div>`;

  const monthSel = $("entity-month");
  monthSel.innerHTML = "";
  const selectableMonths = monthsThroughAsOf();
  for (const ym of selectableMonths) {
    const opt = document.createElement("option");
    opt.value = ym;
    opt.textContent = monthLabel(ym);
    monthSel.appendChild(opt);
  }
  if (!personState.month || !selectableMonths.includes(personState.month)) {
    personState.month = selectableMonths[selectableMonths.length - 1];
  }
  monthSel.value = personState.month;
  monthSel.onchange = () => { personState.month = monthSel.value; loadCumulative(scope); };

  try {
    const data = await fetchJSON(scope === "branch"
      ? "/api/people/branches" : "/api/people/advisors");
    if (requestId !== pageRequestId) return;
    const items = scope === "branch" ? (data.branches || []) : (data.advisors || []);
    const sel = $("entity-select");
    sel.innerHTML = "";
    for (const it of items) {
      const opt = document.createElement("option");
      opt.value = it.code;
      opt.textContent = scope === "branch"
        ? `${it.name} — ${it.city || ""}` : `${it.name} — ${it.role || ""}`;
      sel.appendChild(opt);
    }
    sel.onchange = () => { personState.code = sel.value; loadCumulative(scope); };
    personState.code = resetCodeIfOutOfScope(items, personState.code);
    sel.value = personState.code;
    sel.disabled = items.length <= 1;
    if (items.length === 1) {
      sel.title = `Your role (${currentUser.role_label}) restricts this picker`;
    }
    skeletonTable($("personal-table-placeholder"), 6);
    if (personState.code) await loadCumulative(scope);
  } catch (err) {
    if (requestId !== pageRequestId) return;
    const placeholder = $("personal-table-placeholder");
    if (placeholder) placeholder.hidden = true;
    showNotice(`Could not load ${label}s: ${err.message}`, () => loadPersonalPage(scope));
  }
}

async function loadCumulative(scope) {
  const pageId = pageRequestId;
  const requestId = ++cumulativeRequestId;
  skeletonKpis(6);
  try {
    const payload = await fetchJSON(
      `/api/people/cumulative?scope=${scope}&code=${encodeURIComponent(personState.code)}`
      + `&month=${personState.month}`
      + (state.asOf && state.asOf.startsWith(personState.month) ? `&as_of=${state.asOf}` : ""));
    if (requestId !== cumulativeRequestId || pageId !== pageRequestId) return;
    renderCumulative(payload);
  } catch (err) {
    if (requestId !== cumulativeRequestId || pageId !== pageRequestId) return;
    const placeholder = $("personal-table-placeholder");
    if (placeholder) placeholder.hidden = true;
    showNotice(`Could not load the cumulative view: ${err.message}`);
  }
}

function renderCumulative(payload) {
  const placeholder = $("personal-table-placeholder");
  if (placeholder) placeholder.hidden = true;
  renderKpis($("kpis"), payload.kpis || []);
  renderCharts(payload.charts || []);
  const card = $("personal-table-card");
  card.hidden = false;
  const info = payload.info;
  $("personal-sub").textContent =
    `${info.name} · ${monthLabel(payload.month)} · ${payload.rows.length} days`;
  const actions = $("personal-actions");
  const exportParams = new URLSearchParams({
    scope: payload.scope,
    code: personState.code,
    month: personState.month,
  });
  if (state.asOf && state.asOf.startsWith(personState.month)) {
    exportParams.set("as_of", state.asOf);
  }
  const exportHref = (layout) => {
    const query = new URLSearchParams(exportParams);
    query.set("layout", layout);
    return `/api/people/cumulative/export/xlsb?${query}`;
  };
  renderExportControl(actions, [
    {
      label: "XLSB",
      description: "Styled report — mirrors the daily table",
      href: exportHref("report"),
      title: "Export the cumulative table to XLSB with report styling",
    },
    {
      label: "XLSB simple",
      description: "Plain filterable table",
      href: exportHref("simple"),
      title: "Export the cumulative table to XLSB as a plain table",
    },
  ]);
  renderTable($("personal-table"), payload.columns, payload.rows,
              `${payload.scope}:${payload.month}`, null);
}

/* ------------------------------------------------------- session (roles) */

function renderUserBadge() {
  const badge = $("user-badge");
  if (!currentUser) { badge.hidden = true; return; }
  badge.hidden = false;
  badge.textContent = currentUser.is_impersonating
    ? `Acting as ${currentUser.name} · ${currentUser.role_label}`
    : `Signed in as ${currentUser.name} · ${currentUser.role_label}`;

  const acting = $("acting-as");
  if (currentUser.is_impersonating) {
    acting.hidden = false;
    acting.textContent = `Tester session: ${currentUser.authenticated_username}`;
  } else {
    acting.hidden = true;
    acting.textContent = "";
  }
}

async function initSession() {
  const me = await fetchJSON("/api/auth/me");
  currentUser = me.user;
  showDashboard();
  renderUserBadge();
  const sel = $("user-select");
  sel.innerHTML = "";
  sel.hidden = !currentUser.can_switch_persona;
  $("cache-refresh").hidden = !currentUser.can_refresh_cache;

  // Wire the handler before the persona options are appended. Playwright and
  // fast users can otherwise change the select in the tiny window between the
  // options appearing and the handler being attached.
  sel.onchange = async () => {
    const previousCode = currentUser.code;
    try {
      const res = await fetchJSON("/api/session/user", {
        method: "POST",
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify({ code: sel.value }),
      });
      currentUser = res.user;
      renderUserBadge();
      showToast(`Signed in as ${currentUser.name} (${currentUser.role_label}). Scope updated.`, { type: "success" });
      selectPage(state.page); // re-scope pickers on the current page
    } catch (err) {
      showToast(`Switch failed: ${err.message}`, { type: "error" });
      sel.value = previousCode;
    }
  };

  if (currentUser.can_switch_persona) {
    const users = await fetchJSON("/api/session/users");
    const roles = [...USER_ROLES,
      ...users.users.map((u) => u.role).filter((role) => !USER_ROLES.includes(role))];
    for (const role of [...new Set(roles)]) {
      const group = users.users.filter((u) => u.role === role);
      if (!group.length) continue;
      const og = document.createElement("optgroup");
      og.label = group[0].role_label;
      for (const u of group) {
        const opt = document.createElement("option");
        opt.value = u.code;
        opt.textContent = u.name;
        og.appendChild(opt);
      }
      sel.appendChild(og);
    }
    sel.value = currentUser.code;
  }
}

function resetCodeIfOutOfScope(items, code) {
  return items.some((i) => i.code === code) ? code : (items[0] ? items[0].code : null);
}

/* ------------------------------------------------ daily MIS brief (print) */

async function loadBriefPage() {
  setLayout({ custom: true, fromTo: false });
  const requestId = ++pageRequestId;
  $("page-subtitle").textContent =
    "One-page daily brief: your results plus the top network KPIs — ready to print";
  const page = $("custom-page");
  page.innerHTML = `
    <div class="person-picker card no-print">
      <label>Scope
        <select id="brief-scope">
          <option value="advisor">My results</option>
          <option value="branch">My branch</option>
        </select>
      </label>
      <label id="brief-entity-label">Advisor
        <select id="brief-entity" class="person-select"></select>
      </label>
      <label>Month <select id="brief-month"></select></label>
      <button class="btn primary" id="brief-print" type="button">Print / PDF</button>
    </div>
    <div class="brief" id="brief-root"></div>`;

  $("brief-print").addEventListener("click", () => window.print());

  const monthSel = $("brief-month");
  monthSel.innerHTML = "";
  const selectableMonths = monthsThroughAsOf();
  for (const ym of selectableMonths) {
    const opt = document.createElement("option");
    opt.value = ym;
    opt.textContent = monthLabel(ym);
    monthSel.appendChild(opt);
  }
  if (!briefState.month || !selectableMonths.includes(briefState.month)) {
    briefState.month = selectableMonths[selectableMonths.length - 1];
  }
  monthSel.value = briefState.month;
  monthSel.onchange = () => { briefState.month = monthSel.value; loadBrief(); };

  $("brief-scope").value = briefState.scope;
  $("brief-scope").onchange = async () => {
    briefState.scope = $("brief-scope").value;
    briefState.code = null; // re-pick in the new scope
    await fillBriefEntity();
  };
  await fillBriefEntity(requestId);
}

async function fillBriefEntity(pageId = pageRequestId) {
  const entityRequestId = ++briefRequestId;
  const scope = briefState.scope;
  const isAdvisor = scope === "advisor";
  $("brief-entity-label").firstChild.textContent = isAdvisor ? "Advisor" : "Branch";
  const sel = $("brief-entity");
  sel.innerHTML = "<option>Loading…</option>";
  try {
    const data = await fetchJSON(isAdvisor ? "/api/people/advisors" : "/api/people/branches");
    if (entityRequestId !== briefRequestId || pageId !== pageRequestId) return;
    const items = isAdvisor ? (data.advisors || []) : (data.branches || []);
    sel.innerHTML = "";
    for (const it of items) {
      const opt = document.createElement("option");
      opt.value = it.code;
      opt.textContent = isAdvisor
        ? `${it.name} — ${it.role || ""} · ${it.branch_name || it.branch_code}`
        : `${it.name} — ${it.city || ""}`;
      sel.appendChild(opt);
    }
    briefState.code = resetCodeIfOutOfScope(items, briefState.code);
    sel.value = briefState.code;
    sel.disabled = items.length <= 1;
    sel.onchange = () => { briefState.code = sel.value; loadBrief(); };
    if (briefState.code) await loadBrief(pageId, entityRequestId);
  } catch (err) {
    if (entityRequestId !== briefRequestId || pageId !== pageRequestId) return;
    $("brief-root").innerHTML = `<div class="empty">Could not load: ${err.message}</div>`;
  }
}

async function loadBrief(pageId, entityId) {
  const linked = pageId !== undefined;
  const myPageId = linked ? pageId : pageRequestId;
  const myId = linked ? entityId : ++briefRequestId;
  const root = $("brief-root");
  if (!root) return;
  root.innerHTML = `<div class="empty">Loading…</div>`;
  try {
    const overviewParams = new URLSearchParams({ from: briefState.month, to: briefState.month });
    const [cum, overview] = await Promise.all([
      fetchJSON(`/api/people/cumulative?scope=${briefState.scope}`
        + `&code=${encodeURIComponent(briefState.code)}&month=${briefState.month}`
        + (state.asOf && state.asOf.startsWith(briefState.month) ? `&as_of=${state.asOf}` : "")),
      fetchJSON(`/api/report/overview?${overviewParams}`
        + (state.asOf ? `&as_of=${encodeURIComponent(state.asOf)}` : "")
        + `&attribution=${encodeURIComponent(state.attribution)}`),
    ]);
    if (myId !== briefRequestId || myPageId !== pageRequestId) return;
    renderBrief(cum, overview);
  } catch (err) {
    if (myId !== briefRequestId || myPageId !== pageRequestId) return;
    root.innerHTML = `<div class="empty">Could not load the brief: ${err.message}</div>`;
  }
}

function renderBrief(cum, overview) {
  const info = cum.info;
  const rows = cum.rows;
  const last = rows.length ? rows[rows.length - 1] : null;
  const kpis = {};
  for (const k of cum.kpis) kpis[k.key] = k.value;
  const ov = {};
  for (const k of (overview.kpis || [])) ov[k.key] = k.value;

  const days = rows.length;
  const latestDay = last ? last[1] : days;
  const elapsedPacing = cum.reporting_context?.elapsed_pacing_days || days;
  const totalPacing = cum.reporting_context?.total_pacing_days || days;
  const dailyAvg = elapsedPacing ? round2(kpis.mtd / elapsedPacing) : null;
  const daysLeft = Math.max(0, totalPacing - elapsedPacing);
  const runRate = daysLeft > 0 && kpis.plan ? round2((kpis.plan - kpis.mtd) / daysLeft) : null;

  const root = $("brief-root");
  root.innerHTML = `
    <header class="brief-head">
      <div class="brief-brand">Sales Network MIS</div>
      <div class="brief-title">Daily MIS Brief — ${escAttr(info.name)}</div>
      <div class="brief-meta">
        ${briefState.scope === "advisor" ? escAttr(info.role || "") + " · " : ""}
        ${escAttr(info.branch_name || info.city || "")}
        ${info.region_name ? ` · ${escAttr(info.region_name)}` : ""}
        &nbsp;·&nbsp; ${escAttr(monthLabel(cum.month))}
        &nbsp;·&nbsp; as of day ${latestDay} of ${days}
      </div>
    </header>

    <div class="brief-net">
      <span class="brief-net-title">Network (top KPIs)</span>
      <span>Sales in period <b>${formatValue(ov.sales, "eur")}</b></span>
      <span>Loan volume <b>${formatValue(ov.loan_volume, "eur")}</b></span>
      <span>Clients acquired <b>${formatValue(ov.acquired, "int")}</b></span>
      <span>Campaign ROI <b>${formatValue(ov.campaign_roi, "pct")}</b></span>
    </div>

    <div class="brief-kpis">
      <div class="kpi"><div class="kpi-label">Month to date</div>
        <div class="kpi-value">${formatValue(kpis.mtd, "eur")}</div></div>
      <div class="kpi"><div class="kpi-label">Monthly plan</div>
        <div class="kpi-value">${formatValue(kpis.plan, "eur")}</div></div>
      <div class="kpi"><div class="kpi-label">Plan attainment</div>
        <div class="kpi-value pct">${formatValue(kpis.attainment, "pct")}</div></div>
      <div class="kpi"><div class="kpi-label">vs previous month</div>
        <div class="kpi-value">${formatValue(kpis.vs_prev, "pct")}</div></div>
      <div class="kpi"><div class="kpi-label">Daily average</div>
        <div class="kpi-value">${formatValue(dailyAvg, "eur")}</div></div>
      <div class="kpi"><div class="kpi-label">Run-rate to plan</div>
        <div class="kpi-value">${formatValue(runRate, "eur")}</div></div>
    </div>

    <div class="brief-chart"><canvas id="brief-canvas"></canvas></div>

    <div class="card brief-table-card">
      <div class="card-head"><div><h2>Day-by-day cumulative</h2>
        <div class="card-sub">Daily sales, cumulative, prorated plan and previous month at the same point</div></div></div>
      <div class="table-wrap" id="brief-table"></div>
    </div>

    <footer class="brief-foot">
      Generated ${new Date().toLocaleString("en-IE")} · data source: cached MIS_* tables (Netezza JUST_DATA) ·
      confidential — for internal use only
    </footer>`;

  // the brief owns its chart: drop any charts from the previous page
  for (const c of charts) c.destroy();
  charts.length = 0;
  const spec = cum.charts[0];
  if (spec && hasChartLib()) {
    $("brief-canvas").setAttribute("role", "img");
    $("brief-canvas").setAttribute("aria-label", spec.title || "Cumulative sales chart");
    const briefChart = makeChart($("brief-canvas"), spec);
    if (briefChart) charts.push(briefChart);
  }
  renderTable($("brief-table"), cum.columns, rows, "brief", null);
}

function round2(v) {
  return Math.round(v * 100) / 100;
}

/* ------------------------------------------------------------------ cache */

async function refreshCache() {
  const btn = $("cache-refresh");
  btn.disabled = true;
  btn.textContent = "Reloading…";
  try {
    await fetchJSON("/api/cache/refresh", { method: "POST" });
    showToast("Tables reloaded from Netezza. Derived caches cleared.", { type: "success" });
    await initMeta();
    selectPage(state.page);
  } catch (err) {
    showToast(`Refresh failed: ${err.message}`, { type: "error" });
  } finally {
    btn.disabled = false;
    btn.textContent = "Reload data";
  }
}

function renderCacheInfo(meta) {
  const c = meta.cache;
  const tables = Object.values(c.tables || {});
  const total = Object.keys(c.tables || {}).length;
  const rows = tables.reduce((acc, t) => acc + (t.rows || 0), 0);
  const loadedValues = tables.map((t) => t.loaded_at).filter(Boolean).sort();
  const loadedAt = loadedValues.length
    ? new Date(loadedValues[loadedValues.length - 1]).toLocaleTimeString("en-IE") : "—";
  const age = Number.isFinite(c.cache_age_seconds)
    ? `${Math.floor(c.cache_age_seconds / 3600)}h ${Math.floor(c.cache_age_seconds % 3600 / 60)}m`
    : "—";
  const checkedAt = c.control_checked_at
    ? new Date(c.control_checked_at).toLocaleTimeString("en-IE") : "—";
  const version = c.dataset_version == null ? "—" : `v${c.dataset_version}`;
  const storage = c.persistent_enabled ? "RAM + SQLite" : "RAM";
  const box = $("cache-info");
  box.textContent = "";
  box.appendChild(document.createTextNode(
    `${total} tables in memory, ${fmtInt.format(rows)} rows, ` +
    `loaded ${loadedAt} · ${storage} · dataset ${version}, checked ${checkedAt}, age ${age} · ` +
    `hits ${fmtInt.format(c.hits)} / misses ${fmtInt.format(c.misses)}`));
  if (c.restored_from_disk) {
    box.appendChild(document.createElement("br"));
    box.appendChild(document.createTextNode("Restored from persistent snapshot."));
  }
  if (c.stale) {
    box.appendChild(document.createElement("br"));
    const stale = document.createElement("span");
    stale.className = "err";
    stale.textContent = `Warning: freshness not confirmed for ${Math.round((c.max_unconfirmed_seconds || 0) / 3600)}h.`;
    box.appendChild(stale);
  }
  if (c.last_error) {
    box.appendChild(document.createElement("br"));
    const err = document.createElement("span");
    err.className = "err";
    err.textContent = `last error: ${c.last_error}`;
    box.appendChild(err);
  }
  if (c.control_error) {
    box.appendChild(document.createElement("br"));
    const err = document.createElement("span");
    err.className = "err";
    err.textContent = `control table: ${c.control_error}`;
    box.appendChild(err);
  }
  if (c.persistent_error) {
    box.appendChild(document.createElement("br"));
    const err = document.createElement("span");
    err.className = "err";
    err.textContent = `persistent cache: ${c.persistent_error}`;
    box.appendChild(err);
  }
}

function selectPeriodPreset(value) {
  if (!ALL_MONTHS.length || value === "custom") return;
  const latest = ALL_MONTHS.length - 1;
  if (value === "last3") {
    state.from = ALL_MONTHS[Math.max(0, latest - 2)];
    state.to = ALL_MONTHS[latest];
  } else if (value === "last12") {
    state.from = ALL_MONTHS[Math.max(0, latest - 11)];
    state.to = ALL_MONTHS[latest];
  } else if (value === "ytd") {
    const year = ALL_MONTHS[latest].slice(0, 4);
    state.from = ALL_MONTHS.find((ym) => ym.slice(0, 4) === year) || ALL_MONTHS[0];
    state.to = ALL_MONTHS[latest];
  }
  $("select-from").value = state.from;
  $("select-to").value = state.to;
  syncUrl();
  selectPage(state.page);
}

function detectPeriodPreset() {
  const latest = ALL_MONTHS.length - 1;
  if (latest < 0) return "custom";
  const year = ALL_MONTHS[latest].slice(0, 4);
  const ytdFrom = ALL_MONTHS.find((ym) => ym.slice(0, 4) === year) || ALL_MONTHS[0];
  if (state.to === ALL_MONTHS[latest] && state.from === ALL_MONTHS[Math.max(0, latest - 2)]) {
    return "last3";
  }
  if (state.to === ALL_MONTHS[latest] && state.from === ALL_MONTHS[Math.max(0, latest - 11)]) {
    return "last12";
  }
  if (state.from === ytdFrom && state.to === ALL_MONTHS[latest]) return "ytd";
  return "custom";
}

/* ------------------------------------------------------------------ init */

async function initMeta() {
  const meta = await fetchJSON("/api/meta");
  ALL_MONTHS = meta.months || [];
  ALL_SNAPSHOTS = meta.snapshot_dates || [];
  if (!state.asOf || !ALL_SNAPSHOTS.includes(state.asOf)) {
    state.asOf = meta.latest_snapshot || null;
  }
  const asOfSel = $("select-as-of");
  asOfSel.innerHTML = "";
  for (const value of ALL_SNAPSHOTS) {
    const option = document.createElement("option");
    option.value = value;
    option.textContent = value;
    asOfSel.appendChild(option);
  }
  asOfSel.value = state.asOf;
  asOfSel.onchange = () => {
    state.asOf = asOfSel.value;
    const month = state.asOf.slice(0, 7);
    if (ALL_MONTHS.includes(month)) state.to = month;
    syncUrl();
    selectPage(state.page);
  };
  $("select-attribution").value = state.attribution;
  $("select-attribution").onchange = () => {
    state.attribution = $("select-attribution").value;
    syncUrl();
    selectPage(state.page);
  };
  const fromSel = $("select-from");
  const toSel = $("select-to");
  fromSel.innerHTML = "";
  toSel.innerHTML = "";
  for (const ym of ALL_MONTHS) {
    const o1 = document.createElement("option");
    o1.value = ym; o1.textContent = monthLabel(ym);
    const o2 = document.createElement("option");
    o2.value = ym; o2.textContent = monthLabel(ym);
    fromSel.appendChild(o1);
    toSel.appendChild(o2);
  }
  if (ALL_MONTHS.length) {
    if (!state.from || !ALL_MONTHS.includes(state.from)) {
      state.from = ALL_MONTHS[Math.max(0, ALL_MONTHS.length - 12)];
    }
    if (!state.to || !ALL_MONTHS.includes(state.to)) {
      state.to = ALL_MONTHS[ALL_MONTHS.length - 1];
    }
    if (state.from > state.to) {
      [state.from, state.to] = [state.to, state.from];
    }
  }
  fromSel.value = state.from;
  toSel.value = state.to;
  fromSel.onchange = () => {
    state.from = fromSel.value;
    $("select-preset").value = "custom";
    syncUrl();
    selectPage(state.page);
  };
  toSel.onchange = () => {
    state.to = toSel.value;
    $("select-preset").value = "custom";
    syncUrl();
    selectPage(state.page);
  };
  $("select-preset").value = detectPeriodPreset();
  $("select-preset").onchange = () => selectPeriodPreset($("select-preset").value);
  renderCacheInfo(meta);
}

(async function main() {
  initNumberLocale();
  applyTheme(currentTheme());
  wireDemoAccounts();
  $("login-form").addEventListener("submit", submitLogin);
  $("logout-button").addEventListener("click", signOut);
  $("cache-refresh").addEventListener("click", refreshCache);
  $("drill-close").addEventListener("click", closeDrill);
  $("btn-charts-pdf").addEventListener("click", downloadAllChartsPDF);
  $("theme-toggle").addEventListener("click", toggleTheme);
  restoreUrlState();
  try {
    await initSession();
    await initMeta();
    selectPage(state.page || "overview");
  } catch (err) {
    if (err.status === 401) {
      showLogin("");
    } else {
      showLogin(`Cannot reach the backend (${err.message}). Is the server running with seeded tables?`);
    }
  }
})();
