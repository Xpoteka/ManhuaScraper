/* ManhuaScraper web UI: a small hash-routed single page app. No framework, no build step. */
"use strict";

// ================================================================== helpers

const $ = (sel, root = document) => root.querySelector(sel);
const $$ = (sel, root = document) => [...root.querySelectorAll(sel)];
const view = $("#view");

function esc(s) {
  return String(s ?? "").replace(/[&<>"']/g, c => ({ "&": "&amp;", "<": "&lt;", ">": "&gt;", '"': "&quot;", "'": "&#39;" }[c]));
}

const ICONS = {
  folder: '<path d="M3 6.5A1.5 1.5 0 0 1 4.5 5H9l2 2.5h8.5A1.5 1.5 0 0 1 21 9v9.5a1.5 1.5 0 0 1-1.5 1.5h-15A1.5 1.5 0 0 1 3 18.5z"/>',
  library: '<path d="M4 4.5A2.5 2.5 0 0 1 6.5 2H20v17H6.5A2.5 2.5 0 0 0 4 21.5z"/><path d="M4 21.5A2.5 2.5 0 0 1 6.5 19H20v3H6.5A2.5 2.5 0 0 1 4 21.5z"/>',
  plus: '<path d="M12 5v14M5 12h14"/>',
  users: '<path d="M16 21v-2a4 4 0 0 0-4-4H6a4 4 0 0 0-4 4v2"/><circle cx="9" cy="7" r="4"/><path d="M22 21v-2a4 4 0 0 0-3-3.87M16 3.13a4 4 0 0 1 0 7.75"/>',
  download: '<path d="M12 3v12M7 10l5 5 5-5M5 21h14"/>',
  alert: '<circle cx="12" cy="12" r="9"/><path d="M12 7v6M12 16.5v.5"/>',
  settings: '<path d="M4 6h9M17 6h3M4 12h3M11 12h9M4 18h11M19 18h1"/><circle cx="15" cy="6" r="2"/><circle cx="9" cy="12" r="2"/><circle cx="17" cy="18" r="2"/>',
  system: '<rect x="3" y="4" width="18" height="12" rx="2"/><path d="M8 20h8M12 16v4"/>',
  search: '<circle cx="11" cy="11" r="7"/><path d="M20 20l-3.5-3.5"/>',
  refresh: '<path d="M20 12a8 8 0 1 1-2.34-5.66L20 8.5"/><path d="M20 3.5v5h-5"/>',
  check: '<path d="M5 12.5l4.5 4.5L19 7"/>',
  x: '<path d="M6 6l12 12M18 6L6 18"/>',
  more: '<circle cx="5" cy="12" r="1.3"/><circle cx="12" cy="12" r="1.3"/><circle cx="19" cy="12" r="1.3"/>',
  chart: '<path d="M4 20h16"/><path d="M7 16v-5M12 16V6M17 16v-8"/>',
  up: '<path d="M6 15l6-6 6 6"/>',
  down: '<path d="M6 9l6 6 6-6"/>',
  edit: '<path d="M4 20h4L19 9l-4-4L4 16z"/><path d="M13.5 6.5l4 4"/>',
  trash: '<path d="M4 7h16M9 7V4h6v3M6 7l1 13h10l1-13"/>',
  external: '<path d="M14 4h6v6M20 4l-9 9M18 14v5a1 1 0 0 1-1 1H5a1 1 0 0 1-1-1V7a1 1 0 0 1 1-1h5"/>',
  menu: '<path d="M4 6h16M4 12h16M4 18h16"/>',
  grid: '<rect x="4" y="4" width="7" height="7" rx="1"/><rect x="13" y="4" width="7" height="7" rx="1"/><rect x="4" y="13" width="7" height="7" rx="1"/><rect x="13" y="13" width="7" height="7" rx="1"/>',
  overview: '<rect x="3" y="4" width="6" height="7" rx="1"/><rect x="3" y="13" width="6" height="7" rx="1"/><path d="M13 5h8M13 9h5M13 14h8M13 18h5"/>',
  table: '<path d="M3 5h18M3 10h18M3 15h18M3 20h18"/>',
  filter: '<path d="M4 5h16l-6 8v6l-4 2v-8z"/>',
  sort: '<path d="M7 4v16M3 16l4 4 4-4M17 20V4M13 8l4-4 4 4"/>',
  up: '<path d="M12 19V5M6 11l6-6 6 6"/>',
  down: '<path d="M12 5v14M6 13l6 6 6-6"/>',
  bookmark: '<path d="M6 3h12v18l-6-4-6 4z"/>',
  chevron: '<path d="M9 6l6 6-6 6"/>',
  sun: '<circle cx="12" cy="12" r="4"/><path d="M12 2v2M12 20v2M4.9 4.9l1.4 1.4M17.7 17.7l1.4 1.4M2 12h2M20 12h2M4.9 19.1l1.4-1.4M17.7 6.3l1.4-1.4"/>',
  moon: '<path d="M21 12.8A9 9 0 1 1 11.2 3a7 7 0 0 0 9.8 9.8z"/>',
  lock: '<rect x="5" y="11" width="14" height="10" rx="2"/><path d="M8 11V7a4 4 0 0 1 8 0v4"/>',
  clock: '<circle cx="12" cy="12" r="9"/><path d="M12 7v5l3 2"/>',
  play: '<path d="M7 4l13 8-13 8z"/>',
  save: '<path d="M5 3h11l4 4v13a1 1 0 0 1-1 1H5a1 1 0 0 1-1-1V4a1 1 0 0 1 1-1z"/><path d="M8 3v5h7M8 21v-7h8v7"/>',
  book: '<path d="M2 5c3-1.5 6-1.5 10 1 4-2.5 7-2.5 10-1v14c-3-1.5-6-1.5-10 1-4-2.5-7-2.5-10-1z"/><path d="M12 6v14"/>',
  checks: '<rect x="4" y="4" width="16" height="16" rx="3"/><path d="M8 12l3 3 5-6"/>',
  calendar: '<rect x="3" y="5" width="18" height="16" rx="2"/><path d="M3 10h18M8 3v4M16 3v4"/>',
  week: '<rect x="3" y="5" width="18" height="15" rx="2"/><path d="M3 9h18M9 9v11M15 9v11"/>',
  day: '<rect x="5" y="4" width="14" height="17" rx="2"/><path d="M5 9h14M9 13h6M9 16.5h4"/>',
  logout: '<path d="M15 4h3a2 2 0 0 1 2 2v12a2 2 0 0 1-2 2h-3"/><path d="M10 17l-5-5 5-5M5 12h11"/>',
};
const icon = (name, cls = "") => `<svg class="i ${cls}" viewBox="0 0 24 24" aria-hidden="true">${ICONS[name] || ""}</svg>`;
const hydrateIcons = (root = document) => $$("[data-icon]", root).forEach(el => { el.outerHTML = icon(el.dataset.icon); });

/** Call the API and hand back the response itself (for its headers). Errors are thrown with the server's message. */
async function apiResponse(path, opts = {}) {
  const init = { ...opts, headers: { "Content-Type": "application/json", ...(opts.headers || {}) } };
  if (init.body && typeof init.body !== "string") init.body = JSON.stringify(init.body);
  const res = await fetch("/api" + path, init);
  if (res.status === 401) {
    // Logged out (session ended, password changed elsewhere, or a login was just required): back to the login page.
    location.href = "/login" + location.hash;
    throw Object.assign(new Error("Log in first"), { status: 401 });
  }
  if (!res.ok) {
    const data = await res.json().catch(() => null);
    const d = data && data.detail;
    const err = new Error((typeof d === "string" ? d : d && d.message) || (d ? JSON.stringify(d) : `HTTP ${res.status}`));
    err.status = res.status;
    err.detail = d;
    throw err;
  }
  return res;
}

async function api(path, opts = {}) {
  const res = await apiResponse(path, opts);
  return res.status === 204 ? null : res.json().catch(() => null);
}

function toast(msg, kind = "info") {
  const el = document.createElement("div");
  el.className = `toast ${kind}`;
  el.innerHTML = `${icon(kind === "error" ? "alert" : kind === "success" ? "check" : "clock")}<span>${esc(msg)}</span>`;
  $("#toasts").appendChild(el);
  setTimeout(() => el.remove(), kind === "error" ? 8000 : 3500);
}

const parseDate = v => (v ? new Date(/[zZ]|[+-]\d\d:?\d\d$/.test(v) ? v : v + "Z") : null);
function fmtDate(v, withTime = false) {
  const d = parseDate(v);
  if (!d || isNaN(d)) return "";
  return withTime ? d.toLocaleString() : d.toLocaleDateString(undefined, { year: "numeric", month: "short", day: "numeric" });
}
function ago(v) {
  const d = parseDate(v);
  if (!d || isNaN(d)) return "never";
  const s = (Date.now() - d) / 1000;
  const a = Math.abs(s);
  const f = a < 45 ? "just now" : a < 3600 ? `${Math.round(a / 60)} min` : a < 86400 ? `${Math.round(a / 3600)} h` : a < 86400 * 60 ? `${Math.round(a / 86400)} d` : null;
  if (f === "just now") return f;
  if (!f) return fmtDate(v);
  return s >= 0 ? `${f} ago` : `in ${f}`;
}
const num = n => (n == null ? "" : Number.isInteger(n) ? String(n) : String(+Number(n).toFixed(2)));
const plural = (n, word) => `${n} ${word}${n === 1 ? "" : "s"}`;

/** Cover image with a book placeholder when the image is missing or fails to load. */
const COVER_FALLBACK = `<div class="cover-fallback">${'<svg class="i" viewBox="0 0 24 24" aria-hidden="true"><path d="M2 5c3-1.5 6-1.5 10 1 4-2.5 7-2.5 10-1v14c-3-1.5-6-1.5-10 1-4-2.5-7-2.5-10-1z"/><path d="M12 6v14"/></svg>'}</div>`;
function cover(src, title, cls = "cover-img") {
  return `<img class="${cls}" src="${esc(src)}" alt="" loading="lazy" decoding="async" onerror="this.outerHTML=COVER_FALLBACK">`;
}
/** The cover of a library series, drawn ``width`` CSS pixels wide. The server keeps small copies of every cover
 *  (/api/series/{id}/cover?w=), so a list never loads full-size artwork; the browser picks the sharper copy on a
 *  dense screen. */
function seriesCover(id, width) {
  const at = w => `/api/series/${id}/cover?w=${w}`;
  const src = width <= 48 ? `src="${at(96)}"` : `src="${at(240)}" srcset="${at(240)} 240w, ${at(480)} 480w" sizes="${width}px"`;
  return `<img class="cover-img" ${src} alt="" loading="lazy" decoding="async" onerror="this.outerHTML=COVER_FALLBACK">`;
}

function emptyState(ico, title, text = "", action = "") {
  return `<div class="empty"><div class="big-ico">${icon(ico)}</div><h2>${esc(title)}</h2>${text ? `<p>${text}</p>` : ""}${action}</div>`;
}

function modal({ title, body, foot = "", onMount }) {
  const bg = document.createElement("div");
  bg.className = "modal-bg";
  bg.innerHTML = `<div class="modal" role="dialog" aria-modal="true" aria-label="${esc(title)}">
    <div class="modal-head"><h3>${esc(title)}</h3><button class="icon-btn" data-close aria-label="Close">${icon("x")}</button></div>
    <div class="modal-body">${body}</div>${foot ? `<div class="modal-foot">${foot}</div>` : ""}</div>`;
  const close = () => { bg.remove(); document.removeEventListener("keydown", onKey); };
  const onKey = e => { if (e.key === "Escape") close(); };
  bg.addEventListener("click", e => { if (e.target === bg || e.target.closest("[data-close]")) close(); });
  document.addEventListener("keydown", onKey);
  document.body.appendChild(bg);
  onMount && onMount(bg, close);
  $("input, select, button.primary", bg)?.focus();
  return close;
}

function confirmDialog({ title, text, ok = "OK", danger = false, extra = "" }) {
  return new Promise(resolve => {
    let done = false;
    const close = modal({
      title,
      body: `<p style="margin:0 0 12px">${text}</p>${extra}`,
      foot: `<button class="btn ghost" data-close>Cancel</button><button class="btn ${danger ? "danger" : "primary"}" id="cOk">${esc(ok)}</button>`,
      onMount: (bg) => {
        $("#cOk", bg).onclick = () => { done = true; const r = $$("input", bg).reduce((a, i) => ({ ...a, [i.id]: i.type === "checkbox" ? i.checked : i.value }), {}); close(); resolve(r); };
        new MutationObserver((_, obs) => { if (!bg.isConnected) { obs.disconnect(); if (!done) resolve(null); } }).observe(document.body, { childList: true });
      },
    });
  });
}

/** Persisted UI preferences (browser only). */
const ui = Object.assign(
  { theme: "dark", libView: "posters", posterSize: "m", sort: "title", sortDir: "asc", filter: "all", showDetail: true, chFilter: "all" },
  JSON.parse(localStorage.getItem("ms.ui") || "{}"),
);
const saveUi = () => localStorage.setItem("ms.ui", JSON.stringify(ui));

function applyTheme() {
  const dark = ui.theme === "auto" ? matchMedia("(prefers-color-scheme: dark)").matches : ui.theme === "dark";
  document.documentElement.dataset.theme = dark ? "dark" : "light";
  $('meta[name="theme-color"]').content = dark ? "#16181d" : "#ffffff";
  $("#themeToggle").innerHTML = icon(dark ? "sun" : "moon");
}

let sourcesCache = null;
async function getSources() {
  if (!sourcesCache) sourcesCache = await api("/sources");
  return sourcesCache;
}
const sourceName = key => (sourcesCache || []).find(s => s.key === key)?.name || key;
const sitesLabel = s => (s.sources || []).map(sourceName).join(", ") || "No site";
let indexerCache = null;
async function getIndexer() {
  if (!indexerCache) indexerCache = await api("/indexer");
  return indexerCache;
}

/** The library, as the lists, the search and the counts need it: /api/series with only these keys, a small part
 *  of the full answer (no descriptions, tags or links). The Overview view shows descriptions, so they are asked
 *  for while it is the chosen view ("rich"). ``at`` is when the list was loaded; 0 means something changed and
 *  it must be loaded again. */
const LIST_FIELDS = "id,title,library_title,alt_titles,cover,status,type,monitored,adult,index_state,sources,authors,added_at,latest_chapter_at,"
  + "chapter_count,downloaded_count,missing_count,queued_count,retrying_count,failed_count,locked_count,ignored_count,unavailable_count,available_count,filters";
const wantRich = () => ui.libView === "overview";
let libraryCache = { at: 0, list: [], etag: "", rich: false };
let libraryLoading = null;  // the request under way: { rich, promise }
let libraryEpoch = 0;       // moves when everything loaded so far must be forgotten (18+ shown or hidden)
function loadLibrary() {
  // One request at a time: typing in the search box, the 30 s refresh and a page opening share it.
  const rich = wantRich();
  if (libraryLoading && libraryLoading.rich === rich) return libraryLoading.promise;
  const mine = { rich };
  const epoch = libraryEpoch;
  mine.promise = (async () => {
    try {
      const res = await apiResponse(`/series?fields=${LIST_FIELDS}${rich ? ",description" : ""}`);
      const etag = res.headers.get("ETag") || "";
      // Nothing changed on the server (same ETag): keep the list we have, so nothing is drawn again.
      const same = etag && etag === libraryCache.etag && libraryCache.rich === rich && epoch === libraryEpoch;
      const list = same ? libraryCache.list : await res.json();
      if (epoch === libraryEpoch) libraryCache = { at: Date.now(), list, etag, rich };
      return list;
    } finally { if (libraryLoading === mine) libraryLoading = null; }
  })();
  libraryLoading = mine;
  return mine.promise;
}
async function getLibrary(force = false) {
  const c = libraryCache;
  if (!force && c.at && Date.now() - c.at <= 15000 && (c.rich || !wantRich())) return c.list;
  // A forced load follows a change: an answer already on its way may be from before it, so ask again after it.
  if (force && libraryLoading) await libraryLoading.promise.catch(() => {});
  return loadLibrary();
}
/** The list loaded earlier, however old, unless something changed since (then null). A page coming back to the
 *  library shows it at once and loads the current one behind it. */
const libraryAtHand = () => (libraryCache.at && (libraryCache.rich || !wantRich()) ? libraryCache.list : null);

/** Library-wide numbers for a series card. The counts come from the server (manhuascraper/filters.py):
 *  "available" leaves out locked, ignored and no-longer-on-a-site chapters; "missing" leaves out queued ones. */
function seriesStats(s) {
  const avail = s.available_count;
  const have = s.downloaded_count;
  const pct = avail ? Math.min(100, Math.round((100 * have) / avail)) : 0;
  const cls = s.queued_count ? "active" : s.failed_count ? "failed" : !s.monitored ? "unmonitored"
    : s.missing_count ? "missing" : s.status === "completed" ? "complete" : "caught-up";
  return { avail, have, pct, cls, missing: s.missing_count };
}

/** Can this chapter be on disk? Downloaded already, or not locked or ignored and offered by a site ("available" on the server). */
const chapterAvailable = c => chOnDisk(c) || (!c.ignored && !chLocked(c) && c.releases.length > 0);

/** Library filters, the Sonarr way: predefined filters plus custom filters built from conditions.
 *  Which series match is decided by the server (manhuascraper/filters.py): every series carries the keys of the
 *  predefined filters and the ids of the custom filters it is in ("filters"), and /api/filters describes them. */
let filterCache = null;
async function getFilters(force = false) {
  if (force || !filterCache) filterCache = await api("/filters");
  return filterCache;
}
/** The selected filter as stored ("all", "missing", or a custom filter id), or "all" if it no longer exists. */
function selectedFilter(info) {
  const k = ui.filter;
  if (info.predefined.some(f => f.key === k) || info.custom.some(f => f.id === k)) return k;
  return "all";
}
const filterLabel = (info, k) => (info.predefined.find(f => f.key === k) || info.custom.find(f => f.id === k) || {}).label || "All";
const inFilter = k => s => k === "all" || (s.filters || []).includes(k);

const progressBar = (have, total, cls, extra = "") =>
  `<div class="progress ${cls} ${extra}" role="progressbar" aria-valuemin="0" aria-valuemax="${total}" aria-valuenow="${have}"><span style="width:${total ? Math.min(100, (100 * have) / total) : 0}%"></span><b>${have} / ${total}</b></div>`;

// ================================================================== router

let timers = [];
const every = (ms, fn) => timers.push(setInterval(fn, ms));
let routeToken = 0;

const routes = [
  [/^\/?$/, libraryPage, "series"],
  [/^\/add$/, addPage, "add"],
  [/^\/calendar$/, calendarPage, "calendar"],
  [/^\/series\/(\d+)$/, seriesPage, "series"],
  [/^\/activity\/?(queue)?$/, queuePage, "queue"],
  [/^\/activity\/history$/, historyPage, "history"],
  [/^\/history$/, historyPage, "history"],
  [/^\/wanted\/?(missing)?$/, p => wantedPage("missing", p), "missing"],
  [/^\/wanted\/failed$/, () => wantedPage("failed"), "failed"],
  [/^\/settings$/, settingsPage, "settings"],
  [/^\/settings\/security$/, securityPage, "security"],
  [/^\/settings\/lists$/, importListsPage, "lists"],
  [/^\/settings\/lists\/(\d+)$/, importListPage, "lists"],
  [/^\/latest$/, latestPage, "latest"],
  [/^\/system$/, systemPage, "system"],
  [/^\/statistics$/, () => statsPage(), "stats"],
  [/^\/logout$/, logOut, ""],
];

function setNav(nav) {
  $$("[data-nav]").forEach(a => a.classList.toggle("active", a.dataset.nav.split(" ").includes(nav)));
  $$(".sidebar .nav-group").forEach(g => g.classList.toggle("open", !!$(".active", g)));
}

async function route() {
  timers.forEach(clearInterval);
  timers = [];
  const token = ++routeToken;
  const path = location.hash.replace(/^#/, "") || "/";
  const [pathname] = path.split("?");
  // Remember how far the library was scrolled, and go back there when returning from a series.
  const isLibrary = p => p != null && /^\/?$/.test(p);
  const from = currentPath;
  currentPath = pathname;
  if (isLibrary(from)) libScroll = window.scrollY;
  libScrollBack = isLibrary(pathname) && /^\/series\/\d+$/.test(from || "") ? libScroll : null;
  libAbort?.abort();
  libAbort = null;
  closeSidebar();
  closeSearch();
  view.onclick = view.onchange = view.onkeydown = null;
  libFilterHook = null;
  for (const [re, fn, nav] of routes) {
    const m = pathname.match(re);
    if (!m) continue;
    setNav(nav);
    view.innerHTML = `<div class="loading"><span class="spinner"></span></div>`;
    try {
      await fn(...m.slice(1));
    } catch (e) {
      if (token === routeToken) view.innerHTML = emptyState("alert", "Something went wrong", esc(e.message), `<button class="btn" onclick="route()">${icon("refresh")} Try again</button>`);
    }
    if (token === routeToken) {
      if (libScrollBack == null) window.scrollTo(0, 0);
      libScrollBack = null;
    }
    return;
  }
  setNav("");
  view.innerHTML = emptyState("alert", "Page not found", "", `<a class="btn primary" href="#/">Back to library</a>`);
}
window.addEventListener("hashchange", route);
if ("scrollRestoration" in history) history.scrollRestoration = "manual";  // the app puts the page where it belongs
const stillOn = hash => location.hash === hash || (hash === "#/" && location.hash === "");

// ================================================================== long lists

/** Above this many items a list is drawn through a window; shorter ones are simply drawn whole. */
const WINDOW_FROM = 120;

/** Draws a long list through a window: only the rows on screen and a screen's worth around them are in the
 *  page, however long the list is. A library of a thousand series used to be a thousand cards (16,000
 *  elements), all laid out and painted again on every scroll step, sort, search key and 30 s refresh.
 *
 *  ``host`` holds the items as its children: a CSS grid, a column, or a table body. Every row must be the
 *  same height (the CSS of the three library views sees to that); the rows that are not drawn are stood in
 *  for by padding on the host, or by two spacer rows in a table, so the page keeps its full height and the
 *  scroll bar stays true. ``html(item)`` is one element per item and ``key(item)`` its identity: when the
 *  data changes (``set``), elements whose HTML did not change stay in the page, so covers do not flicker.
 *  The listeners end with ``signal``. */
function windowedList({ host, items, html, key, signal }) {
  const inTable = host.tagName === "TBODY";
  const tpl = document.createElement("template");
  let first = 0, last = 0;     // the items in the page: [first, last)
  let nodes = [], htmls = [], keys = [];
  let perRow = 1, stride = 0;  // items per row; the height of a row and the gap under it
  let windowed = false, frame = 0;
  const padTop = inTable ? document.createElement("tr") : null, padEnd = inTable ? document.createElement("tr") : null;
  if (inTable) for (const tr of [padTop, padEnd]) { tr.className = "win-pad"; tr.setAttribute("aria-hidden", "true"); tr.innerHTML = "<td></td>"; }
  host.style.overflowAnchor = "none";  // the browser must not "correct" the scroll position while rows are swapped

  const make = list => { tpl.innerHTML = list.join(""); return [...tpl.content.children]; };
  /** Hold the place of the rows above and below the ones drawn. */
  const pad = (top, end) => {
    if (!inTable) { host.style.paddingTop = top ? `${top}px` : ""; host.style.paddingBottom = end ? `${end}px` : ""; return; }
    for (const [tr, px, where] of [[padTop, top, "afterbegin"], [padEnd, end, "beforeend"]]) {
      if (!px) { tr.remove(); continue; }
      tr.firstChild.style.height = `${px}px`;
      if (tr.parentNode !== host) host.insertAdjacentElement(where, tr);
    }
  };
  /** Put items [a, b) in the page. Elements already there are kept when their HTML is unchanged. */
  const show = (a, b) => {
    const old = new Map();
    nodes.forEach((el, i) => old.set(keys[i], [el, htmls[i]]));
    const nextHtml = [], nextKeys = [], fresh = [];
    for (let i = a; i < b; i++) {
      const h = html(items[i]), k = key(items[i]), had = old.get(k);
      nextHtml.push(h); nextKeys.push(k);
      if (!had || had[1] !== h) fresh.push(h);
    }
    const made = make(fresh);
    if (made.length !== fresh.length) throw new Error("A list item must be exactly one element");
    let m = 0;
    const next = nextKeys.map((k, i) => { const had = old.get(k); return had && had[1] === nextHtml[i] ? had[0] : made[m++]; });
    const keep = new Set(next);
    nodes.forEach(el => { if (!keep.has(el)) el.remove(); });
    // Walk the page and the wanted order together: an element already in its place is not touched.
    let at = inTable && padTop.parentNode === host ? padTop.nextElementSibling : host.firstElementChild;
    for (const el of next) {
      if (el === at) at = at.nextElementSibling;
      else host.insertBefore(el, at);
    }
    nodes = next; htmls = nextHtml; keys = nextKeys; first = a; last = b;
  };
  /** Items per line and the height of a line, read from what is drawn. Taken between the second and third
   *  line: the first row of a table has no border above it and is a pixel shorter than the rest. */
  const measure = () => {
    const tops = nodes.slice(0, 400).map(el => el.getBoundingClientRect().top);
    const second = tops.findIndex(t => t > tops[0] + 1);
    const third = second < 1 ? -1 : tops.findIndex(t => t > tops[second] + 1);
    if (third < 0) return false;
    perRow = second;
    stride = tops[third] - tops[second];
    return stride > 0;
  };
  /** Draw what the scroll position shows. ``again``: the data changed, so draw even if the range did not. */
  const draw = (again = false) => {
    if (!windowed) { if (again) show(0, items.length); pad(0, 0); return; }
    const rows = Math.ceil(items.length / perRow);
    const above = -host.getBoundingClientRect().top;  // how far the top of the list is above the screen
    const margin = Math.max(innerHeight, 700);        // drawn beyond the screen on both sides, for fast scrolling
    const lines = Math.ceil((innerHeight + 2 * margin) / stride);
    const r0 = Math.max(0, Math.min(rows - lines, Math.floor((above - margin) / stride)));
    const r1 = Math.min(rows, r0 + lines);
    const a = r0 * perRow, b = Math.min(items.length, r1 * perRow);
    if (!again && a === first && b === last) return;
    show(a, b);
    pad(r0 * stride, (rows - r1) * stride);
  };
  /** Start over: decide whether the list needs a window, and learn the size of a row. */
  const layout = () => {
    windowed = false;
    pad(0, 0);
    if (items.length > WINDOW_FROM) {
      show(0, Math.min(items.length, Math.max(WINDOW_FROM, last - first)));
      windowed = measure();
    }
    draw(true);
  };
  const onScroll = () => { frame ||= requestAnimationFrame(() => { frame = 0; if (host.isConnected) draw(); }); };
  addEventListener("scroll", onScroll, { passive: true, signal });
  // A different width means different columns and row heights: measure again.
  let width = host.clientWidth;
  const sized = new ResizeObserver(() => {
    if (host.clientWidth === width && windowed) return onScroll();
    width = host.clientWidth;
    if (items.length > WINDOW_FROM && (windowed ? measure() : (layout(), false))) draw(true);
  });
  sized.observe(host);
  addEventListener("resize", onScroll, { signal });
  signal?.addEventListener("abort", () => { sized.disconnect(); cancelAnimationFrame(frame); });

  layout();
  return {
    /** New data: draw the part on screen again, in place. */
    set(next) {
      const was = items.length > WINDOW_FROM;
      items = next;
      if (was !== (items.length > WINDOW_FROM) || (items.length > WINDOW_FROM && !windowed)) layout();
      else draw(true);
    },
    /** The scroll position was set by hand (coming back to the library): draw there now, not a frame later. */
    sync() { draw(); },
    get drawn() { return nodes.length; },
  };
}

// ================================================================== library

/** The library. ``fresh`` = false redraws from the data already loaded (after a sort or view change). */
let libAbort = null;      // ends the listeners of the library page that is open
let currentPath = null;   // the page that is open ("/", "/series/12" ...)
let libScroll = 0;        // how far the library was scrolled when it was left
let libScrollBack = null; // set while coming back to the library from a series: scroll there again
async function libraryPage(fresh = true) {
  const token = routeToken;
  const keepY = fresh ? null : window.scrollY;  // a redraw (sort, poster size) stays where the page was
  libAbort?.abort();
  libAbort = new AbortController();
  const { signal } = libAbort;
  await getSources();
  // Coming back to the library: show the list loaded before at once, and load the current one behind it.
  const atHand = fresh && filterCache ? libraryAtHand() : null;
  let [series, finfo] = atHand ? [atHand, filterCache] : await Promise.all([getLibrary(fresh), getFilters(fresh)]);
  // The user may have moved on while the data loaded (a redraw is not a route change, so check here).
  if (token !== routeToken || signal.aborted) return;

  const sorts = LIBRARY_SORTS;
  if (!sorts[ui.sort]) ui.sort = "title";
  if (ui.sortDir !== "asc" && ui.sortDir !== "desc") ui.sortDir = sorts[ui.sort][2];
  if (!LIBRARY_VIEWS[ui.libView]) ui.libView = "posters";
  let text = $("#searchInput").value.trim().toLowerCase();

  // Sonarr-style: the active sort option carries an arrow; picking it again flips the direction.
  const sortItems = () => Object.entries(sorts).map(([k, [label]]) => {
    const on = k === ui.sort;
    return `<button data-sort="${k}" class="${on ? "on" : ""}" aria-pressed="${on}" title="${on ? "Pick again to reverse" : ""}">
      <span class="check">${on ? icon(ui.sortDir === "asc" ? "up" : "down") : ""}</span>${esc(label)}
      ${on ? `<span class="dir muted small">${ui.sortDir === "asc" ? "ascending" : "descending"}</span>` : ""}</button>`;
  }).join("") + `<hr><div class="label">Order</div>${[["asc", "up", "Ascending"], ["desc", "down", "Descending"]].map(([d, ic, l]) =>
    `<button data-sortdir="${d}" class="${ui.sortDir === d ? "on" : ""}" aria-pressed="${ui.sortDir === d}"><span class="check">${icon(ic)}</span>${l}</button>`).join("")}`;
  // Sonarr's filter menu: the predefined filters, then the custom ones by name, then "Custom Filters" to manage them.
  const filterItems = () => {
    const cur = selectedFilter(finfo);
    const item = (k, label) => `<button data-filter="${esc(String(k))}" class="${k === cur ? "on" : ""}" aria-pressed="${k === cur}">
      <span class="check">${k === cur ? icon("check") : ""}</span><span class="grow">${esc(label)}</span>
      <span class="count muted small">${series.filter(inFilter(k)).length}</span></button>`;
    const custom = [...finfo.custom].sort((a, b) => a.label.localeCompare(b.label));
    return finfo.predefined.map(f => item(f.key, f.label)).join("")
      + (custom.length ? `<hr><div class="label">Custom filters</div>${custom.map(f => item(f.id, f.label)).join("")}` : "")
      + `<hr><button data-custom-filters><span class="check">${icon("settings")}</span>Custom Filters</button>`;
  };
  const filterOn = () => selectedFilter(finfo) !== "all";

  view.innerHTML = `
    <div class="toolbar">
      <button class="tbtn" id="checkAll">${icon("refresh")}<span id="checkLabel">Update All</span></button>
      <a class="tbtn" href="#/add">${icon("plus")}Add New</a>
      <div class="spacer"></div>
      <div class="seg hide-sm" role="group" aria-label="View">
        ${[["posters", "grid", "Posters"], ["overview", "overview", "Overview"], ["table", "table", "Table"]].map(([k, ic, l]) =>
          `<button data-view="${k}" class="${ui.libView === k ? "on" : ""}" title="${l}" aria-label="${l}">${icon(ic)}</button>`).join("")}
      </div>
      <div class="sep"></div>
      <button class="tbtn" id="viewCycle" style="display:none">${icon("grid")}View</button>
      <details class="menu" id="sortMenu"><summary class="tbtn">${icon("sort")}Sort</summary>
        <div class="menu-pop"><div class="label">Sort</div>${sortItems()}</div></details>
      <details class="menu" id="filterMenu"><summary class="tbtn" id="filterBtn">${icon("filter")}<span>Filter</span></summary>
        <div class="menu-pop"><div class="label">Filter</div><div id="filterItems"></div></div></details>
      <details class="menu" id="optMenu"><summary class="tbtn">${icon("settings")}Options</summary>
        <div class="menu-pop">
          <div class="label">Poster size</div>
          ${[["s", "Small"], ["m", "Medium"], ["l", "Large"]].map(([k, l]) => `<button data-size="${k}"><span class="check">${ui.posterSize === k ? icon("check") : ""}</span>${l}</button>`).join("")}
          <hr><button data-detail><span class="check">${ui.showDetail ? icon("check") : ""}</span>Show title and progress</button>
        </div></details>
    </div>
    <div class="page">
      <div id="activeFilter"></div>
      <div id="grid"></div>
      <div class="lib-footer" id="libFooter"></div>
    </div>`;

  const matchesText = s => !text || s.title.toLowerCase().includes(text) || (s.library_title || "").toLowerCase().includes(text)
    || (s.alt_titles || []).some(a => a.toLowerCase().includes(text));
  // The whole library in the chosen order, sorted once per load: typing in the search box only filters it.
  let ordered = null, orderedFrom = null;
  const inOrder = () => {
    if (orderedFrom !== series) { ordered = sortSeries(series, ui.sort, ui.sortDir); orderedFrom = series; }
    return ordered;
  };
  let shown = [];
  let list = null, listView = "";  // the windowed list in #grid, and which view it draws

  const render = () => {
    const key = selectedFilter(finfo);
    // The filter menu and its button: redrawn with every render so counts and custom filters stay current.
    if (!$("#filterMenu").open) $("#filterItems").innerHTML = filterItems();
    $("#filterBtn").classList.toggle("on", filterOn());
    $("#filterBtn").title = filterOn() ? `Filter: ${filterLabel(finfo, key)}` : "";
    $("#checkLabel").textContent = filterOn() || text ? "Update Filtered" : "Update All";
    $("#activeFilter").innerHTML = filterOn() ? `<div class="filter-chip">${icon("filter")}<span>${esc(filterLabel(finfo, key))}</span>
      <button class="icon-btn" id="clearChip" aria-label="Clear filter" title="Clear filter">${icon("x")}</button></div>` : "";

    shown = inOrder().filter(inFilter(key)).filter(matchesText);
    const grid = $("#grid");
    const viewNow = shown.length ? ui.libView : "";
    if (!series.length) {
      grid.innerHTML = emptyState("library", "Your library is empty", "Add a series to index its chapters and start downloading them as CBZ files.", `<a class="btn primary" href="#/add">${icon("plus")} Add New Series</a>`);
    } else if (!shown.length) {
      // Sonarr: "All series are hidden due to the applied filter."
      const why = filterOn() && text ? "the applied filter and search" : filterOn() ? "the applied filter" : "the search";
      grid.innerHTML = emptyState("filter", "No series match", `All ${series.length} series are hidden by ${why}.`,
        `${filterOn() ? `<button class="btn" id="clearFilter">Clear filter</button>` : ""} ${text ? `<button class="btn ghost" id="clearSearch">Clear search</button>` : ""}`);
    } else if (list && listView === viewNow) {
      list.set(shown);  // same view, new data: only what is on screen is drawn again, and only where it changed
    } else {
      const v = LIBRARY_VIEWS[viewNow];
      grid.innerHTML = v.shell();
      list = windowedList({ host: $(v.host, grid), items: shown, html: v.item, key: s => s.id, signal });
    }
    if (!viewNow) list = null;
    listView = viewNow;
    // Like Sonarr's footer, the totals are for the series on screen (the filtered list).
    const totals = shown.reduce((a, s) => {
      const st = seriesStats(s);
      a.mon += s.monitored ? 1 : 0; a.ongoing += s.status === "ongoing" ? 1 : 0;
      a.ch += st.avail; a.have += s.downloaded_count; a.missing += s.monitored ? st.missing : 0;
      return a;
    }, { mon: 0, ongoing: 0, ch: 0, have: 0, missing: 0 });
    $("#libFooter").innerHTML = series.length ? `
      <div class="legend">
        <span><i class="caught-up"></i>Ongoing, all downloaded</span><span><i class="complete"></i>Completed, all downloaded</span>
        <span><i class="missing"></i>Missing chapters</span><span><i class="active"></i>Downloading</span>
        <span><i class="failed"></i>Failed downloads</span><span><i class="unmonitored"></i>Unmonitored</span>
      </div>
      <div class="stats">
        <span><b>${shown.length}</b>${shown.length !== series.length ? ` of ${series.length}` : ""} series</span>
        <span><b>${totals.mon}</b> monitored</span><span><b>${totals.ongoing}</b> ongoing</span>
        <span><b>${totals.have}</b> / ${totals.ch} chapters</span><span><b>${totals.missing}</b> missing</span>
      </div>` : "";
  };
  const setFilter = k => { ui.filter = k; saveUi(); $("#filterMenu").open = false; render(); };
  // After a custom filter changed: the filters and which series are in them. Every 30 s: just the series, and
  // nothing is drawn when the server says the library is as it was.
  let loadedAt = Date.now();
  const reload = async (withFilters = true) => {
    const before = series;
    loadedAt = Date.now();
    const [now, info] = await Promise.all([getLibrary(true), withFilters ? getFilters(true) : finfo]);
    if (token !== routeToken || signal.aborted) return;
    [series, finfo] = [now, info];
    if (withFilters || series !== before) render();
  };
  // The Overview shows descriptions, which the other views do not load: fetch them when it is picked.
  const viewPicked = () => { saveUi(); render(); if (wantRich() && !libraryCache.rich) reload(false).catch(() => {}); };

  view.onclick = e => {
    const b = e.target.closest("button");
    if (!b) return;
    if (b.dataset.view) { ui.libView = b.dataset.view; $$("[data-view]").forEach(x => x.classList.toggle("on", x === b)); viewPicked(); }
    else if (b.dataset.sort) { pickSort(b.dataset.sort); libraryPage(false); }
    else if (b.dataset.sortdir) { ui.sortDir = b.dataset.sortdir; saveUi(); libraryPage(false); }
    else if (b.dataset.filter) setFilter(/^\d+$/.test(b.dataset.filter) ? Number(b.dataset.filter) : b.dataset.filter);
    else if (b.hasAttribute("data-custom-filters")) { $("#filterMenu").open = false; customFiltersModal(finfo, { onChange: reload, onSelect: setFilter }); }
    else if (b.id === "clearFilter" || b.id === "clearChip") setFilter("all");
    else if (b.id === "clearSearch") { $("#searchInput").value = ""; text = ""; render(); }
    else if (b.dataset.size) { ui.posterSize = b.dataset.size; ui.libView = "posters"; saveUi(); libraryPage(false); }
    else if (b.hasAttribute("data-detail")) { ui.showDetail = !ui.showDetail; saveUi(); libraryPage(false); }
  };
  // Update All checks the whole library; with a filter or search on, Sonarr's "Update Filtered" checks what is shown.
  $("#checkAll").onclick = async e => {
    const btn = e.currentTarget;
    btn.classList.add("spin");
    try {
      if (filterOn() || text) {
        await api("/series/refresh", { method: "POST", body: { series_ids: shown.map(s => s.id) } });
        toast(`Checking ${plural(shown.length, "series")} for new chapters`);
      } else {
        await api("/system/check-now", { method: "POST" });
        toast("Checking all monitored series for new chapters");
      }
    } finally { setTimeout(() => btn.classList.remove("spin"), 1500); }
    setTimeout(() => stillOn("#/") && reload(false), 6000);
  };
  // On phones the segmented view switch is hidden: one button cycles through the views.
  const cycle = $("#viewCycle");
  if (matchMedia("(max-width: 720px)").matches) {
    cycle.style.display = "";
    cycle.onclick = () => { const order = ["posters", "overview", "table"]; ui.libView = order[(order.indexOf(ui.libView) + 1) % 3]; viewPicked(); };
  }
  libFilterHook = v => { text = v.trim().toLowerCase(); render(); };
  render();
  // Back from a series: the library is where it was left. A redraw stays in place too.
  const y = libScrollBack ?? keepY;
  if (y != null) { window.scrollTo(0, y); list?.sync(); }
  // Keep the library current (progress, counts, which filters a series is in) while it is open and on screen.
  const refresh = () => {
    if (token === routeToken && !document.hidden && !document.querySelector(".modal-bg")) reload(false).catch(() => {});
  };
  const timer = setInterval(refresh, 30000);
  signal.addEventListener("abort", () => clearInterval(timer));
  document.addEventListener("visibilitychange", () => { if (Date.now() - loadedAt > 30000) refresh(); }, { signal });
  if (atHand) reload(true).catch(() => {});
}
let libFilterHook = null;

const adultPill = s => s.adult ? `<span class="pill adult plain" title="18+">18+</span>` : "";

// ================================================================== custom filters (Sonarr's filter builder)

/** The "Custom Filters" dialog: lists the saved filters (edit, delete) and opens the builder. Sonarr opens
 *  the builder straight away when there are none yet. */
function customFiltersModal(info, { onChange, onSelect }) {
  if (!info.custom.length) return filterBuilderModal(info, null, { onChange, onSelect });
  const list = () => [...info.custom].sort((a, b) => a.label.localeCompare(b.label)).map(f => `
    <div class="cf-row" data-id="${f.id}">
      <span class="grow">${esc(f.label)}<span class="faint small"> · ${plural(f.filters.length, "condition")}</span></span>
      <button class="btn small ghost" data-edit="${f.id}" aria-label="Edit ${esc(f.label)}">${icon("edit")} Edit</button>
      <button class="btn small ghost" data-del="${f.id}" aria-label="Delete ${esc(f.label)}">${icon("trash")}</button>
    </div>`).join("");
  modal({
    title: "Custom Filters",
    body: `<div class="cf-list">${list()}</div>`,
    foot: `<button class="btn" id="cfAdd">${icon("plus")} Add Custom Filter</button><span class="spacer"></span><button class="btn ghost" data-close>Close</button>`,
    onMount: (bg, close) => {
      $("#cfAdd", bg).onclick = () => { close(); filterBuilderModal(info, null, { onChange, onSelect }); };
      bg.addEventListener("click", async e => {
        const ed = e.target.closest("[data-edit]"), del = e.target.closest("[data-del]");
        if (ed) { close(); filterBuilderModal(info, info.custom.find(f => f.id === Number(ed.dataset.edit)), { onChange, onSelect }); }
        if (del) {
          const id = Number(del.dataset.del);
          const f = info.custom.find(x => x.id === id);
          close();
          if (!await confirmDialog({ title: "Delete custom filter", text: `Delete the filter <b>${esc(f.label)}</b>?`, ok: "Delete", danger: true })) return;
          await api(`/customfilter/${id}`, { method: "DELETE" });
          toast(`Deleted ${f.label}`, "success");
          // The fresh filters first, then the selection: the library and the Filter menu are drawn from the
          // same answer. (Drawn before it, the menu still listed the deleted filter until it was closed.)
          const inUse = ui.filter === id;
          try { await onChange(); } finally { if (inUse) onSelect("all"); }  // Sonarr: deleting the filter in use goes back to All
        }
      });
    },
  });
}

/** The filter builder: a label and conditions (field, test, value). Saving selects the filter, like Sonarr. */
function filterBuilderModal(info, existing, { onChange, onSelect }) {
  const fields = Object.fromEntries(info.fields.map(f => [f.key, f]));
  const blank = () => { const f = info.fields[0]; return { key: f.key, type: info.operators[f.type][0].key, value: defaultValue(f.type, info.operators[f.type][0].key) }; };
  const rows = existing ? existing.filters.map(c => ({ ...c, value: Array.isArray(c.value) ? [...c.value] : c.value })) : [blank()];
  let label = existing ? existing.label : "";

  function defaultValue(type, op) {
    if (type === "bool") return [true];
    if (type === "number") return 0;
    if (type === "date") return ["lessThan", "greaterThan"].includes(op) ? new Date().toISOString().slice(0, 10) : { time: "days", value: 7 };
    return [];
  }
  const optName = (key, v) => ((info.options[key] || []).find(o => String(o.id).toLowerCase() === String(v).toLowerCase()) || {}).name || v;

  const valueInput = (r, i) => {
    const f = fields[r.key];
    if (!f) return "";
    if (f.type === "bool") {
      const v = Array.isArray(r.value) ? r.value[0] : r.value;
      return `<select class="input" data-bool="${i}" aria-label="Value"><option value="true" ${v !== false ? "selected" : ""}>Yes</option><option value="false" ${v === false ? "selected" : ""}>No</option></select>`;
    }
    if (f.type === "number") return `<input class="input" type="number" step="any" data-num="${i}" value="${esc(r.value ?? "")}" aria-label="Value">`;
    if (f.type === "date") {
      if (["lessThan", "greaterThan"].includes(r.type)) return `<input class="input" type="date" data-date="${i}" value="${esc(typeof r.value === "string" ? r.value : "")}" aria-label="Date">`;
      const v = typeof r.value === "object" && !Array.isArray(r.value) && r.value ? r.value : { time: "days", value: 7 };
      return `<span class="cf-rel"><input class="input" type="number" min="0" step="any" data-reln="${i}" value="${esc(v.value)}" aria-label="How many">
        <select class="input" data-relu="${i}" aria-label="Unit">${info.time_units.map(u => `<option ${u === v.time ? "selected" : ""}>${u}</option>`).join("")}</select></span>`;
    }
    // exact, array and string: tags. Several tags match when any of them matches (for "is not" and "does not
    // contain": when none of them does).
    const vals = Array.isArray(r.value) ? r.value : r.value != null && r.value !== "" ? [r.value] : [];
    const chips = vals.map((v, j) => `<span class="tag">${esc(optName(r.key, v))}<button data-untag="${i}:${j}" aria-label="Remove ${esc(optName(r.key, v))}">${icon("x")}</button></span>`).join("");
    const opts = (info.options[r.key] || []).filter(o => !vals.some(v => String(v).toLowerCase() === String(o.id).toLowerCase()));
    const adder = f.type === "string"
      ? `<input class="input" data-text="${i}" placeholder="Type and press Enter" aria-label="Value">`
      : `<select class="input" data-pick="${i}" aria-label="Add a value"><option value="">${opts.length ? "Add…" : "Nothing else to add"}</option>${opts.map(o => `<option value="${esc(o.id)}">${esc(o.name)}</option>`).join("")}</select>`;
    return `<div class="tags">${chips}${adder}</div>`;
  };
  const rowHtml = (r, i) => {
    const f = fields[r.key] || info.fields[0];
    return `<div class="cf-cond" data-row="${i}">
      <select class="input" data-field="${i}" aria-label="Field">${info.fields.map(x => `<option value="${x.key}" ${x.key === r.key ? "selected" : ""}>${esc(x.label)}</option>`).join("")}</select>
      <select class="input" data-op="${i}" aria-label="Test">${info.operators[f.type].map(o => `<option value="${o.key}" ${o.key === r.type ? "selected" : ""}>${esc(o.label)}</option>`).join("")}</select>
      <div class="cf-value">${valueInput(r, i)}</div>
      <span class="cf-btns"><button class="btn icon ghost" data-addrow="${i}" title="Add a condition" aria-label="Add a condition">${icon("plus")}</button>
      <button class="btn icon ghost" data-delrow="${i}" title="Remove this condition" aria-label="Remove this condition" ${rows.length < 2 ? "disabled" : ""}>${icon("x")}</button></span>
    </div>`;
  };

  modal({
    title: existing ? "Edit Custom Filter" : "Add Custom Filter",
    body: `<label class="field"><span>Label</span><input class="input" id="cfLabel" value="${esc(label)}" maxlength="200" placeholder="For example: Ongoing manhwa with missing chapters"></label>
      <div class="field"><span>Filters</span><small class="muted">A series has to match every condition.</small></div>
      <div id="cfRows"></div><div class="cf-error err-text" id="cfError" role="alert"></div>`,
    foot: `<button class="btn ghost" id="cfCancel">Cancel</button><button class="btn primary" id="cfSave">Save</button>`,
    onMount: (bg, close) => {
      const draw = () => { $("#cfRows", bg).innerHTML = rows.map(rowHtml).join(""); };
      const commitText = () => $$("[data-text]", bg).forEach(inp => {
        const t = inp.value.trim();
        if (t) { const r = rows[Number(inp.dataset.text)]; r.value = [...(Array.isArray(r.value) ? r.value : []), t]; inp.value = ""; }
      });
      draw();
      $("#cfLabel", bg).oninput = e => { label = e.target.value; $("#cfError", bg).textContent = ""; };
      $("#cfCancel", bg).onclick = () => { close(); if (info.custom.length) customFiltersModal(info, { onChange, onSelect }); };
      bg.addEventListener("change", e => {
        const t = e.target, d = t.dataset;
        if (d.field != null) { const r = rows[d.field]; const f = fields[t.value]; r.key = f.key; r.type = info.operators[f.type][0].key; r.value = defaultValue(f.type, r.type); draw(); }
        else if (d.op != null) {
          const r = rows[d.op]; const wasAbs = ["lessThan", "greaterThan"].includes(r.type); r.type = t.value;
          if (fields[r.key].type === "date" && wasAbs !== ["lessThan", "greaterThan"].includes(r.type)) r.value = defaultValue("date", r.type);
          draw();
        }
        else if (d.bool != null) rows[d.bool].value = [t.value === "true"];
        else if (d.num != null) rows[d.num].value = t.value === "" ? "" : Number(t.value);
        else if (d.date != null) rows[d.date].value = t.value;
        else if (d.reln != null) rows[d.reln].value = { ...rows[d.reln].value, value: t.value === "" ? "" : Number(t.value) };
        else if (d.relu != null) rows[d.relu].value = { ...rows[d.relu].value, time: t.value };
        else if (d.pick != null && t.value) { const r = rows[d.pick]; r.value = [...(Array.isArray(r.value) ? r.value : []), t.value]; draw(); }
      });
      bg.addEventListener("keydown", e => {
        if (e.target.dataset.text != null && (e.key === "Enter" || e.key === ",")) { e.preventDefault(); commitText(); draw(); $(`[data-text="${e.target.dataset.text}"]`, bg)?.focus(); }
      });
      bg.addEventListener("click", e => {
        const b = e.target.closest("button");
        if (!b) return;
        if (b.dataset.addrow != null) { rows.splice(Number(b.dataset.addrow) + 1, 0, blank()); draw(); }
        else if (b.dataset.delrow != null && rows.length > 1) { rows.splice(Number(b.dataset.delrow), 1); draw(); }
        else if (b.dataset.untag) { const [i, j] = b.dataset.untag.split(":").map(Number); rows[i].value.splice(j, 1); draw(); }
      });
      $("#cfSave", bg).onclick = async () => {
        commitText();
        const err = $("#cfError", bg);
        if (!label.trim()) { err.textContent = "Give the filter a label."; $("#cfLabel", bg).focus(); return; }
        const btn = $("#cfSave", bg);
        btn.disabled = true;
        try {
          const body = { type: "series", label: label.trim(), filters: rows };
          const saved = existing ? await api(`/customfilter/${existing.id}`, { method: "PUT", body }) : await api("/customfilter", { method: "POST", body });
          close();
          await onChange();
          onSelect(saved.id);
          toast(`Showing ${saved.label}`, "success");
        } catch (ex) { err.textContent = ex.message; btn.disabled = false; }
      };
    },
  });
}

/** How wide a poster is drawn, for picking the cover copy: the smallest width of the chosen size, and a
 *  quarter more because the columns stretch to fill the row. */
const posterWidth = () => Math.round(1.25 * (matchMedia("(max-width: 720px)").matches ? { s: 84, m: 104, l: 150 } : { s: 132, m: 170, l: 220 })[ui.posterSize] || 212);
let posterDrawn = 212;

function posterCard(s) {
  const st = seriesStats(s);
  return `
    <a class="poster" href="#/series/${s.id}" title="${esc(s.title)}">
      <div class="art">${seriesCover(s.id, posterDrawn)}
        ${s.index_state === "review" || s.status !== "ongoing" || s.adult ? `<div class="corner">${adultPill(s)}${s.index_state === "review" ? `<span class="pill warning" title="Pick the right metadata entry">Match?</span>`
          : s.status !== "ongoing" ? `<span class="pill ${s.status}">${esc(s.status)}</span>` : ""}</div>` : ""}
        ${!s.monitored ? `<span class="unmon" title="Not monitored"></span>` : ""}</div>
      ${progressBar(st.have, st.avail, st.cls)}
      <div class="meta">
        <div class="t">${esc(s.title)}</div>
        <div class="s"><span>${s.latest_chapter_at ? ago(s.latest_chapter_at) : plural(s.chapter_count, "chapter")}</span><span>${esc(sitesLabel(s))}</span></div>
      </div>
    </a>`;
}

function overviewRow(s) {
  const st = seriesStats(s);
  return `
    <a class="ov" href="#/series/${s.id}">
      <div class="art">${seriesCover(s.id, 110)}</div>
      <div class="body">
        <h3>${s.monitored ? icon("bookmark") : ""}<span class="ellipsis">${esc(s.title)}</span></h3>
        <div class="facts">${adultPill(s)}<span class="pill ${s.status}">${esc(s.status)}</span>${s.type ? `<span>${esc(s.type)}</span>` : ""}<span>${esc(sitesLabel(s))}</span>
          ${s.authors?.length ? `<span>${esc(s.authors.join(", "))}</span>` : ""}
          ${s.latest_chapter_at ? `<span>Latest chapter ${ago(s.latest_chapter_at)}</span>` : ""}</div>
        ${s.description ? `<div class="desc">${esc(s.description)}</div>` : ""}
        ${progressBar(st.have, st.avail, st.cls)}
      </div>
    </a>`;
}

const LIBRARY_SORTS = {
  title: ["Title", s => (s.title || "").toLowerCase(), "asc"],
  updated: ["Latest chapter", s => s.latest_chapter_at || null, "desc"],
  added: ["Date added", s => s.added_at || null, "desc"],
  status: ["Status", s => s.status, "asc"],
  missing: ["Missing chapters", s => seriesStats(s).missing, "desc"],
  progress: ["Progress", s => seriesStats(s).pct, "desc"],
  chapters: ["Chapter count", s => s.chapter_count, "desc"],
};

/** Sort series by one of LIBRARY_SORTS. Empty values always go last; ties fall back to the title. */
function sortSeries(list, key, dir) {
  const val = LIBRARY_SORTS[key][1];
  const sign = dir === "desc" ? -1 : 1;
  const cmp = (x, y) => (typeof x === "string" ? byText(x, y) : x - y);
  return list.map(s => [val(s), s]).sort(([va, a], [vb, b]) => {
    if (va == null || vb == null) { if (va != null) return -1; if (vb != null) return 1; }
    else { const c = cmp(va, vb); if (c) return sign * c; }
    return byText(a.title, b.title);
  }).map(([, s]) => s);
}
/** Text order, as localeCompare gives it, from one collator: many times faster over a whole library. */
const byText = new Intl.Collator().compare;

/** Pick a sort: a new option starts in its natural direction, the current one flips. */
function pickSort(key) {
  if (ui.sort === key) ui.sortDir = ui.sortDir === "asc" ? "desc" : "asc";
  else { ui.sort = key; ui.sortDir = LIBRARY_SORTS[key][2]; }
  saveUi();
}

/** The table view: the head, and an empty body that the windowed list fills with tableRow()s. The columns
 *  have fixed widths (table.lib in the CSS): the rows come and go while scrolling, and must not move them. */
function libraryTable() {
  const th = (label, key, cls = "") => {
    const on = ui.sort === key;
    return `<th class="${cls} sortable ${on ? "sorted" : ""}" aria-sort="${on ? (ui.sortDir === "asc" ? "ascending" : "descending") : "none"}">
      <button data-sort="${key}">${label}${on ? icon(ui.sortDir === "asc" ? "up" : "down") : ""}</button></th>`;
  };
  return `<div class="table-wrap scroll"><table class="list lib">
    <thead><tr>${th("Series", "title")}<th class="hide-sm c-sites">Sites</th>${th("Status", "status", "c-status")}${th("Chapters", "progress", "c-chapters")}${th("Latest", "updated", "hide-sm c-date")}${th("Added", "added", "hide-sm c-date c-added")}</tr></thead>
    <tbody></tbody></table></div>`;
}

function tableRow(s) {
  const st = seriesStats(s);
  return `<tr>
    <td><a class="poster-cell" href="#/series/${s.id}">${seriesCover(s.id, 34)}<span>${esc(s.title)}${!s.monitored ? ` <span class="faint small">(unmonitored)</span>` : ""}</span></a></td>
    <td class="hide-sm muted c-sites"><span class="ellipsis">${esc(sitesLabel(s))}</span></td>
    <td><span class="pill ${s.status}">${esc(s.status)}</span></td>
    <td>${progressBar(st.have, st.avail, st.cls)}</td>
    <td class="hide-sm muted nowrap">${s.latest_chapter_at ? ago(s.latest_chapter_at) : ""}</td>
    <td class="hide-sm muted nowrap c-added">${fmtDate(s.added_at)}</td></tr>`;
}

/** The three views of the library: the element the items go in, and one item. */
const LIBRARY_VIEWS = {
  posters: {
    shell: () => { posterDrawn = posterWidth(); return `<div class="posters size-${ui.posterSize} ${ui.showDetail ? "" : "no-detail"}"></div>`; },
    host: ".posters", item: posterCard,
  },
  overview: { shell: () => `<div class="overview-list"></div>`, host: ".overview-list", item: overviewRow },
  table: { shell: libraryTable, host: "tbody", item: tableRow },
};

// ================================================================== add new

const addState = { q: "", results: null, indexer: null };
const indexerNames = ix => (ix.all || [ix]).map(x => x.name);

async function addPage() {
  const [sources, indexer] = await Promise.all([getSources(), getIndexer()]);
  const all = indexer.all || [indexer];
  if (!all.some(x => x.key === addState.indexer)) addState.indexer = indexer.key;
  view.innerHTML = `
    <div class="page">
      <div class="add-hero">
        <h1>Add New Series</h1>
        <p>Search ${esc(indexer.name)} by title (or paste its link). ManhuaScraper takes the details from there and finds the chapters on
          ${esc(sources.filter(x => x.enabled).map(x => x.name).join(", "))}. You can also paste a link to a series on one of those sites.
          ${all.length > 1 ? `Not on ${esc(indexer.name)}? Search ${esc(all.slice(1).map(x => x.name).join(" or "))} instead.` : ""}
          Keep your list on AniList, MyAnimeList or MangaUpdates? <a href="#/settings/lists">Import it</a>.</p>
        ${all.length > 1 ? `<div class="seg" id="addIx" role="group" aria-label="Search in" style="margin-bottom:10px">${all.map(x => `<button type="button" data-ix="${esc(x.key)}" class="${x.key === addState.indexer ? "on" : ""}">${esc(x.name)}</button>`).join("")}</div>` : ""}
        <form class="add-form" id="addForm">
          <input class="input big" type="search" id="addQuery" placeholder="e.g. Martial Peak, or https://…" autocomplete="off" enterkeyhint="search">
          <button class="btn primary">${icon("search")} Search</button>
        </form>
      </div>
      <div id="addResults" class="results"></div>
    </div>`;
  $("#addQuery").value = addState.q;
  if (!matchMedia("(max-width: 720px)").matches) $("#addQuery").focus();
  $("#addForm").onsubmit = e => { e.preventDefault(); addState.q = $("#addQuery").value.trim(); if (addState.q) runSearch(); };
  if ($("#addIx")) $("#addIx").onclick = e => {
    const b = e.target.closest("[data-ix]");
    if (!b || b.dataset.ix === addState.indexer) return;
    addState.indexer = b.dataset.ix;
    $$("[data-ix]", $("#addIx")).forEach(x => x.classList.toggle("on", x === b));
    addState.q = $("#addQuery").value.trim() || addState.q;
    if (addState.q) runSearch();
  };
  if (addState.results) renderResults();
}

const isSiteLink = q => /^https?:/.test(q) && !/(mangaupdates|mangadex)\.org|mangaupdates\.com/i.test(q)
  && !(indexerCache?.all || [indexerCache]).some(x => x && q.startsWith(x.url));

const skeletonResults = () => [1, 2, 3].map(() => `<div class="result"><div class="art skeleton"></div><div><div class="skeleton" style="height:16px;width:60%;border-radius:4px"></div><div class="skeleton" style="height:12px;width:40%;margin-top:8px;border-radius:4px"></div></div></div>`).join("");

async function runSearch() {
  const box = $("#addResults");
  const indexer = await getIndexer();
  const ixName = ((indexer.all || []).find(x => x.key === addState.indexer) || indexer).name;
  const site = isSiteLink(addState.q);
  box.innerHTML = skeletonResults();
  box.setAttribute("aria-busy", "true");
  try {
    if (site) {
      const sources = await getSources();
      const rows = await api(`/search?source=${encodeURIComponent(sources[0].key)}&q=${encodeURIComponent(addState.q)}`);
      addState.results = rows.map(r => ({ ...r, site: true }));
    } else {
      addState.results = await api(`/indexer/search?q=${encodeURIComponent(addState.q)}&indexer=${encodeURIComponent(addState.indexer || indexer.key)}`);
    }
  } catch (e) {
    box.innerHTML = emptyState("alert", `Searching ${site ? "the link" : ixName} failed`, esc(e.message));
    return;
  } finally { box.removeAttribute("aria-busy"); }
  if ($("#addResults")) renderResults();
}

function renderResults() {
  const box = $("#addResults");
  if (!addState.results.length) {
    const others = (indexerCache?.all || []).filter(x => x.key !== addState.indexer);
    box.innerHTML = emptyState("search", "No results", `Check the spelling, try another title, or paste a link to the series.${others.length ? ` Or search ${others.map(x => `<button class="link-btn" data-try-ix="${esc(x.key)}">${esc(x.name)}</button>`).join(" or ")}.` : ""}`);
    $$("[data-try-ix]", box).forEach(b => b.onclick = () => { const t = $(`#addIx [data-ix="${b.dataset.tryIx}"]`); if (t) t.click(); });
    return;
  }
  box.innerHTML = addState.results.map((r, i) => `
    <div class="result">
      <div class="art">${cover(r.cover_url || "", r.title)}</div>
      <div class="info" style="min-width:0">
        <div class="t">${esc(r.title)}</div>
        <div class="muted small result-facts">
          ${adultPill(r)}
          ${r.site ? `<span class="pill source plain">${esc(sourceName(r.source))}</span>` : ""}
          ${r.type ? `<span class="pill plain ${/novel/i.test(r.type) ? "warning" : "source"}">${esc(r.type)}</span>` : ""}
          ${r.year ? `<span>${esc(r.year)}</span>` : ""}
          ${r.latest_chapter ? `<span>${num(r.latest_chapter)} chapters</span>` : ""}
          ${r.url ? `<a href="${esc(r.url)}" target="_blank" rel="noopener">${esc(r.url.replace(/^https?:\/\/(www\.)?/, "").slice(0, 60))}</a>` : ""}
        </div>
        ${r.alt_titles?.length ? `<div class="faint small ellipsis">${esc(r.alt_titles.slice(0, 4).join(" · "))}</div>` : ""}
        ${r.description ? `<div class="muted small clamp-2">${esc(r.description)}</div>` : ""}
      </div>
      <div class="actions">
        ${r.library_id ? `<a class="btn" href="#/series/${r.library_id}">${icon("check")} In library</a>` : `<button class="btn primary" data-add="${i}">${icon("plus")} Add</button>`}
      </div>
    </div>`).join("");
  $$("[data-add]", box).forEach(b => b.onclick = () => addDialog(addState.results[+b.dataset.add]));
}

/** The library and the root folders (4.8.0), for the Add dialog and a series' Move. */
const rootName = f => f.main ? `${f.path} (library)` : f.path;
const rootRadios = (roots, picked) => `<div class="radio-cards" id="rootPick">${roots.map(f => `<label><input type="radio" name="root" value="${f.id}" ${f.id === picked ? "checked" : ""} ${f.writable ? "" : "disabled"}>
  <span><b>${esc(rootName(f))}</b><small>${f.writable ? `${f.free_bytes != null ? `${fmtBytes(f.free_bytes)} free · ` : ""}${f.series} series` : "Can't write here: not mounted, or read only"}</small></span></label>`).join("")}</div>`;

async function addDialog(r) {
  let roots = [];
  try { roots = await api("/rootfolders"); } catch { /* older server or a hiccup: no choice, the default is used */ }
  const picked = (roots.find(f => f.default) || roots[0] || {}).id;
  const opts = [
    ["all", "All chapters", "Download every chapter now, then new ones as they come out."],
    ["future", "Future chapters", "Only download chapters released from now on."],
    ["none", "None", "Index the series and its chapters, but download nothing."],
  ];
  modal({
    title: "Add series",
    body: `
      <div class="add-preview"><div class="art">${cover(r.cover_url || "", r.title)}</div>
        <div><div style="font-weight:650;font-size:16px">${esc(r.title)}</div>
          <div class="muted small" style="margin-top:4px">${r.site ? esc(sourceName(r.source)) : [r.type, r.year, r.latest_chapter ? `${num(r.latest_chapter)} chapters` : ""].filter(Boolean).map(esc).join(" · ")}</div>
          <div class="muted small" style="margin-top:8px">${r.site ? "The details come from the metadata index once a match is found." : "ManhuaScraper looks for it on every site and merges their chapter lists."}</div></div></div>
      <div class="field"><span>Monitor</span><div class="radio-cards">
        ${opts.map(([v, t, d], i) => `<label><input type="radio" name="mon" value="${v}" ${i === 0 ? "checked" : ""}><span><b>${t}</b><small>${d}</small></span></label>`).join("")}
      </div></div>
      ${roots.length > 1 ? `<div class="field"><span>Root folder</span>${rootRadios(roots, picked)}</div>` : ""}`,
    foot: `<button class="btn ghost" data-close>Cancel</button><button class="btn primary" id="mAdd">${icon("plus")} Add Series</button>`,
    onMount: (bg, close) => {
      $("#mAdd", bg).onclick = async e => {
        const btn = e.currentTarget;
        btn.disabled = true;
        btn.innerHTML = `<span class="spinner"></span> Finding chapters on every site…`;
        const monitor = $("input[name=mon]:checked", bg).value;
        try {
          const body = r.site ? { source: r.source, series_id: r.series_id, monitor } : { indexer_id: r.indexer_id, indexer: r.indexer, monitor };
          const root = $("input[name=root]:checked", bg);
          if (root) body.root_folder = +root.value;
          const { id } = await api("/series", { method: "POST", body });
          close();
          r.library_id = id;
          libraryCache.at = 0;
          toast(`Added ${r.title}`, "success");
          location.hash = `#/series/${id}`;
        } catch (err) {
          toast(err.message, "error");
          btn.disabled = false;
          btn.innerHTML = `${icon("plus")} Add Series`;
        }
      };
    },
  });
}

// ================================================================== series detail

const GROUP = 100;
const openGroups = {};  // series id -> Set of open group keys, kept while the page is open

function chapterGroups(chapters) {
  if (chapters.length <= 150) return [{ key: "all", label: "Chapters", items: chapters }];
  const map = new Map();
  for (const c of chapters) {
    const b = c.number <= 0 ? 0 : Math.floor((Math.ceil(c.number) - 1) / GROUP);
    if (!map.has(b)) map.set(b, []);
    map.get(b).push(c);
  }
  return [...map.entries()].sort((a, b) => b[0] - a[0]).map(([b, items]) => ({
    key: String(b), label: `Chapters ${b * GROUP + (b ? 1 : 0)}–${(b + 1) * GROUP}`, items,
  }));
}

/** Chapter filters on the series page. They sort chapters the same way the server counts them
 *  (manhuascraper/filters.py chapter_counts), so a tab's number matches the library's numbers for the series. */
const chOnDisk = c => c.state === "downloaded";
const chIgnored = c => !chOnDisk(c) && c.ignored;
const chLocked = c => !chOnDisk(c) && !c.ignored && (c.locked || c.state === "skipped");
const chNoSite = c => !chOnDisk(c) && !c.ignored && !chLocked(c) && !c.releases.length;
const chFilters = {
  all: ["All", () => true],
  missing: ["Missing", c => c.state === "missing" && !c.ignored && !chLocked(c) && c.releases.length > 0],
  downloaded: ["Downloaded", chOnDisk],
  queued: ["Queued", c => c.state === "queued" || c.state === "downloading"],
  // Like "Has failures" in the library: failed for good, or failed once and waiting for another try.
  failed: ["Failed", c => c.state === "failed" || (c.state === "queued" && !!c.error)],
  locked: ["Locked", chLocked],
  ignored: ["Ignored", chIgnored],
  nosite: ["Not on a site", chNoSite],
};

const INDEX_STATE = {
  linked: ["ok", "Matched"],
  pending: ["queued", "Matching…"],
  review: ["warning", "Needs a match"],
  none: ["source", "Site details"],
};

function linkStatus(lk) {
  if (lk.error) return `<span class="pill error" title="${esc(lk.error)}">Error</span>`;
  if (lk.warning) return `<span class="pill warning" title="${esc(lk.warning)}">Too many chapters</span>`;
  if (!lk.series_id) return lk.manual ? `<span class="pill skipped">Unlinked</span>` : `<span class="pill missing">Not found</span>`;
  return lk.manual ? `<span class="pill ok">Set by hand</span>` : `<span class="pill ok" title="Title match ${Math.round((lk.score || 0) * 100)}%">Found</span>`;
}

async function seriesPage(id) {
  const [sources, indexer] = await Promise.all([getSources(), getIndexer()]);
  const hash = `#/series/${id}`;
  let s = await api(`/series/${id}`);
  const selected = new Set();
  if (!chFilters[ui.chFilter]) ui.chFilter = "all";

  const header = () => {
    // The counts come from the server, the same ones the library and its filters use.
    const st = seriesStats(s);
    const latest = s.chapters.find(c => c.published_at);
    const locked = s.chapters.filter(c => c.locked).length;
    const [icls, ilabel] = INDEX_STATE[s.index_state] || ["", s.index_state];
    return `
      <div class="backdrop" style="background-image:url('${esc(s.cover)}')"></div>
      <div class="inner">
        <div class="cover">${cover(s.cover, s.title)}</div>
        <div class="main">
          <div class="top">
            <h1><button class="monitor-btn ${s.monitored ? "on" : ""}" id="mon" aria-pressed="${s.monitored}" title="${s.monitored ? "Monitored: new chapters download automatically. Click to stop." : "Not monitored. Click to monitor."}">${icon("bookmark")}</button><span>${esc(s.title)}</span></h1>
            ${s.library_title && s.library_title !== s.title ? `<div class="alt">In your library as <b>${esc(s.library_title)}</b></div>` : ""}
            ${s.alt_titles?.length ? `<div class="alt">${esc(s.alt_titles.filter(t => t !== s.library_title).slice(0, 3).join(" · "))}</div>` : ""}
            <div class="chips"><span class="pill ${s.status}">${esc(s.status)}</span>
              ${s.type ? `<span class="pill source plain">${esc(s.type)}</span>` : ""}
              <button class="pill ${icls} pill-btn" id="pickIndex" title="${s.index_state === "linked" ? `Details from ${esc(s.indexer_name)}` : s.index_state === "none" ? "Details from the download site" : "No metadata match yet"}. Click to change.">${esc(s.index_state === "linked" && s.indexer !== indexer.key ? `Matched · ${s.indexer_name}` : ilabel)}</button>
              ${s.monitored ? `<span class="pill ok plain">Monitored</span>` : `<span class="pill plain">Unmonitored</span>`}
              <button class="pill plain pill-btn ${s.adult ? "adult" : "adult-off"}" id="adultMark" aria-pressed="${s.adult}" title="${s.adult ? `Marked 18+ ${s.adult_source === "manual" ? "by you" : `by ${esc(s.indexer_name || "its genres")}`}. Click if it is not.` : "Not 18+. Click to mark it 18+."}">${s.adult ? "18+" : "Not 18+"}</button>
              ${s.forecast?.status === "delayed" ? `<a class="pill warning" href="#/calendar" title="${esc(s.forecast.note || "")}">Delayed</a>` : ""}
              ${s.forecast?.status === "hiatus" && s.forecast.hiatus_source === "detected" && s.status !== "hiatus" ? `<a class="pill hiatus" href="#/calendar" title="${esc(s.forecast.note || "")}">Probably on hiatus</a>` : ""}</div>
            ${progressBar(st.have, st.avail, st.cls)}
          </div>
          ${s.index_state === "review" ? `<div class="notice warning">${icon("alert")}<span>ManhuaScraper could not tell which ${esc(indexerNames(indexer).join(" or "))} entry this is. <button class="link-btn" id="pickIndex2">Pick the right one</button>, or <button class="link-btn" id="useSite">keep the details from ${esc(sitesLabel(s))}</button> if it is not listed there.</span></div>` : ""}
          <div class="facts">
            ${s.authors.length ? `<div><b>Author</b><span>${esc(s.authors.join(", "))}</span></div>` : ""}
            ${s.artists.length ? `<div><b>Artist</b><span>${esc(s.artists.join(", "))}</span></div>` : ""}
            <div><b>Chapters</b><span>${s.chapters.length}${locked ? ` (${locked} locked)` : ""}${s.latest_chapter ? ` <span class="muted">· ${esc(s.indexer_name || indexer.name)}: ${num(s.latest_chapter)}</span>` : ""}</span></div>
            ${s.year ? `<div><b>Year</b><span>${esc(s.year)}</span></div>` : ""}
            ${latest ? `<div><b>Latest</b><span>Ch. ${num(latest.number)} · ${ago(latest.published_at)}</span></div>` : ""}
            ${s.forecast && s.forecast.status !== "ended" ? `<div><b>Next</b><span title="${esc(s.forecast.note || (s.forecast.rhythm ? `Usually ${s.forecast.rhythm}, from ${s.forecast.releases} releases` : ""))}">${forecastText(s.forecast)}</span></div>` : ""}
            ${s.forecast?.rhythm ? `<div><b>Releases</b><span>${esc(s.forecast.rhythm[0].toUpperCase() + s.forecast.rhythm.slice(1))}</span></div>` : ""}
            ${s.rating ? `<div><b>Rating</b><span>${num(s.rating)} / 10 <span class="muted">· ${esc(s.indexer_name || indexer.name)}</span></span></div>` : ""}
            <div><b>List sites</b><span>${extrasLabel(s)} <button class="link-btn" id="pickExtras">Change</button></span></div>
            <div><b>Sites</b><span>${esc(sitesLabel(s))}</span></div>
            <div><b>Last checked</b><span>${ago(s.last_checked_at)}</span></div>
            <div><b>Folder</b><span>${esc(s.path || s.folder || "")}</span></div>
          </div>
          ${s.description ? `<div class="desc clamp" id="desc">${esc(s.description)}</div><button class="link-btn desc-more" id="descMore" hidden>Show more</button>` : ""}
          ${s.genres.length ? `<div class="tags" style="margin-top:12px">${s.genres.map(g => `<span>${esc(g)}</span>`).join("")}</div>` : ""}
          ${s.tags?.length ? `<div class="tags" style="margin-top:6px;opacity:.75">${s.tags.slice(0, 12).map(g => `<span>${esc(g)}</span>`).join("")}</div>` : ""}
        </div>
      </div>`;
  };

  const sitesCard = () => {
    const byKey = Object.fromEntries((s.links || []).map(l => [l.source, l]));
    const enabled = sources.filter(x => x.enabled);
    return `<div class="card sites-card"><div class="card-head"><h3>Sites</h3>
        <span class="muted small hide-sm">Chapters download from the first site that has them</span><div class="spacer"></div>
        <label class="small muted" for="prefSrc">Preferred</label>
        <select class="input small" id="prefSrc"><option value="">Default order</option>
          ${enabled.map(x => `<option value="${esc(x.key)}" ${s.preferred_source === x.key ? "selected" : ""}>${esc(x.name)}</option>`).join("")}</select>
      </div>
      <div class="table-wrap" style="border:0;border-radius:0"><table class="list">
        <tbody>${enabled.map(x => {
          const lk = byKey[x.key] || { source: x.key };
          const n = s.chapters.filter(c => c.releases.some(r => r.source === x.key)).length;
          return `<tr>
            <td class="nowrap"><b>${esc(x.name)}</b></td>
            <td style="min-width:0">${lk.series_id ? `<a href="${esc(lk.url || "#")}" target="_blank" rel="noopener">${esc(lk.title || lk.series_id)}</a> <span class="muted small">· ${plural(n, "chapter")}</span>` : `<span class="muted">${lk.manual ? "Not used for this series" : lk.last_searched_at ? "Not found by title" : "Not searched yet"}</span>`}
              ${lk.error ? `<div class="err-text">${esc(lk.error.slice(0, 200))}</div>` : ""}
              ${lk.warning ? `<div class="err-text">${esc(lk.warning)} <button class="link-btn" data-trust="${esc(x.key)}">Trust this site</button></div>` : ""}
              ${lk.trusted ? `<div class="muted small">All its chapters count. <button class="link-btn" data-untrust="${esc(x.key)}">Stop trusting</button></div>` : ""}</td>
            <td class="nowrap">${linkStatus(lk)}</td>
            <td class="act nowrap">
              <button class="btn small" data-link="${esc(x.key)}">${lk.series_id ? "Change" : "Find"}</button>
              ${lk.series_id ? `<button class="btn small icon ghost" data-unlink="${esc(x.key)}" title="Don't use this site for this series" aria-label="Unlink">${icon("x")}</button>` : ""}
            </td></tr>`;
        }).join("")}</tbody></table></div></div>`;
  };

  view.innerHTML = `
    <div class="toolbar">
      <button class="tbtn" id="refresh">${icon("refresh")}Refresh</button>
      <button class="tbtn" id="dlMissing">${icon("download")}Download Missing</button>
      <div class="sep"></div>
      <button class="tbtn" id="monToggle">${icon("bookmark")}<span id="monLabel"></span></button>
      <button class="tbtn" id="moveRoot">${icon("folder")}Move</button>
      <div class="spacer"></div>
      ${s.url ? `<a class="tbtn" href="${esc(s.url)}" target="_blank" rel="noopener">${icon("external")}${esc(s.indexer_name || indexer.name)}</a>` : ""}
      <button class="tbtn" id="del">${icon("trash")}Delete</button>
    </div>
    <section class="hero" id="hero"></section>
    <div class="page">
      <div id="sites"></div>
      <div class="chapter-tools">
        <div class="seg" id="chFilter" role="group" aria-label="Show chapters"></div>
        <div class="spacer"></div>
        <button class="btn small ghost" id="expandAll">Expand all</button>
      </div>
      <div id="groups"></div>
    </div>
    <div class="selection-bar" id="selBar" hidden></div>`;

  const renderHeader = () => {
    $("#hero").innerHTML = header();
    $("#monLabel").textContent = s.monitored ? "Unmonitor" : "Monitor";
    const d = $("#desc");
    if (d && d.scrollHeight > d.clientHeight + 4) {
      $("#descMore").hidden = false;
      $("#descMore").onclick = e => { d.classList.toggle("clamp"); e.target.textContent = d.classList.contains("clamp") ? "Show more" : "Show less"; };
    }
    $("#mon").onclick = toggleMonitor;
    $("#adultMark").onclick = toggleAdult;
    $("#pickIndex").onclick = () => indexerDialog(s, reload);
    $("#pickExtras").onclick = () => extrasDialog(s, reload);
    if ($("#pickIndex2")) $("#pickIndex2").onclick = () => indexerDialog(s, reload);
    if ($("#useSite")) $("#useSite").onclick = async e => {
      e.target.disabled = true;
      try {
        await useSiteDetails(s);
        reload();
      } catch (err) { toast(err.message, "error"); e.target.disabled = false; }
    };
    $("#sites").innerHTML = sitesCard();
    $("#prefSrc").onchange = async e => {
      try {
        s = await api(`/series/${id}`, { method: "PATCH", body: { preferred_source: e.target.value } });
        toast(e.target.value ? `${sourceName(e.target.value)} is tried first for this series` : "Using the default site order", "success");
      } catch (err) { toast(err.message, "error"); }
    };
  };

  const renderChapters = () => {
    const f = chFilters[ui.chFilter][1];
    const counts = Object.fromEntries(Object.entries(chFilters).map(([k, [, fn]]) => [k, s.chapters.filter(fn).length]));
    $("#chFilter").innerHTML = Object.entries(chFilters).filter(([k]) => k === "all" || counts[k] || k === ui.chFilter)
      .map(([k, [label]]) => `<button data-chf="${k}" class="${ui.chFilter === k ? "on" : ""}">${label} <span class="count">${counts[k]}</span></button>`).join("");
    const groups = chapterGroups(s.chapters);
    if (!openGroups[id]) openGroups[id] = new Set([groups[0]?.key]);
    const open = openGroups[id];
    const html = groups.map(g => {
      const items = g.items.filter(f);
      if (!items.length && ui.chFilter !== "all") return "";
      const avail = g.items.filter(chapterAvailable);
      const have = avail.filter(c => c.state === "downloaded").length;
      const cls = avail.some(c => c.state === "queued" || c.state === "downloading") ? "active" : avail.some(c => c.state === "failed") ? "failed"
        : have >= avail.length ? "complete" : s.monitored ? "missing" : "unmonitored";
      const isOpen = open.has(g.key) || groups.length === 1 || (ui.chFilter !== "all");
      const missingIds = avail.filter(c => c.state === "missing" || c.state === "failed").map(c => c.id);
      return `<section class="group ${isOpen ? "open" : ""}" data-group="${g.key}">
        <div class="group-head" role="button" tabindex="0" aria-expanded="${isOpen}">
          ${icon("chevron", "chev")}<h3>${esc(g.label)}</h3>
          <span class="muted small hide-sm">${plural(items.length, "chapter")}</span>
          <div class="spacer"></div>
          ${progressBar(have, avail.length, cls)}
          ${missingIds.length ? `<button class="btn small icon" data-dlgroup="${missingIds.join(",")}" title="Download ${missingIds.length} missing in this group" aria-label="Download missing in this group">${icon("download")}</button>` : ""}
        </div>
        <div class="group-body">${items.length ? `<table class="list">
          <thead><tr><th class="chk"><input type="checkbox" data-selgroup="${g.key}" aria-label="Select all in group"></th><th class="num">#</th><th>Title</th><th class="hide-sm">Sites</th><th class="hide-sm">Released</th><th>Status</th><th class="act"></th></tr></thead>
          <tbody>${items.map(chapterRow).join("")}</tbody></table>` : `<p class="muted" style="padding:14px">No chapters here.</p>`}</div>
      </section>`;
    }).join("");
    $("#groups").innerHTML = html || (s.chapters.length ? emptyState("filter", `No ${chFilters[ui.chFilter][0].toLowerCase()} chapters`) : emptyState("book", "No chapters found", "None of the sites has this series yet. Use Refresh, or link a site above."));
    renderSelection();
  };

  const siteBadges = c => c.releases.map(r => `<a class="site-badge ${c.downloaded_from === r.source ? "from" : ""} ${r.locked ? "locked" : ""}" href="${esc(r.url || "#")}" target="_blank" rel="noopener"
      title="${esc(sourceName(r.source))}${r.locked ? " (locked)" : ""}${r.manual ? " (set by hand)" : ""}${c.downloaded_from === r.source ? " · downloaded from here" : ""}">${esc(sourceName(r.source))}${r.manual ? " ✎" : ""}</a>`).join("");

  const chapterRow = c => {
    const label = c.ignored ? "ignored" : c.locked && (c.state === "skipped" || c.state === "missing") ? "locked" : c.state;
    const action = c.state === "queued" ? `<button class="btn small icon ghost" data-q="0" data-id="${c.id}" title="Remove from queue" aria-label="Remove from queue">${icon("x")}</button>`
      : c.state === "downloading" ? `<span class="spinner"></span>`
      : c.locked || c.ignored ? `<span class="faint" title="${c.ignored ? "Ignored" : "Locked on every site"}">${icon(c.ignored ? "x" : "lock")}</span>`
      : `<button class="btn small icon ghost" data-q="1" data-id="${c.id}" title="${c.state === "downloaded" ? "Download again" : "Download"}" aria-label="Download">${icon(c.state === "downloaded" ? "refresh" : "download")}</button>`;
    const title = c.title || `Chapter ${num(c.number)}`;
    return `<tr class="${selected.has(c.id) ? "selected" : ""}">
      <td class="chk"><input type="checkbox" value="${c.id}" ${selected.has(c.id) ? "checked" : ""} aria-label="Select chapter ${num(c.number)}"></td>
      <td class="num">${num(c.number)}</td>
      <td><div class="ch-title"><button class="link-btn plain" data-ch="${c.id}">${esc(title)}</button></div>
        ${c.error && c.state !== "downloaded" ? `<div class="err-text" title="${esc(c.error)}">${esc(c.error.slice(0, 160))}</div>` : ""}
        ${c.file_path ? `<div class="ch-sub hide-sm">${esc(c.file_path.split("/").pop())}${c.page_count ? ` · ${c.page_count} pages` : ""}</div>` : ""}
        <div class="ch-sub show-sm">${siteBadges(c) || `<span class="faint">No site</span>`} ${fmtDate(c.published_at)}</div></td>
      <td class="hide-sm"><div class="site-badges">${siteBadges(c) || `<span class="faint small">none</span>`}</div></td>
      <td class="hide-sm muted nowrap">${fmtDate(c.published_at)}</td>
      <td><span class="pill ${label}">${label}</span></td>
      <td class="act nowrap">${action}<button class="btn small icon ghost" data-ch="${c.id}" title="Chapter options" aria-label="Chapter options">${icon("more")}</button></td>
    </tr>`;
  };

  const renderSelection = () => {
    const bar = $("#selBar");
    bar.hidden = !selected.size;
    bar.innerHTML = `<b>${selected.size}</b> selected
      <button class="btn small primary" id="selDl">${icon("download")} Download</button>
      <button class="btn small" id="selUnq">Unqueue</button>
      <button class="btn small" id="selIgn">Ignore</button>
      <button class="btn small" id="selDel">${icon("trash")} Delete files</button>
      <button class="btn small icon ghost" id="selClear" aria-label="Clear selection">${icon("x")}</button>`;
    $("#selDl").onclick = () => queue([...selected], true);
    $("#selUnq").onclick = () => queue([...selected], false);
    $("#selIgn").onclick = () => chapterAction("/chapters/ignore", { ids: [...selected], ignored: true }, r => `Ignored ${plural(r.changed, "chapter")}`);
    $("#selDel").onclick = async () => {
      const ok = await confirmDialog({ title: `Delete ${plural(selected.size, "file")}?`, ok: "Delete", danger: true,
        text: "The downloaded CBZ files of the selected chapters are deleted. The chapters stay in the list as missing.",
        extra: `<label class="check-row"><input type="checkbox" id="ign"><span>Also ignore them, so they are not downloaded again</span></label>` });
      if (ok) chapterAction("/chapters/delete-files", { ids: [...selected], ignore: !!ok.ign }, r => `Deleted ${plural(r.deleted, "file")}`);
    };
    $("#selClear").onclick = () => { selected.clear(); renderChapters(); };
  };

  const reload = async () => {
    s = await api(`/series/${id}`);
    if (!stillOn(hash)) return;
    renderHeader();
    renderChapters();
  };
  const chapterAction = async (path, body, msg) => {
    try {
      const r = await api(path, { method: "POST", body });
      toast(msg(r), "success");
      selected.clear();
      await reload();
    } catch (e) { toast(e.message, "error"); }
  };
  const queue = (ids, on) => chapterAction("/chapters/queue", { ids, queue: on },
    r => on ? `Queued ${plural(r.changed, "chapter")}` : `Removed ${plural(r.changed, "chapter")} from the queue`);
  async function toggleAdult() {
    const res = await api(`/series/${id}`, { method: "PATCH", body: { adult: !s.adult } });
    libraryCache.at = 0;
    if (res.hidden) {  // 18+ content is hidden, so this series is gone from view now
      toast(`${s.title} is marked 18+ and hidden`, "success");
      location.hash = "#/";
      return;
    }
    s = res;
    toast(s.adult ? "Marked as 18+" : "No longer marked as 18+");
    renderHeader();
  }

  async function toggleMonitor() {
    s = await api(`/series/${id}`, { method: "PATCH", body: { monitored: !s.monitored } });
    libraryCache.at = 0;
    toast(s.monitored ? "Monitoring: new chapters will download automatically" : "No longer monitored");
    renderHeader();
    renderChapters();
  }

  $("#sites").addEventListener("click", async e => {
    const l = e.target.closest("[data-link]");
    if (l) return linkDialog(s, l.dataset.link, reload);
    const tr = e.target.closest("[data-trust], [data-untrust]");
    if (tr) {
      const key = tr.dataset.trust || tr.dataset.untrust, trusted = !!tr.dataset.trust;
      if (trusted) {
        const ok = await confirmDialog({ title: `Trust ${sourceName(key)} for this series?`, ok: "Trust",
          text: "All the chapters it lists are added, even ones the indexer and the other sites don't know." });
        if (!ok) return;
      }
      try { s = await api(`/series/${id}/sources/${key}/trust`, { method: "PUT", body: { trusted } }); renderHeader(); renderChapters(); } catch (err) { toast(err.message, "error"); }
      return;
    }
    const u = e.target.closest("[data-unlink]");
    if (u) {
      const ok = await confirmDialog({ title: `Stop using ${sourceName(u.dataset.unlink)} for this series?`, ok: "Unlink",
        text: "Its chapters are no longer downloaded from there. Files you already have stay." });
      if (!ok) return;
      try { s = await api(`/series/${id}/sources/${u.dataset.unlink}`, { method: "DELETE" }); renderHeader(); renderChapters(); } catch (err) { toast(err.message, "error"); }
    }
  });
  // One delegated handler for the whole chapter area.
  $("#groups").addEventListener("click", e => {
    const t = e.target;
    const dl = t.closest("[data-dlgroup]");
    if (dl) { e.stopPropagation(); return queue(dl.dataset.dlgroup.split(",").map(Number), true); }
    const q = t.closest("[data-q]");
    if (q) return queue([+q.dataset.id], q.dataset.q === "1");
    const chb = t.closest("[data-ch]");
    if (chb) return chapterDialog(s, s.chapters.find(c => c.id === +chb.dataset.ch), reload);
    if (t.closest("a")) return;
    const head = t.closest(".group-head");
    if (head) {
      const g = head.parentElement;
      g.classList.toggle("open");
      head.setAttribute("aria-expanded", g.classList.contains("open"));
      const set = openGroups[id];
      g.classList.contains("open") ? set.add(g.dataset.group) : set.delete(g.dataset.group);
    }
  });
  $("#groups").addEventListener("keydown", e => { if ((e.key === "Enter" || e.key === " ") && e.target.classList.contains("group-head")) { e.preventDefault(); e.target.click(); } });
  $("#groups").addEventListener("change", e => {
    const t = e.target;
    if (t.dataset.selgroup) {
      $$("tbody input[type=checkbox]:not(:disabled)", t.closest(".group")).forEach(c => { c.checked = t.checked; t.checked ? selected.add(+c.value) : selected.delete(+c.value); c.closest("tr").classList.toggle("selected", t.checked); });
    } else if (t.type === "checkbox") {
      t.checked ? selected.add(+t.value) : selected.delete(+t.value);
      t.closest("tr").classList.toggle("selected", t.checked);
    }
    renderSelection();
  });
  $("#chFilter").onclick = e => { const b = e.target.closest("[data-chf]"); if (b) { ui.chFilter = b.dataset.chf; saveUi(); renderChapters(); } };
  $("#expandAll").onclick = e => {
    const all = $$(".group", $("#groups"));
    const expand = all.some(g => !g.classList.contains("open"));
    all.forEach(g => { g.classList.toggle("open", expand); expand ? openGroups[id].add(g.dataset.group) : openGroups[id].delete(g.dataset.group); });
    e.target.textContent = expand ? "Collapse all" : "Expand all";
  };
  $("#monToggle").onclick = toggleMonitor;
  $("#moveRoot").onclick = () => moveDialog(s, reload);
  $("#refresh").onclick = async e => {
    const b = e.currentTarget;
    b.disabled = true; b.classList.add("spin");
    try {
      const r = await api(`/series/${id}/refresh`, { method: "POST" });
      toast(r.new_chapters ? `Found ${plural(r.new_chapters, "new chapter")}` : "No new chapters", "success");
      await reload();
    } catch (err) { toast(err.message, "error"); }
    b.disabled = false; b.classList.remove("spin");
  };
  $("#dlMissing").onclick = async () => {
    const r = await api(`/series/${id}/download-missing`, { method: "POST" });
    toast(r.queued ? `Queued ${plural(r.queued, "chapter")}` : "Nothing missing to download", "success");
    await reload();
  };
  $("#del").onclick = async () => {
    const r = await confirmDialog({
      title: `Delete ${s.title}?`, ok: "Delete", danger: true,
      text: "The series and its chapter list are removed from ManhuaScraper.",
      extra: `<label class="check-row"><input type="checkbox" id="delFiles"><span>Also delete the CBZ files ManhuaScraper downloaded<br><span class="muted small">${esc(s.folder || "")}</span></span></label>`,
    });
    if (!r) return;
    await api(`/series/${id}?delete_files=${!!r.delFiles}`, { method: "DELETE" });
    libraryCache.at = 0;
    toast(`Deleted ${s.title}`);
    location.hash = "#/";
  };

  renderHeader();
  renderChapters();

  // Live-update while chapters of this series are queued or downloading, or the match is pending.
  every(3000, async () => {
    if (!stillOn(hash) || !(s.index_state === "pending" || s.chapters.some(c => c.state === "queued" || c.state === "downloading"))) return;
    const fresh = await api(`/series/${id}`).catch(() => null);
    if (!fresh || !stillOn(hash) || $(".modal-bg")) return;
    const changed = fresh.index_state !== s.index_state || fresh.chapters.length !== s.chapters.length || fresh.chapters.some((c, i) => c.state !== s.chapters[i].state);
    s = fresh;
    if (changed) { renderHeader(); renderChapters(); }
  });
}

/** Pick the metadata entry of a series (or merge it into the series that already has it). */
async function useSiteDetails(s) {
  await api(`/series/${s.id}/indexer`, { method: "DELETE" });
  libraryCache.at = 0;
  toast(`${s.title} now takes its details from ${sitesLabel(s)}`, "success");
}

async function indexerDialog(s, done) {
  const indexer = await getIndexer();
  const all = indexer.all || [indexer];
  let ix = all.some(x => x.key === s.indexer) ? s.indexer : indexer.key;
  const names = all.map(x => x.name).join(" or ");
  modal({
    title: "Metadata entry",
    body: `
      <p class="muted small" style="margin-top:0">Title, authors, cover, description and status come from this entry. Search by title or paste its ${esc(names)} link.
        If the series is on none of them, keep the details from its download site.</p>
      ${all.length > 1 ? `<div class="seg" id="ixPick" role="group" aria-label="Search in" style="margin-bottom:10px">${all.map(x => `<button type="button" data-ix="${esc(x.key)}" class="${x.key === ix ? "on" : ""}">${esc(x.name)}</button>`).join("")}</div>` : ""}
      <form class="add-form compact" id="ixForm"><input class="input" id="ixQ" type="search" value="${esc(s.library_title || s.title)}"><button class="btn primary">${icon("search")}</button></form>
      <div id="ixRes" class="results compact"></div>`,
    foot: `${s.index_state !== "none" ? `<button class="btn ghost" id="ixNone">Use site details</button>` : ""}<div class="spacer"></div><button class="btn ghost" data-close>Close</button>`,
    onMount: (bg, close) => {
      const search = async () => {
        const box = $("#ixRes", bg);
        box.innerHTML = `<div class="loading"><span class="spinner"></span></div>`;
        try {
          const rows = await api(`/indexer/search?q=${encodeURIComponent($("#ixQ", bg).value.trim())}&indexer=${encodeURIComponent(ix)}`);
          box.innerHTML = rows.length ? rows.map((r, i) => `<div class="result">
              <div class="art">${cover(r.cover_url || "", r.title)}</div>
              <div style="min-width:0"><div class="t">${esc(r.title)}</div>
                <div class="muted small">${[r.type, r.year, r.latest_chapter ? `${num(r.latest_chapter)} ch` : ""].filter(Boolean).map(esc).join(" · ")}
                  ${r.url ? ` · <a href="${esc(r.url)}" target="_blank" rel="noopener">open</a>` : ""}</div></div>
              <div class="actions">${r.indexer === s.indexer && r.indexer_id === s.indexer_id ? `<span class="pill ok">Current</span>` : `<button class="btn small primary" data-pick="${i}">Use</button>`}</div></div>`).join("")
            : emptyState("search", "No results", all.length > 1 ? "Try the other index above, or use the site's details." : "Try another title, or use the site's details.");
          $$("[data-pick]", box).forEach(b => b.onclick = () => pick(rows[+b.dataset.pick]));
        } catch (e) { box.innerHTML = emptyState("alert", "Search failed", esc(e.message)); }
      };
      const pick = async r => {
        try {
          await api(`/series/${s.id}/indexer`, { method: "PUT", body: { indexer_id: r.indexer_id, indexer: r.indexer } });
          close();
          libraryCache.at = 0;
          toast(`Linked to ${r.title}`, "success");
          done();
        } catch (e) {
          if (e.status !== 409) return toast(e.message, "error");
          const ok = await confirmDialog({ title: "Already in your library", ok: "Merge", text:
            `${esc(e.detail.title)} is already in the library with this entry. Merge this series into it? Its sites, chapters and downloaded files move over; nothing is deleted.` });
          if (!ok) return;
          await api(`/series/${s.id}/merge`, { method: "POST", body: { into: e.detail.series_id } });
          close();
          libraryCache.at = 0;
          toast("Merged", "success");
          location.hash = `#/series/${e.detail.series_id}`;
        }
      };
      $("#ixForm", bg).onsubmit = e => { e.preventDefault(); search(); };
      if ($("#ixPick", bg)) $("#ixPick", bg).onclick = e => {
        const b = e.target.closest("[data-ix]");
        if (!b || b.dataset.ix === ix) return;
        ix = b.dataset.ix;
        $$("[data-ix]", bg).forEach(x => x.classList.toggle("on", x === b));
        search();
      };
      if ($("#ixNone", bg)) $("#ixNone", bg).onclick = async e => {
        e.target.disabled = true;
        try { await useSiteDetails(s); close(); done(); } catch (err) { toast(err.message, "error"); e.target.disabled = false; }
      };
      search();
    },
  });
}

/** Point a series at the right entry on one site. */
/** Which AniList and MangaDex entries go into the folder's manhua.json, and where chapter names come from. */
function extrasLabel(s) {
  const e = s.extras;
  if (!e) return `<span class="muted">Not looked up yet</span>`;
  const parts = [e.anilist_id ? `<a href="${esc(e.anilist_url)}" target="_blank" rel="noopener">AniList</a>` : "",
    e.mangadex_id ? `<a href="${esc(e.mangadex_url)}" target="_blank" rel="noopener">MangaDex</a>` : ""].filter(Boolean);
  const what = [e.characters ? plural(e.characters, "character") : "", e.chapter_names ? plural(e.chapter_names, "chapter name") : ""].filter(Boolean);
  return parts.length ? `${parts.join(" · ")}${what.length ? ` <span class="muted">· ${esc(what.join(", "))}</span>` : ""}${e.manual ? ` <span class="muted">(picked by you)</span>` : ""}`
    : `<span class="muted">${e.error ? esc(e.error.slice(0, 120)) : "Not found on AniList or MangaDex"}</span>`;
}

function extrasDialog(s, done) {
  const e = s.extras || {};
  modal({
    title: `List-site entries for ${s.title}`,
    body: `
      <p class="small" style="margin-top:0">These AniList and MangaDex entries are written into the series folder (<code>manhua.json</code>), so reader apps match the series exactly, and MangaDex gives the chapter names in each CBZ. Paste the right pages if the ones found are wrong, or leave a box empty to use none.</p>
      <form id="exForm">
        <div class="field"><span>AniList page</span><input class="input" id="exAl" placeholder="https://anilist.co/manga/…" value="${esc(e.anilist_url || "")}"></div>
        <div class="field"><span>MangaDex page</span><input class="input" id="exMd" placeholder="https://mangadex.org/title/…" value="${esc(e.mangadex_url || "")}"></div>
        <button hidden></button>
      </form>`,
    foot: `<button class="btn ghost" id="exAuto">Find automatically</button><div class="spacer"></div><button class="btn ghost" data-close>Cancel</button><button class="btn primary" id="exSave">Save</button>`,
    onMount: (bg, close) => {
      const run = async (fn, msg) => {
        $$("button", bg).forEach(b => { b.disabled = true; });
        try { await fn(); close(); toast(msg, "success"); done(); }
        catch (err) { toast(err.message, "error"); $$("button", bg).forEach(b => { b.disabled = false; }); }
      };
      $("#exSave", bg).onclick = () => run(() => api(`/series/${s.id}/extras`, { method: "PUT",
        body: { anilist: $("#exAl", bg).value.trim(), mangadex: $("#exMd", bg).value.trim() } }), "Artwork and cast updated");
      $("#exForm", bg).onsubmit = ev => { ev.preventDefault(); $("#exSave", bg).click(); };
      $("#exAuto", bg).onclick = () => run(() => api(`/series/${s.id}/extras`, { method: "DELETE" }), "Looked up again");
    },
  });
}

function linkDialog(s, key, done) {
  const lk = (s.links || []).find(l => l.source === key) || {};
  modal({
    title: `${sourceName(key)} for ${s.title}`,
    body: `
      ${lk.series_id ? `<p class="small" style="margin-top:0">Now: <a href="${esc(lk.url || "#")}" target="_blank" rel="noopener">${esc(lk.title || lk.series_id)}</a></p>` : ""}
      <div class="field"><span>Paste the series link</span>
        <form class="add-form compact" id="lnUrlForm"><input class="input" id="lnUrl" type="url" placeholder="https://…"><button class="btn primary">Use link</button></form></div>
      <div class="field"><span>Or search ${esc(sourceName(key))}</span>
        <form class="add-form compact" id="lnForm"><input class="input" id="lnQ" type="search" value="${esc(s.title)}"><button class="btn">${icon("search")}</button></form></div>
      <div id="lnRes" class="results compact"></div>`,
    foot: `<button class="btn ghost" id="lnAgain">Search automatically again</button><div class="spacer"></div><button class="btn ghost" data-close>Close</button>`,
    onMount: (bg, close) => {
      const use = async body => {
        try {
          const r = await api(`/series/${s.id}/sources/${key}`, { method: "PUT", body });
          close();
          toast(`${sourceName(key)} linked${r.new_chapters ? `, ${plural(r.new_chapters, "new chapter")}` : ""}`, "success");
          done();
        } catch (e) { toast(e.message, "error"); }
      };
      $("#lnUrlForm", bg).onsubmit = e => { e.preventDefault(); const u = $("#lnUrl", bg).value.trim(); if (u) use({ url: u }); };
      $("#lnForm", bg).onsubmit = async e => {
        e.preventDefault();
        const box = $("#lnRes", bg);
        box.innerHTML = `<div class="loading"><span class="spinner"></span></div>`;
        try {
          const rows = await api(`/search?source=${encodeURIComponent(key)}&q=${encodeURIComponent($("#lnQ", bg).value.trim())}`);
          box.innerHTML = rows.length ? rows.map((r, i) => `<div class="result">
              <div class="art">${cover(r.cover_url || "", r.title)}</div>
              <div style="min-width:0"><div class="t">${esc(r.title)}</div><div class="muted small ellipsis">${r.url ? `<a href="${esc(r.url)}" target="_blank" rel="noopener">${esc(r.url.replace(/^https?:\/\//, ""))}</a>` : esc(r.series_id)}</div></div>
              <div class="actions">${r.series_id === lk.series_id ? `<span class="pill ok">Current</span>` : `<button class="btn small primary" data-use="${i}">Use</button>`}</div></div>`).join("")
            : emptyState("search", "No results");
          $$("[data-use]", box).forEach(b => b.onclick = () => use({ series_id: rows[+b.dataset.use].series_id }));
        } catch (err) { box.innerHTML = emptyState("alert", "Search failed", esc(err.message)); }
      };
      $("#lnAgain", bg).onclick = async () => {
        try { await api(`/series/${s.id}/sources/${key}/research`, { method: "POST" }); close(); toast("Searched again", "success"); done(); }
        catch (e) { toast(e.message, "error"); }
      };
      $("#lnForm", bg).requestSubmit();
    },
  });
}

/** Everything about one chapter: download, delete, ignore, and which site's copy to use. */
function chapterDialog(s, c, done) {
  const title = c.title && c.title !== `Chapter ${num(c.number)}` ? ` · ${c.title}` : "";
  modal({
    title: `Chapter ${num(c.number)}${title}`,
    body: `
      <div class="ch-dialog-state">
        <span class="pill ${c.ignored ? "ignored" : c.state}">${c.ignored ? "ignored" : c.state}</span>
        ${c.downloaded_from ? `<span class="muted small">from ${esc(sourceName(c.downloaded_from))}</span>` : ""}
        ${c.file_path ? `<span class="muted small ellipsis" title="${esc(c.file_path)}">${esc(c.file_path.split("/").pop())}${c.page_count ? ` · ${c.page_count} pages` : ""}</span>` : ""}
      </div>
      ${c.error && c.state !== "downloaded" ? `<div class="err-text" style="margin:8px 0">${esc(c.error)}</div>` : ""}
      <div class="ch-actions">
        ${c.state === "queued" ? `<button class="btn small" data-act="unqueue">${icon("x")} Remove from queue</button>`
          : `<button class="btn small primary" data-act="download" ${c.locked ? "disabled" : ""}>${icon(c.state === "downloaded" ? "refresh" : "download")} ${c.state === "downloaded" ? "Download again" : "Download"}</button>`}
        ${c.file_path ? `<button class="btn small" data-act="delete">${icon("trash")} Delete file</button>` : ""}
        ${c.ignored ? `<button class="btn small" data-act="unignore">Stop ignoring</button>` : `<button class="btn small" data-act="ignore">Ignore</button>`}
      </div>
      <h4 class="dlg-h">Sites</h4>
      <p class="muted small" style="margin-top:0">Wrong chapter or wrong pages? Pick the right chapter on a site, paste its link, or mark that site's copy as wrong.</p>
      <div id="chSites"><div class="loading"><span class="spinner"></span></div></div>`,
    foot: `<div class="spacer"></div><button class="btn ghost" data-close>Close</button>`,
    onMount: async (bg, close) => {
      const after = async (p, msg) => {
        try { await p; toast(msg, "success"); close(); done(); } catch (e) { toast(e.message, "error"); }
      };
      $(".ch-actions", bg).onclick = async e => {
        const b = e.target.closest("[data-act]");
        if (!b) return;
        const act = b.dataset.act;
        if (act === "download") after(api("/chapters/queue", { method: "POST", body: { ids: [c.id], queue: true } }), "Queued");
        if (act === "unqueue") after(api("/chapters/queue", { method: "POST", body: { ids: [c.id], queue: false } }), "Removed from the queue");
        if (act === "ignore") after(api("/chapters/ignore", { method: "POST", body: { ids: [c.id], ignored: true } }), "Ignored");
        if (act === "unignore") after(api("/chapters/ignore", { method: "POST", body: { ids: [c.id], ignored: false } }), "No longer ignored");
        if (act === "delete") {
          const ok = await confirmDialog({ title: "Delete the file?", ok: "Delete", danger: true, text: esc(c.file_path || ""),
            extra: `<label class="check-row"><input type="checkbox" id="ign"><span>Also ignore this chapter</span></label>` });
          if (ok) after(api("/chapters/delete-files", { method: "POST", body: { ids: [c.id], ignore: !!ok.ign } }), "File deleted");
        }
      };
      let opts;
      try { opts = await api(`/chapters/${c.id}/options`); } catch (e) { $("#chSites", bg).innerHTML = `<div class="err-text">${esc(e.message)}</div>`; return; }
      const blocked = new Set(c.blocked || []);
      $("#chSites", bg).innerHTML = opts.sources.map(o => {
        const r = o.release;
        const wrong = blocked.has(o.source);
        return `<div class="site-opt ${wrong ? "wrong" : ""}" data-src="${esc(o.source)}">
          <div class="site-opt-head"><b>${esc(o.name)}</b>
            ${opts.pinned_source === o.source ? `<span class="pill source plain">Tried first</span>` : ""}
            ${c.downloaded_from === o.source ? `<span class="pill ok plain">Downloaded from here</span>` : ""}
            ${wrong ? `<span class="pill error plain">Marked wrong</span>` : ""}
            <div class="spacer"></div>
            ${r && !wrong && opts.pinned_source !== o.source ? `<button class="btn small ghost" data-pin>Try first</button>` : ""}
            ${r ? `<button class="btn small ghost" data-block="${wrong ? 0 : 1}">${wrong ? "Not wrong" : "Mark wrong"}</button>` : ""}
          </div>
          ${!o.linked ? `<div class="muted small">This series is not linked on ${esc(o.name)}. Link it in the Sites box on the series page.</div>`
            : `<div class="small">${r ? `Uses <a href="${esc(r.url || "#")}" target="_blank" rel="noopener">chapter ${num(r.number)}${r.title ? ` · ${esc(r.title)}` : ""}</a>${r.locked ? ` <span class="pill locked plain">locked</span>` : ""}${r.manual ? ` <span class="muted">(set by hand)</span>` : ""}`
                : `<span class="muted">${esc(o.series_title || "")} has no chapter ${num(opts.number)}.</span>`}</div>
              ${o.error ? `<div class="err-text">${esc(o.error)}</div>` : ""}
              <div class="site-opt-pick">
                ${o.candidates.length ? `<select class="input small" data-cand>${o.candidates.map(x => `<option value="${esc(x.chapter_id)}" ${r && r.chapter_id === x.chapter_id ? "selected" : ""}>Chapter ${num(x.number)}${x.title ? ` · ${esc(x.title.slice(0, 40))}` : ""}${x.locked ? " (locked)" : ""}</option>`).join("")}</select>
                  <button class="btn small" data-usecand>Use</button>` : ""}
                <input class="input small" data-url type="url" placeholder="or paste a chapter link"><button class="btn small" data-useurl>Use link</button>
              </div>`}
        </div>`;
      }).join("") || `<p class="muted">No sites enabled.</p>`;
      $("#chSites", bg).onclick = e => {
        const box = e.target.closest(".site-opt");
        if (!box) return;
        const src = box.dataset.src;
        if (e.target.closest("[data-pin]")) after(api(`/chapters/${c.id}/pin`, { method: "PUT", body: { source: src } }), `${sourceName(src)} is tried first for this chapter`);
        const bl = e.target.closest("[data-block]");
        if (bl) after(api(`/chapters/${c.id}/releases/${src}/block`, { method: "POST", body: { blocked: bl.dataset.block === "1" } }), bl.dataset.block === "1" ? "Marked wrong" : "Unmarked");
        if (e.target.closest("[data-usecand]")) after(api(`/chapters/${c.id}/releases/${src}`, { method: "PUT", body: { chapter_id: $("[data-cand]", box).value, redownload: true } }), "Saved, downloading again");
        if (e.target.closest("[data-useurl]")) {
          const url = $("[data-url]", box).value.trim();
          if (url) after(api(`/chapters/${c.id}/releases/${src}`, { method: "PUT", body: { url, redownload: true } }), "Saved, downloading again");
        }
      };
    },
  });
}

// ================================================================== activity

const activityTabs = active => `<div class="seg" role="tablist">
  <a href="#/activity/queue" class="${active === "queue" ? "on" : ""}">${icon("download")} Queue</a>
  <a href="#/activity/history" class="${active === "history" ? "on" : ""}">${icon("clock")} History</a></div>`;

async function queuePage() {
  const hash = location.hash;
  view.innerHTML = `
    <div class="toolbar">
      <button class="tbtn" id="rf">${icon("refresh")}Refresh</button>
      <button class="tbtn" id="chk">${icon("search")}Check for New</button>
      <div class="spacer"></div>${activityTabs("queue")}
    </div>
    <div class="page" id="act"></div>`;
  let drawn = "";
  const draw = async () => {
    const q = await api("/queue");
    if (location.hash !== hash) return;
    // Nothing moved since the last look: leave the page (500 rows and their covers) as it is.
    const now = JSON.stringify(q);
    if (now === drawn && $("#act").firstChild) return;
    drawn = now;
    const active = q.active || (q.current ? [q.current] : []);
    const sp = q.speed || {};
    const eta = sp.chapters_per_hour ? q.total / sp.chapters_per_hour : 0;
    const nowCard = cur => {
      const pct = cur.total ? Math.round((100 * cur.done) / cur.total) : 0;
      const sid = cur.series_id;
      return `<div class="card now">
          <div class="art">${sid ? seriesCover(sid, 96) : ""}</div>
          <div style="min-width:0">
            <div style="font-weight:650" class="ellipsis">${sid ? `<a href="#/series/${sid}">${esc(cur.series_title)}</a>` : esc(cur.series_title)}</div>
            <div class="muted ellipsis">${esc(cur.chapter_name)}${cur.source ? ` · from ${esc(cur.source)}` : ""}</div>
            <div class="progress active"><span style="width:${pct}%"></span></div>
            <div class="muted small">${cur.done} of ${cur.total || "?"} pages · ${pct}%${cur.bytes ? ` · ${fmtBytes(cur.bytes)}` : ""}</div>
          </div></div>`;
    };
    $("#act").innerHTML = `
      <h2 class="section">Downloading now ${active.length ? `<span class="faint">(${active.length})</span>` : ""}</h2>
      ${sp.chapters_per_hour ? `<p class="muted small speed-line">${fmtNum(Math.round(sp.chapters_per_hour))} chapters per hour · ${fmtBytes(sp.bytes_per_second)}/s over the last 10 minutes${eta ? ` · queue done in about ${eta >= 48 ? `${Math.round(eta / 24)} days` : `${Math.max(1, Math.round(eta))} hours`}` : ""}</p>` : ""}
      ${active.length ? `<div class="now-grid">${active.map(nowCard).join("")}</div>`
        : `<div class="card" style="padding:18px" ><span class="muted">Nothing is downloading right now.</span></div>`}
      <h2 class="section">Queue <span class="faint">(${q.total})</span></h2>
      ${q.items.length ? `<div class="table-wrap"><table class="list">
        <thead><tr><th>Series</th><th class="num">#</th><th class="hide-sm">Title</th><th>Status</th><th class="act"></th></tr></thead><tbody>
        ${q.items.map(i => `<tr>
          <td><a class="poster-cell" href="#/series/${i.series_id}">${seriesCover(i.series_id, 34)}<span>${esc(i.series_title)}</span></a></td>
          <td class="num">${num(i.number)}</td>
          <td class="hide-sm">${esc(i.title || "")}${i.error ? `<div class="err-text">Retrying: ${esc(i.error.slice(0, 120))}</div>` : ""}</td>
          <td><span class="pill ${i.state}">${i.state}</span></td>
          <td class="act">${i.state === "queued" ? `<button class="btn small icon ghost" data-rm="${i.id}" aria-label="Remove from queue" title="Remove from queue">${icon("x")}</button>` : `<span class="spinner"></span>`}</td></tr>`).join("")}
        </tbody></table></div>${q.total > q.items.length ? `<p class="muted small">…and ${q.total - q.items.length} more</p>` : ""}`
        : `<div class="card">${emptyState("check", "The queue is empty", "Chapters you download, and new chapters of monitored series, show up here.")}</div>`}
      ${q.failed.length ? `<h2 class="section" style="display:flex;align-items:center;gap:10px">Failed <span class="faint">(${q.failed.length})</span><span style="flex:1"></span><button class="btn small" id="retryAll">${icon("refresh")} Retry all</button></h2>
        <div class="table-wrap"><table class="list"><tbody>
        ${q.failed.map(i => `<tr><td><a href="#/series/${i.series_id}">${esc(i.series_title)}</a> <span class="muted">· Ch. ${num(i.number)}</span>
          <div class="err-text">${esc((i.error || "").slice(0, 220))}</div></td>
          <td class="act"><button class="btn small" data-retry="${i.id}">Retry</button></td></tr>`).join("")}
        </tbody></table></div>` : ""}`;
    $$("[data-rm]").forEach(b => b.onclick = async () => { await api("/chapters/queue", { method: "POST", body: { ids: [+b.dataset.rm], queue: false } }); draw(); });
    $$("[data-retry]").forEach(b => b.onclick = async () => { await api("/chapters/queue", { method: "POST", body: { ids: [+b.dataset.retry], queue: true } }); draw(); });
    if ($("#retryAll")) $("#retryAll").onclick = async () => { const r = await api("/chapters/queue", { method: "POST", body: { ids: q.failed.map(i => i.id), queue: true } }); toast(`Queued ${plural(r.changed, "chapter")} again`, "success"); draw(); };
  };
  $("#rf").onclick = draw;
  $("#chk").onclick = async () => { await api("/system/check-now", { method: "POST" }); toast("Checking all monitored series for new chapters"); };
  await draw();
  every(2000, () => location.hash === hash && !document.hidden && draw());
}

async function historyPage() {
  const events = await api("/history?limit=500");
  let level = "all";
  view.innerHTML = `
    <div class="toolbar"><button class="tbtn" id="rf">${icon("refresh")}Refresh</button><div class="spacer"></div>${activityTabs("history")}</div>
    <div class="page">
      <div class="chapter-tools"><div class="seg" id="lvl"></div></div>
      <div id="hist"></div>
    </div>`;
  const levelIcon = { error: "alert", warning: "alert", success: "check", info: "clock" };
  const render = () => {
    const counts = events.reduce((a, e) => ((a[e.level] = (a[e.level] || 0) + 1), a), {});
    $("#lvl").innerHTML = ["all", "info", "success", "warning", "error"].filter(l => l === "all" || counts[l])
      .map(l => `<button data-lvl="${l}" class="${level === l ? "on" : ""}">${l === "all" ? "All" : l[0].toUpperCase() + l.slice(1)} <span class="count">${l === "all" ? events.length : counts[l]}</span></button>`).join("");
    const list = events.filter(e => level === "all" || e.level === level);
    $("#hist").innerHTML = list.length ? `<div class="table-wrap"><table class="list">
      <thead><tr><th style="width:36px"></th><th>Event</th><th class="hide-sm">Type</th><th class="act">When</th></tr></thead><tbody>
      ${list.map(e => `<tr>
        <td class="lvl-${e.level}">${icon(levelIcon[e.level] || "clock")}</td>
        <td>${e.series_id ? `<a href="#/series/${e.series_id}" style="color:var(--text)">${esc(e.message)}</a>` : esc(e.message)}</td>
        <td class="hide-sm muted nowrap">${esc(e.kind.replace(/[_-]/g, " "))}</td>
        <td class="act muted small" title="${esc(fmtDate(e.at, true))}">${ago(e.at)}</td></tr>`).join("")}
      </tbody></table></div>` : emptyState("clock", "No history yet", "Adds, downloads, new chapters and errors are logged here.");
  };
  $("#lvl").onclick = e => { const b = e.target.closest("[data-lvl]"); if (b) { level = b.dataset.lvl; render(); } };
  $("#rf").onclick = () => route();
  render();
}

// ================================================================== wanted

async function wantedPage(kind, page = 1) {
  page = typeof page === "number" ? page : 1;
  const hash = location.hash;
  const size = 50;
  const data = await api(`/wanted?kind=${kind}&page=${page}&page_size=${size}`);
  const pages = Math.max(1, Math.ceil(data.total / size));
  const selected = new Set();
  view.innerHTML = `
    <div class="toolbar">
      <button class="tbtn" id="dlSel" disabled>${icon("download")}Download Selected</button>
      <button class="tbtn" id="dlAll" ${data.total ? "" : "disabled"}>${icon("download")}Download All${data.total ? ` (${data.total})` : ""}</button>
      <div class="spacer"></div>
      <div class="seg"><a href="#/wanted/missing" class="${kind === "missing" ? "on" : ""}">Missing</a><a href="#/wanted/failed" class="${kind === "failed" ? "on" : ""}">Failed</a></div>
    </div>
    <div class="page">
      <p class="muted" style="margin-top:0">${kind === "missing" ? "Chapters of monitored series that are on the site but not downloaded yet." : "Chapters of monitored series whose download failed after every retry."}</p>
      ${data.items.length ? `<div class="table-wrap"><table class="list">
        <thead><tr><th class="chk"><input type="checkbox" id="selAll" aria-label="Select all"></th><th>Series</th><th class="num">#</th><th class="hide-sm">Title</th><th class="hide-sm">Released</th><th class="act"></th></tr></thead>
        <tbody>${data.items.map(c => `<tr>
          <td class="chk"><input type="checkbox" value="${c.id}" aria-label="Select"></td>
          <td><a href="#/series/${c.series_id}">${esc(c.series_title)}</a>${c.error ? `<div class="err-text">${esc(c.error.slice(0, 160))}</div>` : ""}</td>
          <td class="num">${num(c.number)}</td>
          <td class="hide-sm">${esc(c.title || "")}</td>
          <td class="hide-sm muted nowrap">${fmtDate(c.published_at)}</td>
          <td class="act"><button class="btn small icon ghost" data-dl="${c.id}" aria-label="Download" title="Download">${icon("download")}</button></td></tr>`).join("")}
        </tbody></table></div>
        ${pages > 1 ? `<div class="pager"><button class="btn small" id="prev" ${page <= 1 ? "disabled" : ""}>Previous</button><span>Page ${page} of ${pages}</span><button class="btn small" id="next" ${page >= pages ? "disabled" : ""}>Next</button></div>` : ""}`
        : emptyState("check", kind === "missing" ? "Nothing missing" : "No failed downloads", kind === "missing" ? "Every monitored chapter is downloaded or queued." : "")}
    </div>`;
  const queue = async ids => {
    const r = await api("/chapters/queue", { method: "POST", body: { ids, queue: true } });
    toast(`Queued ${plural(r.changed, "chapter")}`, "success");
    if (location.hash === hash) wantedPage(kind, page);
  };
  const upd = () => { $("#dlSel").disabled = !selected.size; };
  view.onchange = e => {
    const t = e.target;
    if (t.id === "selAll") $$("tbody input[type=checkbox]").forEach(c => { c.checked = t.checked; t.checked ? selected.add(+c.value) : selected.delete(+c.value); });
    else if (t.type === "checkbox") t.checked ? selected.add(+t.value) : selected.delete(+t.value);
    upd();
  };
  view.onclick = e => { const b = e.target.closest("[data-dl]"); if (b) queue([+b.dataset.dl]); };
  $("#dlSel").onclick = () => queue([...selected]);
  $("#dlAll").onclick = async () => {
    const ok = await confirmDialog({ title: "Download all?", text: `Queue all ${plural(data.total, "chapter")} for download?`, ok: "Queue all" });
    if (!ok) return;
    const all = await api(`/wanted?kind=${kind}&page=1&page_size=500`);
    let ids = all.items.map(c => c.id);
    for (let p = 2; p <= Math.ceil(all.total / 500); p++) ids = ids.concat((await api(`/wanted?kind=${kind}&page=${p}&page_size=500`)).items.map(c => c.id));
    queue(ids);
  };
  if ($("#prev")) { $("#prev").onclick = () => wantedPage(kind, page - 1); $("#next").onclick = () => wantedPage(kind, page + 1); }
}

// ================================================================== settings

/** Move a series' folder to another root folder (4.8.0): its chapter files, cover and manhua.json go along. */
async function moveDialog(s, done) {
  let roots;
  try { roots = await api("/rootfolders"); } catch (err) { toast(err.message, "error"); return; }
  if (roots.length < 2) {
    toast("There is only the library folder. Add root folders in Settings, Root folders, to move series between them.", "info");
    return;
  }
  modal({
    title: "Move to another root folder",
    body: `<p class="small" style="margin-top:0">Now in <code>${esc(s.path || s.folder || "")}</code>. The folder, its chapter files, cover and manhua.json move to the root folder you pick. Between two disks or datasets this copies every file, which can take a while for a long series.</p>
      ${rootRadios(roots, s.root_folder ?? 0)}`,
    foot: `<button class="btn ghost" data-close>Cancel</button><button class="btn primary" id="mMove">${icon("folder")} Move</button>`,
    onMount: (bg, close) => {
      $("#mMove", bg).onclick = async e => {
        const btn = e.currentTarget;
        const to = +$("input[name=root]:checked", bg).value;
        if (to === (s.root_folder ?? 0)) { close(); return; }
        btn.disabled = true;
        btn.innerHTML = `<span class="spinner"></span> Moving…`;
        try {
          const r = await api(`/series/${s.id}/root-folder`, { method: "PUT", body: { root_folder: to } });
          close();
          toast(`Moved ${plural(r.moved_files, "file")} to ${r.path}`, "success");
          done();
        } catch (err) {
          toast(err.message, "error");
          btn.disabled = false;
          btn.innerHTML = `${icon("folder")} Move`;
        }
      };
    },
  });
}

/** Pick a folder ManhuaScraper can see (4.8.0): starts at the folders mounted into the container. */
function folderBrowser(onPick) {
  let at = null;
  modal({
    title: "Add a root folder",
    body: `<div class="folder-browser"><div class="fb-head" id="fbHead"></div><div class="fb-list" id="fbList"><div class="muted small">Looking…</div></div></div>
      <p class="muted small" id="fbNote"></p>
      <p class="muted small">Not listed? ManhuaScraper runs in a container and only sees the folders mounted into it. Add the folder as a volume in its YAML
        (on TrueNAS: Apps, ManhuaScraper, Edit), like <code style="white-space:nowrap">- /mnt/pool/manga2:/manga2</code>, restart the app, and it shows up here. Or type a folder it sees:</p>
      <div class="row" style="display:flex;gap:8px"><input class="input" id="fbPath" placeholder="/manga2" style="flex:1" autocomplete="off"><button class="btn" id="fbTyped">Add</button></div>`,
    foot: `<button class="btn ghost" data-close>Cancel</button><button class="btn primary" id="fbAdd" disabled>${icon("plus")} Add this folder</button>`,
    onMount: (bg, close) => {
      const draw = () => {
        const top = !at.path;
        $("#fbHead", bg).innerHTML = top ? `<b>Folders ManhuaScraper can see</b>`
          : `<button class="btn small ghost" id="fbUp">${icon("up")} ${at.parent ? "Up" : "All folders"}</button><code>${esc(at.path)}</code>`;
        const list = top ? at.places : at.folders;
        $("#fbList", bg).innerHTML = list.length ? list.map(f => `<button type="button" class="fb-item" data-path="${esc(f.path)}">${icon("folder")}<span>${esc(top ? f.path : f.name)}</span>
            ${f.root_id != null ? `<span class="badge">${f.root_id === 0 ? "Library" : "Root folder"}</span>` : ""}${icon("chevron")}</button>`).join("")
          : `<div class="muted small">${top ? "No mounted folders found." : "No folders in here."}</div>`;
        const taken = at.root_id != null || (at.overlaps || []).length;
        $("#fbNote", bg).textContent = top ? "" : at.root_id != null ? "This folder is already in use."
          : (at.overlaps || []).length ? `It overlaps ${at.overlaps.join(", ")}: series would be in two places at once. Pick a folder beside it.`
          : at.more ? "Only the first 1,000 folders are listed." : "";
        $("#fbAdd", bg).disabled = top || !!taken;
        if ($("#fbUp", bg)) $("#fbUp", bg).onclick = () => open(at.parent);
      };
      const open = async path => {
        try {
          at = await api(`/rootfolders/browse${path ? `?path=${encodeURIComponent(path)}` : ""}`);
          draw();
        } catch (err) { toast(err.message, "error"); }
      };
      $("#fbList", bg).onclick = e => { const b = e.target.closest("[data-path]"); if (b) open(b.dataset.path); };
      const add = async (path, btn) => {
        btn.disabled = true;
        try {
          const r = await api("/rootfolders", { method: "POST", body: { path } });
          close();
          toast(`Added ${r.path}`, "success");
          onPick(r);
        } catch (err) { toast(err.message, "error"); btn.disabled = false; }
      };
      $("#fbAdd", bg).onclick = e => add(at.path, e.currentTarget);
      $("#fbTyped", bg).onclick = e => { const v = $("#fbPath", bg).value.trim(); if (v) add(v, e.currentTarget); };
      open(null);
    },
  });
}

/** Settings › Root folders (4.8.0): the library and more folders to download into. */
async function drawRootFolders() {
  const card = $("#rootFolders");
  if (!card) return;
  let roots;
  try { roots = await api("/rootfolders"); } catch (err) { card.innerHTML = `<div class="muted small">${esc(err.message)}</div>`; return; }
  card.innerHTML = `<div class="table-wrap" style="border:0;border-radius:0"><table class="list">
      <thead><tr><th>Folder</th><th class="num">Series</th><th class="num">Free</th><th>New series</th><th></th></tr></thead>
      <tbody>${roots.map(f => `<tr data-root="${f.id}"><td><code>${esc(f.path)}</code>${f.main ? ` <span class="muted small">library, MANHUASCRAPER_LIBRARY</span>` : ""}
          ${f.writable ? "" : `<div class="small" style="color:var(--err)">Can't write here: not mounted, or read only</div>`}</td>
        <td class="num">${f.series}</td><td class="num" style="white-space:nowrap">${f.free_bytes != null ? fmtBytes(f.free_bytes) : "–"}</td>
        <td><label class="check-row"><input type="radio" name="defaultRoot" value="${f.id}" ${f.default ? "checked" : ""}><span>${f.default ? "Default" : ""}</span></label></td>
        <td>${f.main ? "" : `<button type="button" class="btn small icon ghost" data-rm-root="${f.id}" title="Remove" aria-label="Remove ${esc(f.path)}">${icon("trash")}</button>`}</td></tr>`).join("")}
      </tbody></table></div>
    <div class="help" style="padding:10px 16px 14px;display:flex;gap:12px;align-items:flex-start">
      <button type="button" class="btn small" id="addRoot">${icon("plus")} Add root folder</button>
      <span>Like Sonarr's root folders: new series go to the default one, or the one you pick when adding. A series moves with <b>Move</b> on its page.
        Only folders mounted into the container (a volume in the app's YAML, writable) can be added; removing one keeps its files.</span></div>`;
  $("#addRoot").onclick = () => folderBrowser(drawRootFolders);
  card.onchange = async e => {
    if (e.target.name !== "defaultRoot") return;
    try { await api("/rootfolders/default", { method: "PUT", body: { root_folder: +e.target.value } }); toast("New series go there now", "success"); }
    catch (err) { toast(err.message, "error"); }
    drawRootFolders();
  };
  card.onclick = async e => {
    const b = e.target.closest("[data-rm-root]");
    if (!b) return;
    const f = roots.find(x => x.id === +b.dataset.rmRoot);
    if (!await confirmDialog({ title: `Remove ${f.path}?`, text: "ManhuaScraper stops using it. Nothing on disk is deleted.", ok: "Remove", danger: true })) return;
    try { await api(`/rootfolders/${f.id}`, { method: "DELETE" }); toast(`Removed ${f.path}`, "success"); }
    catch (err) { toast(err.message, "error"); }
    drawRootFolders();
  };
}

async function settingsPage() {
  sourcesCache = null;
  const [s, st, sources, indexer] = await Promise.all([api("/settings"), api("/status"), getSources(), getIndexer()]);
  const order = sources.map(x => x.key);  // enabled first, in priority order
  const row = (name, ctl, help = "") => `<div class="setting"><div class="name">${name}</div><div class="ctl">${ctl}</div>${help ? `<div class="help">${help}</div>` : ""}</div>`;
  view.innerHTML = `
    <div class="toolbar"><button class="tbtn" id="save" disabled>${icon("save")}Save Changes</button><div class="spacer"></div>
      ${settingsTabs("settings")}</div>
    <div class="page page-narrow">
      <form id="form">
      <div class="card"><div class="card-head"><h3>Monitoring</h3></div><div class="card-body">
        ${row("Check for new chapters every", `<input class="input" type="number" name="check_interval_minutes" min="5" value="${s.check_interval_minutes}" style="width:110px"> <span class="muted">minutes</span>`,
          `Monitored series are checked on this schedule. Last check ${st.last_check ? ago(st.last_check) : "not yet"}, next ${st.next_check ? ago(st.next_check) : "soon"}.`)}
      </div></div>
      <div class="card"><div class="card-head"><h3>Sites</h3><span class="muted small">Chapters download from the first site that has them</span></div>
        <div class="card-body"><ol class="site-order" id="siteOrder"></ol>
        <div class="help" style="padding-bottom:12px">A series or a single chapter can prefer another site; set that on the series page.</div></div></div>
      <div class="card"><div class="card-head"><h3>Metadata</h3></div><div class="card-body">
        ${row("Metadata from", `<a href="${esc(indexer.url)}" target="_blank" rel="noopener">${esc(indexer.name)}</a>`, "Title, authors, cover, description and status of every series.")}
        ${(indexer.optional || []).map(o => row(`Also look on ${esc(o.name)}`, `<label class="switch"><input type="checkbox" name="use_ix_${esc(o.key)}" data-use-ix="${esc(o.key)}" ${o.enabled ? "checked" : ""}><span></span></label>${o.needs_key && o.enabled && !o.key_set ? `<span class="pill warning">Needs an API key</span>` : ""}`,
          o.adult_only ? `For 18+ series that ${esc(indexer.name)} does not list. Only asked about series marked 18+. Details taken from it link back to <a href="${esc(o.url)}" target="_blank" rel="noopener">${esc(o.name)}</a>.`
            : `For series that ${esc(indexer.name)} does not list, such as new Western webtoons. A series on neither keeps the details from its download site.`)
          + (o.needs_key ? row(`${esc(o.name)} API key`, `<input class="input" name="ix_key_${esc(o.key)}" data-ix-key="${esc(o.key)}" type="password" autocomplete="off" spellcheck="false" placeholder="${o.key_set ? `Saved (${esc(o.key_hint || "…")}). Type a new one to replace it` : "Paste your key"}" style="width:320px;max-width:100%">
          <button type="button" class="btn small ghost" data-ix-test="${esc(o.key)}">Test</button>${o.key_set ? `<button type="button" class="btn small ghost" data-ix-forget="${esc(o.key)}">Remove</button>` : ""}`,
          `${esc(o.name)} only answers with your own key. ${o.key_url ? `<a href="${esc(o.key_url)}" target="_blank" rel="noopener">Create one</a> in your ${esc(o.name)} profile settings (it is free, the default permission is enough)` : "Create one on its site"}, paste it here and save. It stays on this server and is not shown again.`) : "")).join("")}
        ${row("Refresh metadata every", `<input class="input" type="number" name="metadata_refresh_hours" min="1" value="${s.metadata_refresh_hours}" style="width:110px"> <span class="muted">hours</span>`,
          "Also how often to look again for a series on sites where it was not found.")}
        ${row("List-site ids and chapter names", `<label class="switch"><input type="checkbox" name="extra_metadata" ${s.extra_metadata !== false ? "checked" : ""}><span></span></label>`,
          "Finds each series on AniList, MyAnimeList and MangaDex, for the ids in its folder's manhua.json, and chapter names on MangaDex for the CBZ files. Pick the entries by hand on a series page if one is wrong.")}
      </div></div>
      <div class="card"><div class="card-head"><h3>18+ content</h3></div><div class="card-body">
        ${row("Show 18+ content", `<label class="switch"><input type="checkbox" name="show_adult" ${s.show_adult ? "checked" : ""}><span></span></label>`,
          `Series marked 18+ (an Adult, Hentai or Smut genre, the erotica or pornographic rating on MangaDex, or marked by you on the series page) and the 18+ download sites. When off they are hidden everywhere: library, search, calendar, activity and wanted. Their downloads keep running. The <b>18+</b> button at the top and three quick taps on the logo switch this too.`)}
        ${row("18+ button in the header", `<label class="switch"><input type="checkbox" name="adult_button" ${s.adult_button !== false ? "checked" : ""}><span></span></label>`,
          "Off: the button is gone from the header, so nobody sees the switch. Tap or click the ManhuaScraper logo three times quickly to show or hide 18+ content.")}
      </div></div>
      <div class="card"><div class="card-head"><h3>Downloads</h3></div><div class="card-body">
        ${row("Retry failed downloads", `<label class="switch"><input type="checkbox" name="retry_failed" ${s.retry_failed ? "checked" : ""}><span></span></label>`, "Put a chapter back in the queue when a page fails to download.")}
        ${row("Attempts per chapter", `<input class="input" type="number" name="max_retries" min="1" max="10" value="${s.max_retries}" style="width:110px">`, "After this many failed attempts the chapter is marked failed.")}
        ${row("Use other sites when one is busy", `<label class="switch"><input type="checkbox" name="use_free_sites" ${s.use_free_sites !== false ? "checked" : ""}><span></span></label>`, "When the first site of a chapter has no free download slot, download it from the next site that has it. Chapters you pinned to a site always wait for that site.")}
        ${row("Keep each series on one site", `<label class="switch"><input type="checkbox" name="one_site_per_series" ${s.one_site_per_series !== false ? "checked" : ""}><span></span></label>`, "Download every chapter of a series from the site it was downloaded from so far, so it reads the same throughout. Different series still download from different sites at the same time. A chapter that site doesn't have comes from another one.")}
      </div></div>
      <div class="card"><div class="card-head"><h3>Download speed</h3><span class="muted small">Per site</span></div>
        <div class="table-wrap" style="border:0;border-radius:0"><table class="list limits">
          <thead><tr><th>Site</th><th class="num">Chapters at once</th><th class="num">Pages at once</th><th class="num">Images per second</th></tr></thead>
          <tbody>${Object.entries(s.download_limits || {}).map(([k, l]) => `<tr data-limits="${esc(k)}"><td><b>${esc(sourceName(k))}</b></td>
            ${["chapters", "pages", "images_per_second"].map(f => { const r = s.download_limit_ranges[f]; return `<td class="num"><input class="input" type="number" data-limit="${f}" min="${r.min}" max="${r.max}" step="${f === "images_per_second" ? "0.5" : "1"}" value="${l[f]}" aria-label="${esc(sourceName(k))} ${f.replace(/_/g, " ")}"></td>`; }).join("")}</tr>`).join("")}
          </tbody></table></div>
        <div class="help" style="padding:10px 16px 14px">Higher is faster, but a site may slow you down or block you if you push too hard.
          <b>Images per second</b> is the real limit on how hard a site is hit; chapters and pages at once only help reach it.
          When a site answers “too many requests”, every download from it pauses by itself. Changes apply right away.</div></div>
      <div class="card"><div class="card-head"><h3>Reader apps</h3><span class="muted small">ManhuaReader, Komga, Kavita read the library folder</span></div><div class="card-body">
        ${row("Write manhua.json", `<label class="switch"><input type="checkbox" name="write_sidecars" ${s.write_sidecars !== false ? "checked" : ""}><span></span></label>
          <button type="button" class="btn small ghost" id="writeSidecars">Write now</button>`,
          `Keeps a small <code>manhua.json</code> in every series folder with its AniList, MyAnimeList, MangaDex and MangaUpdates ids and chapter names, so reader apps match series exactly. ${s.sidecars && s.sidecars.last_sweep ? `Last checked ${ago(s.sidecars.last_sweep)}.` : ""}`)}
        ${row("Webhook after each download", `<input class="input" name="webhook_url" placeholder="http://10.0.0.2:8788/api/library/changed" value="${esc(s.webhook_url || "")}" style="width:100%">`,
          "Called with the series folder and chapter file of every new download, so a reader app can show it at once. Leave empty for none.")}
        ${row("Webhook secret", `<input class="input" name="webhook_secret" type="password" autocomplete="off" value="${esc(s.webhook_secret || "")}" style="width:220px">
          <button type="button" class="btn small ghost" id="testWebhook">Send a test</button>`,
          "Sent as <code>Authorization: Bearer …</code>. ManhuaReader shows the one to paste here in its Settings.")}
      </div></div>
      </form>
      <div class="card"><div class="card-head"><h3>Interface</h3><span class="muted small">Saved in this browser</span></div><div class="card-body">
        ${row("Theme", `<div class="seg" id="theme">${[["dark", "Dark"], ["light", "Light"], ["auto", "System"]].map(([k, l]) => `<button type="button" data-theme-opt="${k}" class="${ui.theme === k ? "on" : ""}">${l}</button>`).join("")}</div>`)}
        ${row("Library view", `<div class="seg" id="libv">${[["posters", "Posters"], ["overview", "Overview"], ["table", "Table"]].map(([k, l]) => `<button type="button" data-libv="${k}" class="${ui.libView === k ? "on" : ""}">${l}</button>`).join("")}</div>`)}
        ${row("Poster size", `<div class="seg" id="psize">${[["s", "Small"], ["m", "Medium"], ["l", "Large"]].map(([k, l]) => `<button type="button" data-psize="${k}" class="${ui.posterSize === k ? "on" : ""}">${l}</button>`).join("")}</div>`)}
      </div></div>
      <div class="card"><div class="card-head"><h3>Root folders</h3><span class="muted small">Where series are downloaded to. Point ManhuaReader, Komga or Kavita at each.</span></div>
        <div id="rootFolders"><div class="muted small" style="padding:14px 16px">Looking…</div></div></div>
      <div class="card"><div class="card-head"><h3>App data</h3></div><div class="card-body">
        ${row("App data", `<code>${esc(s.data_dir)}</code>`, "Database and settings. Set with MANHUASCRAPER_DATA.")}
      </div></div>
    </div>`;
  const form = $("#form");
  const disabled = new Set(s.disabled_sources || []);
  const drawOrder = () => {
    $("#siteOrder").innerHTML = order.map((k, i) => `<li class="${disabled.has(k) ? "off" : ""}">
      <span class="rank">${i + 1}</span><b>${esc(sourceName(k))}</b><div class="spacer"></div>
      <button type="button" class="btn small icon ghost" data-mv="${i}" data-dir="-1" ${i === 0 ? "disabled" : ""} aria-label="Move up">${icon("up")}</button>
      <button type="button" class="btn small icon ghost" data-mv="${i}" data-dir="1" ${i === order.length - 1 ? "disabled" : ""} aria-label="Move down">${icon("down")}</button>
      <label class="switch" title="Use this site"><input type="checkbox" data-en="${esc(k)}" ${disabled.has(k) ? "" : "checked"}><span></span></label></li>`).join("");
  };
  drawOrder();
  $("#siteOrder").onclick = e => {
    const b = e.target.closest("[data-mv]");
    if (!b) return;
    const i = +b.dataset.mv, j = i + +b.dataset.dir;
    [order[i], order[j]] = [order[j], order[i]];
    drawOrder();
    $("#save").disabled = false;
  };
  $("#siteOrder").onchange = e => {
    const k = e.target.dataset.en;
    if (!k) return;
    e.target.checked ? disabled.delete(k) : disabled.add(k);
    drawOrder();
    $("#save").disabled = false;
  };
  form.oninput = () => { $("#save").disabled = false; };
  const useIx = () => [...form.querySelectorAll("[data-use-ix]")];
  const ixKeyInputs = () => [...form.querySelectorAll("[data-ix-key]")];
  const ixKeys = () => ixKeyInputs().filter(i => i.value.trim());
  $("#save").onclick = async () => {
    try {
      await api("/settings", { method: "PUT", body: {
        check_interval_minutes: +form.check_interval_minutes.value, retry_failed: form.retry_failed.checked, max_retries: +form.max_retries.value, use_free_sites: form.use_free_sites.checked, one_site_per_series: form.one_site_per_series.checked,
        metadata_refresh_hours: +form.metadata_refresh_hours.value, source_order: order, disabled_sources: [...disabled],
        show_adult: form.show_adult.checked, adult_button: form.adult_button.checked, extra_metadata: form.extra_metadata.checked,
        write_sidecars: form.write_sidecars.checked, webhook_url: form.webhook_url.value, webhook_secret: form.webhook_secret.value,
        download_limits: Object.fromEntries($$("[data-limits]").map(tr => [tr.dataset.limits,
          Object.fromEntries($$("[data-limit]", tr).map(i => [i.dataset.limit, +i.value]))])),
        ...(useIx().length ? { fallback_indexers: useIx().filter(i => i.checked).map(i => i.dataset.useIx) } : {}),
        ...(ixKeys().length ? { indexer_api_keys: Object.fromEntries(ixKeys().map(i => [i.dataset.ixKey, i.value.trim()])) } : {}) } });
      const redraw = ixKeys().length || useIx().some(i => i.checked !== i.defaultChecked);
      sourcesCache = null;
      indexerCache = null;
      setAdultButtonShown(form.adult_button.checked);
      if (form.show_adult.checked !== showAdult) { adultChanged(form.show_adult.checked); settingsPage(); }
      else if (redraw) settingsPage();
      toast("Settings saved", "success");
      $("#save").disabled = true;
    } catch (e) { toast(e.message, "error"); }
  };
  ixKeyInputs().forEach(i => i.addEventListener("input", () => {
    // A first key is typed to use that indexer: switch it on with it.
    const use = useIx().find(u => u.dataset.useIx === i.dataset.ixKey);
    if (use && i.value.trim() && !i.placeholder.startsWith("Saved")) use.checked = true;
  }));
  form.querySelectorAll("[data-ix-test]").forEach(b => b.onclick = async () => {
    b.disabled = true;
    try {
      const input = ixKeyInputs().find(i => i.dataset.ixKey === b.dataset.ixTest);
      const r = await api("/settings/indexer-key/test", { method: "POST", body: { indexer: b.dataset.ixTest, key: input ? input.value.trim() : "" } });
      toast(r.message, r.ok ? "success" : "error");
    } catch (err) { toast(err.message, "error"); }
    b.disabled = false;
  });
  form.querySelectorAll("[data-ix-forget]").forEach(b => b.onclick = async () => {
    b.disabled = true;
    try {
      await api("/settings", { method: "PUT", body: { indexer_api_keys: { [b.dataset.ixForget]: "" } } });
      indexerCache = null;
      toast("API key removed", "success");
      settingsPage();
    } catch (err) { toast(err.message, "error"); b.disabled = false; }
  });
  drawRootFolders();
  $("#writeSidecars").onclick = async e => {
    e.target.disabled = true;
    try { const r = await api("/settings/sidecars/write", { method: "POST" }); toast(r.written ? `Wrote ${plural(r.written, "file")}` : "Every manhua.json was up to date", "success"); }
    catch (err) { toast(err.message, "error"); }
    e.target.disabled = false;
  };
  $("#testWebhook").onclick = async e => {
    e.target.disabled = true;
    try {
      const r = await api("/settings/webhook/test", { method: "POST", body: { url: form.webhook_url.value, secret: form.webhook_secret.value } });
      toast(r.ok ? `Webhook works: ${r.message}` : `Webhook failed: ${r.message}`, r.ok ? "success" : "error");
    } catch (err) { toast(err.message, "error"); }
    e.target.disabled = false;
  };
  const segPick = (sel, attr, apply) => $(sel).onclick = e => {
    const b = e.target.closest(`[data-${attr}]`);
    if (!b) return;
    $$(`[data-${attr}]`).forEach(x => x.classList.toggle("on", x === b));
    apply(b.dataset[attr.replace(/-(\w)/g, (_, c) => c.toUpperCase())]);
    saveUi();
  };
  segPick("#theme", "theme-opt", v => { ui.theme = v; applyTheme(); });
  segPick("#libv", "libv", v => { ui.libView = v; });
  segPick("#psize", "psize", v => { ui.posterSize = v; });
}

// ================================================================== security: login and API key

let authCache = null;
async function getAuth(fresh = false) {
  if (!authCache || fresh) authCache = await api("/auth/settings");
  return authCache;
}

async function logOut() {
  await fetch("/api/auth/logout", { method: "POST" }).catch(() => null);
  authCache = null;
  location.href = "/login";
}

async function securityPage() {
  const a = await getAuth(true);
  const row = (name, ctl, help = "") => `<div class="setting"><div class="name">${name}</div><div class="ctl">${ctl}</div>${help ? `<div class="help">${help}</div>` : ""}</div>`;
  const pw = (name, label, auto) => row(label, `<input class="input" type="password" name="${name}" autocomplete="${auto}" style="width:min(100%,260px)">`);
  view.innerHTML = `
    <div class="toolbar"><div class="spacer"></div>${settingsTabs("security")}</div>
    <div class="page page-narrow">
      ${a.enabled ? `
      <div class="card"><div class="card-head"><h3>Authentication</h3><span class="muted small" id="whoami">Logged in as <b>${esc(a.username || "")}</b></span></div><div class="card-body">
        ${row("Sessions", `<button class="btn" id="logout">${icon("x")} Log out</button> <button class="btn" id="logoutAll">Log out other devices</button>`)}
      </div></div>
      <form class="card" id="credForm"><div class="card-head"><h3>User name and password</h3></div><div class="card-body">
        ${row("User name", `<input class="input" name="username" autocomplete="username" autocapitalize="none" spellcheck="false" value="${esc(a.username || "")}" style="width:min(100%,260px)">`)}
        ${pw("password", "New password", "new-password")}
        ${pw("confirm", "Repeat new password", "new-password")}
        ${pw("current", "Current password", "current-password")}
        <div class="setting"><div class="name"></div><div class="ctl"><button class="btn primary" id="saveCred" type="submit">${icon("save")} Change login</button></div>
          <div class="help">Leave the new password empty to change only the user name. At least ${a.min_password} characters. Other devices are logged out when the password changes.</div></div>
      </div></form>` : `
      <div class="card"><div class="card-head"><h3>Authentication</h3></div><div class="card-body">
        ${row("Login", "Handled by your reverse proxy", "MANHUASCRAPER_AUTH is set to <code>external</code>, so ManhuaScraper does not ask for a password itself. Never expose it to the internet like this without a proxy that does.")}
      </div></div>`}
      <div class="card"><div class="card-head"><h3>API key</h3></div><div class="card-body">
        ${row("API key", `<div class="apikey-row"><input class="input" id="apiKey" readonly value="${esc(a.api_key)}" aria-label="API key"><button class="btn" id="copyKey">Copy</button><button class="btn" id="newKey">${icon("refresh")} New key</button></div>`,
          "For ManhuaReader, scripts and other apps: send it as the <code>X-Api-Key</code> header or <code>?apikey=</code>. ManhuaReader reads the library with it (Settings › ManhuaScraper there). The calendar feed address already includes it. A new key stops the old one at once, so ManhuaReader and calendar subscriptions need the new one.")}
      </div></div>
    </div>`;
  $("#copyKey").onclick = async () => {
    try { await navigator.clipboard.writeText($("#apiKey").value); } catch { $("#apiKey").select(); document.execCommand("copy"); }
    toast("API key copied", "success");
  };
  $("#newKey").onclick = async () => {
    if (!await confirmDialog({ title: "Make a new API key?", text: "The current key stops working right away. Scripts and calendar subscriptions that use it need the new one.", ok: "New key", danger: true })) return;
    try { authCache = await api("/auth/apikey", { method: "POST" }); $("#apiKey").value = authCache.api_key; toast("New API key made", "success"); }
    catch (e) { toast(e.message, "error"); }
  };
  if (!a.enabled) return;
  $("#logout").onclick = () => logOut();
  $("#logoutAll").onclick = async () => {
    try { await api("/auth/logout-everywhere", { method: "POST" }); toast("Every other device is logged out", "success"); }
    catch (e) { toast(e.message, "error"); }
  };
  const f = $("#credForm");
  f.onsubmit = async e => {
    e.preventDefault();
    const username = f.username.value.trim(), password = f.password.value;
    if (password && password !== f.confirm.value) return toast("The two new passwords are not the same", "error");
    if (!f.current.value) return toast("Enter your current password", "error");
    try {
      authCache = await api("/auth/settings", { method: "PUT", body: { username, password: password || null, current_password: f.current.value } });
      f.password.value = f.confirm.value = f.current.value = "";
      toast(password ? "Password changed" : "User name changed", "success");
      $("#whoami b").textContent = authCache.username;
    } catch (e) { toast(e.message, "error"); }
  };
}

// ================================================================== import lists

// The tab switcher of the Settings section: the same pages, in the same order, as that group of the sidebar.
const settingsTabs = on => `<div class="seg">${[["#/settings", "Settings", "settings"], ["#/settings/security", "Security", "security"], ["#/statistics", "Statistics", "stats"], ["#/system", "System", "system"]]
  .map(([h, l, k]) => `<a href="${h}" class="${k === on ? "on" : ""}">${l}</a>`).join("")}</div>`;

let listMeta = null;
async function getListMeta() {
  if (!listMeta) listMeta = await api("/importlists/providers");
  return listMeta;
}
const ITEM_STATES = {
  added: ["Added", "ok"], existing: ["In library", "source"], unmatched: ["Not found", "warning"], new: ["Waiting", "queued"],
  filtered: ["Skipped", "skipped"], ignored: ["Ignored", "skipped"], removed: ["Removed", "skipped"],
};
const KIND_NAMES = { manga: "Manga", manhwa: "Manhwa", manhua: "Manhua", "one-shot": "One-shot", other: "Other" };
const MONITOR_NAMES = { all: "All chapters", future: "Future chapters", none: "None" };

function listSyncLine(data, l) {
  const s = data.syncing;
  if (s && s.list_id === l.id) return `<span class="pill queued">${s.step === "reading" ? "Reading the list…" : `Adding ${s.done + 1} of ${s.total}`}</span>`;
  if (l.last_error) return `<span class="err-text">${esc(l.last_error)}</span>`;
  return `<span class="muted small">${l.last_sync_at ? `Synced ${ago(l.last_sync_at)}` : l.enabled ? "Not synced yet" : "Off"}</span>`;
}

// ================================================================== latest releases (4.4.0)

const LATEST_STATES = { added: "Added", existing: "In library", unmatched: "Not found", skipped: "Skipped", failed: "Failed" };
const LATEST_PILL = { added: "ok", existing: "source", unmatched: "warning", skipped: "skipped", failed: "failed" };

async function latestPage() {
  const hash = location.hash;
  let state = "", shown = 50, dirty = false;
  view.innerHTML = `
    <div class="toolbar"><button class="tbtn" id="lrSave" disabled>${icon("save")}Save Changes</button><button class="tbtn" id="lrRun">${icon("refresh")}Check Now</button></div>
    <div class="page page-narrow" id="lr"><div class="card"><div class="card-body"><span class="spinner"></span></div></div></div>`;
  const row = (name, ctl, help = "") => `<div class="setting"><div class="name">${name}</div><div class="ctl">${ctl}</div>${help ? `<div class="help">${help}</div>` : ""}</div>`;

  const drawItems = async () => {
    const box = $("#lrItems");
    if (!box) return;
    const data = await api(`/latest/items?limit=${shown}${state ? `&state=${state}` : ""}`);
    if (location.hash !== hash) return;
    box.innerHTML = data.items.length ? `<div class="table-wrap" style="border:0;border-radius:0"><table class="list">
        <thead><tr><th>Series</th><th class="hide-sm">Site</th><th>Result</th><th class="hide-sm">Seen</th></tr></thead><tbody>
        ${data.items.map(x => `<tr>
          <td>${x.series_id ? `<a href="#/series/${x.series_id}">${esc(x.title)}</a>` : x.url ? `<a href="${esc(x.url)}" target="_blank" rel="noopener">${esc(x.title)}</a>` : esc(x.title)}${x.adult ? ` <span class="pill plain skipped">18+</span>` : ""}
            ${x.note ? `<div class="muted small">${esc(x.note)}</div>` : ""}</td>
          <td class="hide-sm">${esc(x.source_name)}</td>
          <td><span class="pill ${LATEST_PILL[x.state] || ""}">${esc(LATEST_STATES[x.state] || x.state)}</span></td>
          <td class="hide-sm muted">${ago(x.last_seen_at)}</td></tr>`).join("")}</tbody></table></div>
        ${data.total > data.items.length ? `<div class="card-body"><button class="btn ghost small" id="lrMore">Show more (${data.total - data.items.length} left)</button></div>` : ""}`
      : `<div class="card-body muted">Nothing here yet.</div>`;
    if ($("#lrMore")) $("#lrMore").onclick = () => { shown += 100; drawItems(); };
  };

  const draw = async () => {
    const [st, s] = await Promise.all([api("/latest"), api("/settings")]);
    if (location.hash !== hash) return;
    const c = st.counts || {}, kinds = new Set(s.latest_kinds || []), skip = new Set(s.latest_skip_sources || []);
    const free = st.free_bytes != null ? `${fmtBytes(st.free_bytes)} free` : "";
    const reading = st.sites.filter(x => (st.active || [st.current]).includes(x.key)).map(x => x.name).join(", ");
    const scroll = window.scrollY;
    $("#lr").innerHTML = `
      <p class="muted" style="margin-top:0">Downloads every new chapter your sites publish, not only those of your library. Each site's latest-updates page is read on a schedule;
        a series new to you is matched on the metadata index and added, monitored for new chapters only. Raws, machine translations, novels and whole series uploaded at once are left out, and every chapter is downloaded once, from the best site.</p>
      ${st.moving ? `<div class="card"><div class="card-body"><span class="spinner"></span> Moving the latest folder's series into the library: ${st.moving.done} of ${st.moving.total || "…"}</div></div>`
        : st.series_in_latest_folder ? `<div class="card"><div class="card-body">${plural(st.series_in_latest_folder, "series")} ${st.series_in_latest_folder === 1 ? "is" : "are"} still in the separate latest folder.
          <button class="btn small" id="lrMove" type="button" style="margin-left:8px">Move them into the library</button></div></div>` : ""}
      ${st.paused ? `<div class="card"><div class="card-body warn-text">${esc(st.paused)}</div></div>` : ""}
      <form id="lrForm">
      <div class="card"><div class="card-head"><h3>Latest releases</h3>${st.running ? `<span class="pill queued">Reading ${esc(reading || "")}</span>` : ""}</div><div class="card-body">
        ${row("Download the latest releases", `<label class="switch"><input type="checkbox" name="latest_enabled" ${s.latest_enabled ? "checked" : ""}><span></span></label>`,
          `Into <code>${esc(st.folder)}</code>${free ? ` (${free})` : ""}.${st.into_library ? "" : " Add this folder to your reader app as a separate library."}`)}
        ${st.has_latest_folder ? row("Put them in the library", `<label class="switch"><input type="checkbox" name="latest_into_library" ${s.latest_into_library ? "checked" : ""}><span></span></label>`,
          "New series go into your library instead of the separate latest folder. Series already there stay until you move them.") : ""}
        ${row("Read the sites every", `<input class="input" type="number" name="latest_interval_minutes" min="15" value="${s.latest_interval_minutes}" style="width:110px"> <span class="muted">minutes</span>`,
          `Last read ${st.last_run ? ago(st.last_run) : "not yet"}${st.next_run ? `, next ${ago(st.next_run)}` : ""}.`)}
        ${row("Stop adding below", `<input class="input" type="number" name="latest_min_free_gb" min="0" value="${s.latest_min_free_gb}" style="width:110px"> <span class="muted">GB free</span>`,
          "Nothing new is added while the folder's disk has less free space than this. Chapters already queued still download.")}
        ${row("Older chapters too", `<label class="switch"><input type="checkbox" name="latest_backfill" ${s.latest_backfill ? "checked" : ""}><span></span></label>`,
          "When a series is added, download all its chapters, not only the new ones. Uses much more space.")}
        ${row("Bulk uploads", `<input class="input" type="number" name="latest_bulk_limit" min="1" max="100" value="${s.latest_bulk_limit}" style="width:110px"> <span class="muted">chapters</span>`,
          "A series new to you with more new chapters than this in one read is a site uploading its back catalogue: it is added only once it gets a normal new chapter.")}
        ${showAdult ? row("Include 18+", `<label class="switch"><input type="checkbox" name="latest_include_adult" ${s.latest_include_adult ? "checked" : ""}><span></span></label>`, "18+ series and the 18+ sites' feeds.") : ""}
        ${row("Types", `<div class="check-chips">${Object.entries(KIND_NAMES).map(([k, n]) => `<label><input type="checkbox" data-kind="${k}" ${kinds.has(k) ? "checked" : ""}><span>${esc(n)}</span></label>`).join("")}</div>`,
          "Leave all unticked to add every type.")}
      </div></div>
      <div class="card"><div class="card-head"><h3>Sites</h3><span class="muted small">${st.sites_without_feed.length ? `No feed: ${st.sites_without_feed.map(esc).join(", ")}` : ""}</span></div>
        <div class="table-wrap" style="border:0;border-radius:0"><table class="list">
          <thead><tr><th>Site</th><th>Follow</th><th class="hide-sm">Last read</th><th class="num">Series</th></tr></thead><tbody>
          ${st.sites.map(x => `<tr><td>${esc(x.name)}${x.enabled ? "" : ` <span class="pill plain skipped">site off</span>`}${x.last_error ? `<div class="warn-text small">${esc(x.last_error)}</div>` : ""}</td>
            <td><label class="switch"><input type="checkbox" data-site="${esc(x.key)}" ${skip.has(x.key) ? "" : "checked"}><span></span></label></td>
            <td class="hide-sm muted">${x.last_run_at ? ago(x.last_run_at) : "not yet"}</td><td class="num">${x.last_count ?? ""}</td></tr>`).join("")}
          </tbody></table></div></div>
      </form>
      <div class="card"><div class="card-head"><h3>Series from the feeds</h3><span class="muted small">${plural(st.series_in_folder, "series")} in the folder</span></div>
        <div class="card-body"><div class="check-chips" id="lrStates">
          <label><input type="radio" name="lrst" value="" ${state ? "" : "checked"}><span>All</span></label>
          ${Object.entries(LATEST_STATES).map(([k, n]) => `<label><input type="radio" name="lrst" value="${k}" ${state === k ? "checked" : ""}><span>${n} ${c[k] || 0}</span></label>`).join("")}</div></div>
        <div id="lrItems"></div></div>`;
    window.scrollTo(0, scroll);
    const form = $("#lrForm");
    form.oninput = form.onchange = () => { dirty = true; $("#lrSave").disabled = false; };
    if ($("#lrMove")) $("#lrMove").onclick = async () => {
      if (dirty) return toast("Save your changes first", "error");
      try {
        await api("/latest/move-to-library", { method: "POST" });
        toast("Moving them into the library");
      } catch (e) { return toast(e.message, "error"); }
      draw();
    };
    $("#lrStates").onchange = e => {
      state = e.target.value;
      shown = 50;
      drawItems();
    };
    await drawItems();
  };

  $("#lrSave").onclick = async () => {
    const form = $("#lrForm");
    const body = {
      latest_enabled: form.latest_enabled.checked,
      latest_interval_minutes: +form.latest_interval_minutes.value,
      latest_min_free_gb: +form.latest_min_free_gb.value,
      latest_bulk_limit: +form.latest_bulk_limit.value,
      latest_backfill: form.latest_backfill.checked,
      latest_kinds: $$("[data-kind]", form).filter(x => x.checked).map(x => x.dataset.kind),
      latest_skip_sources: $$("[data-site]", form).filter(x => !x.checked).map(x => x.dataset.site),
    };
    if (form.latest_include_adult) body.latest_include_adult = form.latest_include_adult.checked;
    if (form.latest_into_library) body.latest_into_library = form.latest_into_library.checked;
    try {
      await api("/settings", { method: "PUT", body });
      toast("Saved", "success");
      dirty = false;
      $("#lrSave").disabled = true;
      draw();
    } catch (e) { toast(e.message, "error"); }
  };
  $("#lrRun").onclick = async () => {
    try {
      const r = await api("/latest/run", { method: "POST", body: {} });
      toast(r.started ? "Reading the sites' latest releases now" : "Already reading them");
      setTimeout(draw, 1500);
    } catch (e) { toast(e.message, "error"); }
  };
  await draw();
  every(10000, () => location.hash === hash && !dirty && !document.querySelector(".modal") && draw());
}

async function importListsPage() {
  const hash = location.hash;
  view.innerHTML = `
    <div class="toolbar"><button class="tbtn" id="addList">${icon("plus")}Add List</button><button class="tbtn" id="syncAll">${icon("refresh")}Sync All Now</button></div>
    <div class="page page-narrow" id="lists"></div>`;
  const draw = async () => {
    const [data, meta] = await Promise.all([api("/importlists"), getListMeta()]);
    if (location.hash !== hash) return;
    const box = $("#lists");
    const scroll = window.scrollY;
    box.innerHTML = `
      <p class="muted" style="margin-top:0">Import the series you keep on ${meta.providers.map(p => esc(p.name)).join(", ")}. Every series on the list is found on the metadata index and added to the library;
        the lists are read again every ${plural(data.interval_hours, "hour")} for series you added there since.</p>
      ${data.lists.length ? `<div class="list-cards">${data.lists.map(l => {
        const c = l.counts || {};
        return `<a class="card list-card ${l.enabled ? "" : "off"}" href="#/settings/lists/${l.id}">
          <div class="card-head"><h3 class="ellipsis">${esc(l.name)}</h3><span class="pill source plain">${esc(l.provider_name)}</span>${l.enabled ? "" : `<span class="pill skipped plain">off</span>`}</div>
          <div class="card-body"><div class="list-counts">
            <span><b>${c.added || 0}</b> added</span><span><b>${c.existing || 0}</b> in library</span>
            ${c.unmatched ? `<span class="warn-text"><b>${c.unmatched}</b> not found</span>` : ""}${c.new ? `<span><b>${c.new}</b> waiting</span>` : ""}
            <span class="faint">${c.total || 0} on the list</span></div>
            <div class="list-meta">${listSyncLine(data, l)}<span class="faint small">Monitor: ${esc(MONITOR_NAMES[l.monitor] || l.monitor)}</span></div></div></a>`;
      }).join("")}</div>` : `<div class="card">${emptyState("book", "No import lists yet", "Add your AniList, MyAnimeList, MangaUpdates, Kitsu or MangaDex list, and its series show up in the library.", `<button class="btn primary" id="addList2">${icon("plus")} Add List</button>`)}</div>`}
      <div class="card"><div class="card-head"><h3>Schedule</h3></div><div class="card-body">
        <div class="setting"><div class="name">Read the lists again every</div>
          <div class="ctl"><input class="input" type="number" id="ivl" min="1" value="${data.interval_hours}" style="width:110px"> <span class="muted">hours</span><button class="btn small" id="ivlSave" disabled>Save</button></div>
          <div class="help">New series on a list are added at the next sync. ${data.next_run ? `Next sync ${ago(data.next_run)}.` : ""} Removing a series from the library does not bring it back, and removing it from the list keeps it in the library.</div></div>
      </div></div>`;
    window.scrollTo(0, scroll);
    if ($("#addList2")) $("#addList2").onclick = () => listDialog(null, draw);
    $("#ivl").oninput = () => { $("#ivlSave").disabled = false; };
    $("#ivlSave").onclick = async () => {
      try { await api("/settings", { method: "PUT", body: { import_lists_interval_hours: +$("#ivl").value } }); toast("Saved", "success"); draw(); } catch (e) { toast(e.message, "error"); }
    };
  };
  $("#addList").onclick = () => listDialog(null, draw);
  $("#syncAll").onclick = async () => {
    const r = await api("/importlists/sync", { method: "POST" });
    toast(r.started ? "Reading every list now" : "A sync is already running");
    setTimeout(draw, 1000);
  };
  await draw();
  every(4000, () => location.hash === hash && !document.querySelector(".modal") && document.activeElement?.id !== "ivl" && draw());
}

/** Add a list (l = null) or edit one. */
async function listDialog(l, done) {
  const meta = await getListMeta();
  let prov = l ? meta.providers.find(p => p.key === l.provider) : meta.providers[0];
  const statuses = new Set(l ? l.statuses : meta.default_statuses);
  const kinds = new Set(l ? l.kinds : []);
  const fieldsHtml = p => p.fields.map(f => `<label class="field"><span>${esc(f.label)}</span>
      <input class="input" name="f_${esc(f.name)}" value="${esc((l && l.provider === p.key && l.settings[f.name]) || "")}" placeholder="${esc(f.placeholder || "")}" autocomplete="off" autocapitalize="off" spellcheck="false" ${f.required ? "required" : ""}>
      ${f.help ? `<small class="muted">${esc(f.help)}</small>` : ""}</label>`).join("");
  modal({
    title: l ? `Edit ${l.name}` : "Add import list",
    body: `
      ${l ? "" : `<div class="field"><span>Where is your list?</span><div class="provider-pick" id="provPick">${meta.providers.map(p => `<button type="button" data-prov="${esc(p.key)}" class="${p.key === prov.key ? "on" : ""}">${esc(p.name)}</button>`).join("")}</div></div>`}
      <p class="muted small" id="provDesc" style="margin-top:0">${esc(prov.description)}</p>
      <form id="listForm" autocomplete="off">
        <div id="provFields">${fieldsHtml(prov)}</div>
        <label class="field"><span>Name</span><input class="input" name="name" value="${esc(l ? l.name : "")}" placeholder="Optional, e.g. My AniList"></label>
        <div class="field" id="stField" ${prov.has_statuses ? "" : "hidden"}><span>Import series that are</span><div class="check-chips">
          ${meta.statuses.map(s => `<label><input type="checkbox" data-st="${s.key}" ${statuses.has(s.key) ? "checked" : ""}><span>${esc(s.name)}</span></label>`).join("")}</div></div>
        <div class="field"><span>Only these types</span><div class="check-chips">
          ${meta.kinds.map(k => `<label><input type="checkbox" data-kind="${k}" ${kinds.has(k) ? "checked" : ""}><span>${esc(KIND_NAMES[k] || k)}</span></label>`).join("")}</div>
          <small class="muted">Leave all unticked to import every type. Novels are never imported.</small></div>
        <label class="field"><span>Monitor new series</span><select class="input" name="monitor">
          ${Object.entries(MONITOR_NAMES).map(([k, n]) => `<option value="${k}" ${(l ? l.monitor : "all") === k ? "selected" : ""}>${n}</option>`).join("")}</select>
          <small class="muted">All chapters downloads every chapter of each added series. Series already in the library are left as they are.</small></label>
        ${l ? `<label class="field row"><input type="checkbox" name="enabled" ${l.enabled ? "checked" : ""}><span>Sync this list on the schedule</span></label>` : ""}
      </form>
      <div id="testOut" class="test-out" hidden></div>`,
    foot: `<button class="btn ghost" id="lTest">${icon("search")} Test</button><div class="spacer"></div><button class="btn ghost" data-close>Cancel</button><button class="btn primary" id="lSave">${icon("save")} ${l ? "Save" : "Add List"}</button>`,
    onMount: (bg, close) => {
      const form = $("#listForm", bg);
      const settings = () => Object.fromEntries(prov.fields.map(f => [f.name, form[`f_${f.name}`].value.trim()]));
      if ($("#provPick", bg)) $("#provPick", bg).onclick = e => {
        const b = e.target.closest("[data-prov]");
        if (!b) return;
        prov = meta.providers.find(p => p.key === b.dataset.prov);
        $$("[data-prov]", bg).forEach(x => x.classList.toggle("on", x === b));
        $("#provDesc", bg).textContent = prov.description;
        $("#provFields", bg).innerHTML = fieldsHtml(prov);
        $("#stField", bg).hidden = !prov.has_statuses;
        $("#testOut", bg).hidden = true;
      };
      $("#lTest", bg).onclick = async e => {
        const btn = e.currentTarget, out = $("#testOut", bg);
        btn.disabled = true;
        out.hidden = false;
        out.className = "test-out";
        out.innerHTML = `<span class="spinner"></span> Reading the list…`;
        try {
          const r = await api("/importlists/test", { method: "POST", body: { provider: prov.key, settings: settings() } });
          const st = Object.entries(r.statuses || {}).map(([k, n]) => `${n} ${esc((meta.statuses.find(s => s.key === k) || {}).name || k).toLowerCase()}`).join(", ");
          out.className = "test-out ok";
          out.innerHTML = `${icon("check")} <div><b>Found ${r.count} series</b>${st ? ` (${st})` : ""}${r.sample.length ? `<div class="muted small">${r.sample.map(esc).join(" · ")}${r.count > r.sample.length ? " …" : ""}</div>` : ""}</div>`;
        } catch (err) {
          out.className = "test-out bad";
          out.innerHTML = `${icon("alert")} <div>${esc(err.message)}</div>`;
        } finally { btn.disabled = false; }
      };
      $("#lSave", bg).onclick = async e => {
        const btn = e.currentTarget;
        const body = {
          name: form.name.value.trim() || null, settings: settings(), monitor: form.monitor.value,
          statuses: $$("[data-st]", bg).filter(i => i.checked).map(i => i.dataset.st),
          kinds: $$("[data-kind]", bg).filter(i => i.checked).map(i => i.dataset.kind),
        };
        if (prov.has_statuses && !body.statuses.length) return toast("Tick at least one reading state", "error");
        btn.disabled = true;
        try {
          if (l) {
            await api(`/importlists/${l.id}`, { method: "PATCH", body: { ...body, enabled: form.enabled.checked } });
            toast("Saved", "success");
          } else {
            const created = await api("/importlists", { method: "POST", body: { ...body, provider: prov.key } });
            await api(`/importlists/${created.id}/sync`, { method: "POST" });
            toast(`Added ${created.name}; reading it now`, "success");
          }
          close();
          done && done();
        } catch (err) { toast(err.message, "error"); btn.disabled = false; }
      };
    },
  });
}

async function importListPage(id) {
  const hash = location.hash;
  let filter = "all";
  const meta = await getListMeta();
  view.innerHTML = `
    <div class="toolbar"><a class="tbtn" href="#/settings/lists">${icon("chevron", "flip")}Import Lists</a><div class="sep"></div>
      <button class="tbtn" id="sync">${icon("refresh")}Sync Now</button><button class="tbtn" id="edit">${icon("settings")}Edit</button><button class="tbtn" id="del">${icon("trash")}Delete</button></div>
    <div class="page" id="lp"></div>`;
  let l, items = [];
  const draw = async () => {
    const all = await api("/importlists");
    [l, items] = await Promise.all([api(`/importlists/${id}`), api(`/importlists/${id}/items`)]);
    if (location.hash !== hash) return;
    const counts = items.reduce((a, i) => ((a[i.state] = (a[i.state] || 0) + 1), a), {});
    const shown = items.filter(i => filter === "all" || i.state === filter);
    const stName = k => (meta.statuses.find(s => s.key === k) || {}).name || "";
    const scroll = window.scrollY;
    $("#lp").innerHTML = `
      <div class="list-head"><div style="min-width:0"><h1 class="ellipsis">${esc(l.name)}</h1>
        <div class="muted small">${esc(l.provider_name)} · ${Object.values(l.settings).map(esc).join(" · ")} · Monitor: ${esc(MONITOR_NAMES[l.monitor] || l.monitor)}${l.kinds.length ? ` · Only ${l.kinds.map(k => KIND_NAMES[k] || k).join(", ")}` : ""}</div>
        <div style="margin-top:6px">${listSyncLine(all, l)}</div></div></div>
      <div class="chapter-tools"><div class="seg" id="itFilter">
        ${["all", "added", "existing", "unmatched", "new", "filtered", "ignored", "removed"].filter(k => k === "all" || counts[k] || k === filter)
          .map(k => `<button data-f="${k}" class="${filter === k ? "on" : ""}">${k === "all" ? "All" : ITEM_STATES[k][0]} <span class="count">${k === "all" ? items.length : counts[k] || 0}</span></button>`).join("")}</div></div>
      ${shown.length ? `<div class="table-wrap"><table class="list items">
        <thead><tr><th>Series</th><th class="hide-sm">On the list</th><th>Result</th><th class="act"></th></tr></thead><tbody>
        ${shown.map(i => `<tr>
          <td><div class="poster-cell">${cover(i.cover_url || "", i.title)}<span style="min-width:0"><span class="ellipsis" style="display:block">${i.url ? `<a href="${esc(i.url)}" target="_blank" rel="noopener" style="color:var(--text)">${esc(i.title)}</a>` : esc(i.title)}</span>
            <span class="faint small">${[i.kind, i.status ? stName(i.status) : ""].filter(Boolean).map(esc).join(" · ")}</span></span></div></td>
          <td class="hide-sm muted small">${i.note ? esc(i.note) : ""}</td>
          <td><span class="pill ${ITEM_STATES[i.state][1]}">${ITEM_STATES[i.state][0]}</span>${i.series_id ? `<div class="small ellipsis"><a href="#/series/${i.series_id}">${esc(i.series_title || "Open")}</a></div>` : ""}</td>
          <td class="act nowrap">${itemActions(i)}</td></tr>`).join("")}
        </tbody></table></div>`
        : `<div class="card">${emptyState("book", items.length ? "Nothing here" : l.last_sync_at ? "The list is empty" : "Not read yet", items.length ? "" : "Use Sync Now to read it.")}</div>`}`;
    window.scrollTo(0, scroll);
  };
  const itemActions = i => {
    const b = (act, label, cls = "") => `<button class="btn small ${cls}" data-act="${act}" data-id="${i.id}">${label}</button>`;
    if (i.state === "unmatched") return b("find", "Find", "primary") + b("ignore", "Ignore", "ghost");
    if (i.state === "filtered") return b("find", "Add anyway", "ghost");
    if (i.state === "ignored") return b("unignore", "Unignore", "ghost");
    if (i.state === "removed") return b("retry", "Add again", "ghost");
    return "";
  };
  $("#lp").onclick = async e => {
    const f = e.target.closest("[data-f]");
    if (f) { filter = f.dataset.f; return draw(); }
    const btn = e.target.closest("[data-act]");
    if (!btn) return;
    const item = items.find(x => x.id === +btn.dataset.id);
    const act = btn.dataset.act;
    if (act === "find") return matchDialog(item, draw);
    btn.disabled = true;
    try {
      if (act === "ignore" || act === "unignore") await api(`/importlists/items/${item.id}/ignore`, { method: "POST", body: { ignored: act === "ignore" } });
      if (act === "retry") {
        btn.innerHTML = `<span class="spinner"></span>`;
        const r = await api(`/importlists/items/${item.id}/retry`, { method: "POST" });
        toast(r.series_id ? `Added ${r.series_title || item.title}` : `${item.title}: ${r.note || "not found"}`, r.series_id ? "success" : "info");
        libraryCache.at = 0;
      }
      draw();
    } catch (err) { toast(err.message, "error"); btn.disabled = false; }
  };
  $("#sync").onclick = async () => {
    const r = await api(`/importlists/${id}/sync`, { method: "POST" });
    toast(r.started ? "Reading the list now" : "A sync is already running");
    setTimeout(draw, 1000);
  };
  $("#edit").onclick = () => listDialog(l, draw);
  $("#del").onclick = async () => {
    const ok = await confirmDialog({ title: "Delete import list", ok: "Delete", danger: true, text: `Stop importing from ${esc(l.name)}? Series it added stay in the library.` });
    if (!ok) return;
    await api(`/importlists/${id}`, { method: "DELETE" });
    toast("Import list deleted", "success");
    location.hash = "#/settings/lists";
  };
  await draw();
  every(5000, () => location.hash === hash && !document.querySelector(".modal") && draw());
}

/** Pick the metadata entry for a list entry that was not found automatically. */
async function matchDialog(item, done) {
  const indexer = await getIndexer();
  const all = indexer.all || [indexer];
  let ix = indexer.key;
  modal({
    title: `Find ${item.title}`,
    body: `
      <p class="muted small" style="margin-top:0">Pick the right series, and it is added to the library. Search by title or paste a ${esc(all.map(x => x.name).join(" or "))} link.
        ${item.alt_titles.length ? `<br>Also known as: ${esc(item.alt_titles.slice(0, 5).join(" · "))}` : ""}</p>
      ${all.length > 1 ? `<div class="seg" id="mxPick" role="group" aria-label="Search in" style="margin-bottom:10px">${all.map(x => `<button type="button" data-ix="${esc(x.key)}" class="${x.key === ix ? "on" : ""}">${esc(x.name)}</button>`).join("")}</div>` : ""}
      <form class="add-form compact" id="mxForm"><input class="input" id="mxQ" type="search" value="${esc(item.title)}"><button class="btn primary">${icon("search")}</button></form>
      <div id="mxRes" class="results compact"></div>`,
    foot: `<div class="spacer"></div><button class="btn ghost" data-close>Close</button>`,
    onMount: (bg, close) => {
      const search = async () => {
        const box = $("#mxRes", bg);
        box.innerHTML = `<div class="loading"><span class="spinner"></span></div>`;
        try {
          const rows = await api(`/indexer/search?q=${encodeURIComponent($("#mxQ", bg).value.trim())}&indexer=${encodeURIComponent(ix)}`);
          box.innerHTML = rows.length ? rows.map((r, i) => `<div class="result">
              <div class="art">${cover(r.cover_url || "", r.title)}</div>
              <div style="min-width:0"><div class="t">${esc(r.title)}</div>
                <div class="muted small">${[r.type, r.year, r.latest_chapter ? `${num(r.latest_chapter)} ch` : ""].filter(Boolean).map(esc).join(" · ")}
                  ${r.url ? ` · <a href="${esc(r.url)}" target="_blank" rel="noopener">open</a>` : ""}</div></div>
              <div class="actions">${r.library_id ? `<button class="btn small" data-pick="${i}">In library</button>` : `<button class="btn small primary" data-pick="${i}">Add</button>`}</div></div>`).join("")
            : emptyState("search", "No results", "Try another title, or another index above.");
          $$("[data-pick]", box).forEach(b => b.onclick = async () => {
            const r = rows[+b.dataset.pick];
            b.disabled = true;
            b.innerHTML = `<span class="spinner"></span>`;
            try {
              await api(`/importlists/items/${item.id}/match`, { method: "POST", body: { indexer_id: r.indexer_id, indexer: r.indexer } });
              close();
              libraryCache.at = 0;
              toast(r.library_id ? `${r.title} is in the library` : `Added ${r.title}`, "success");
              done();
            } catch (e) { toast(e.message, "error"); b.disabled = false; b.textContent = "Add"; }
          });
        } catch (e) { box.innerHTML = emptyState("alert", "Search failed", esc(e.message)); }
      };
      $("#mxForm", bg).onsubmit = e => { e.preventDefault(); search(); };
      if ($("#mxPick", bg)) $("#mxPick", bg).onclick = e => {
        const b = e.target.closest("[data-ix]");
        if (!b || b.dataset.ix === ix) return;
        ix = b.dataset.ix;
        $$("[data-ix]", bg).forEach(x => x.classList.toggle("on", x === b));
        search();
      };
      search();
    },
  });
}

async function systemPage() {
  const hash = location.hash;
  const draw = async () => {
    const [st, s, sources, lib, indexer] = await Promise.all([api("/status"), api("/settings"), getSources(), getLibrary(), getIndexer()]);
    if (location.hash !== hash) return;
    const d = st.downloading;
    $("#sys").innerHTML = `
      <div class="card"><div class="card-head"><h3>Status</h3></div><div class="card-body"><dl class="kv">
        <dt>Version</dt><dd>ManhuaScraper ${esc(st.version)}</dd>
        <dt>Library</dt><dd><code>${esc(s.library_dir)}</code></dd>
        <dt>App data</dt><dd><code>${esc(s.data_dir)}</code></dd>
        <dt>Series</dt><dd>${lib.length} (${lib.filter(x => x.monitored).length} monitored)</dd>
        <dt>Metadata</dt><dd>${(indexer.all || [indexer]).map(x => `<a href="${esc(x.url)}" target="_blank" rel="noopener">${esc(x.name)}</a>`).join(", then ")} ·
          ${lib.filter(x => x.index_state === "linked").length} matched${lib.some(x => x.index_state === "none") ? `, ${lib.filter(x => x.index_state === "none").length} from site details` : ""}${st.pending_match ? `, ${st.pending_match} waiting` : ""}${st.needs_review ? `, <a href="#/" id="reviewLink">${st.needs_review} need a match</a>` : ""}</dd>
        ${st.checking ? `<dt>Checking</dt><dd>Series ${st.checking.done + 1} of ${st.checking.total}</dd>` : ""}
        <dt>Downloading</dt><dd>${d ? ((st.downloads || []).length > 1 ? `${st.downloads.length} chapters at once` : `${esc(d.series_title)} · ${esc(d.chapter_name)} (${d.done}/${d.total || "?"})`) : `<span class="muted">Idle</span>`}${st.speed && st.speed.chapters_per_hour ? ` · ${fmtNum(Math.round(st.speed.chapters_per_hour))} chapters/hour, ${fmtBytes(st.speed.bytes_per_second)}/s` : ""}</dd>
        ${Object.values(st.slowed_down || {}).some(Boolean) ? `<dt>Slowed down</dt><dd>${Object.entries(st.slowed_down).filter(([, v]) => v).map(([k, v]) => `${esc(sourceName(k))} asked us to slow down ${plural(v, "time")}`).join(", ")} since the app started</dd>` : ""}
        ${Object.values(st.blocked || {}).some(Boolean) ? `<dt>Blocked</dt><dd>${Object.entries(st.blocked).filter(([, v]) => v).map(([k, v]) => `${esc(sourceName(k))} blocked us ${plural(v, "time")}`).join(", ")} since the app started (bot protection; the site is paused and slowed down)</dd>` : ""}
      </dl></div></div>
      <div class="card"><div class="card-head"><h3>Scheduled tasks</h3></div>
        <div class="table-wrap" style="border:0;border-radius:0"><table class="list">
          <thead><tr><th>Task</th><th class="hide-sm">Interval</th><th>Last run</th><th>Next run</th><th class="act"></th></tr></thead>
          <tbody><tr><td>Check monitored series for new chapters</td><td class="hide-sm muted">${s.check_interval_minutes} min</td>
            <td class="muted nowrap">${st.last_check ? ago(st.last_check) : "never"}</td><td class="muted nowrap">${st.next_check ? ago(st.next_check) : "soon"}</td>
            <td class="act"><button class="btn small" id="runNow">${icon("play")} Run now</button></td></tr>
            <tr><td><a href="#/settings/lists">Sync import lists</a>${st.import_lists && st.import_lists.syncing ? ` <span class="pill queued">${esc(st.import_lists.syncing.name)}</span>` : ""}</td><td class="hide-sm muted">${s.import_lists_interval_hours} h</td>
            <td class="muted nowrap">${st.import_lists && st.import_lists.last_run ? ago(st.import_lists.last_run) : "never"}</td><td class="muted nowrap">${st.import_lists && st.import_lists.next_run ? ago(st.import_lists.next_run) : "—"}</td>
            <td class="act"><button class="btn small" id="runLists">${icon("play")} Run now</button></td></tr></tbody></table></div></div>
      <div class="card"><div class="card-head"><h3>Sources</h3><span class="muted small">${sources.length} installed</span></div>
        <div class="table-wrap" style="border:0;border-radius:0"><table class="list">
          <thead><tr><th>Site</th><th class="hide-sm">Key</th><th class="hide-sm">Language</th><th>Series</th></tr></thead>
          <tbody>${sources.map(x => `<tr><td><a href="${esc(x.url)}" target="_blank" rel="noopener">${esc(x.name)}</a>${x.enabled ? "" : ` <span class="pill skipped plain">off</span>`}</td><td class="hide-sm muted"><code>${esc(x.key)}</code></td>
            <td class="hide-sm muted">${esc(x.lang || "")}</td><td>${lib.filter(l => (l.sources || []).includes(x.key)).length}</td></tr>`).join("")}</tbody></table></div></div>
      <div class="card"><div class="card-head"><h3>More</h3></div><div class="card-body"><dl class="kv">
        <dt>API</dt><dd><a href="/docs" target="_blank" rel="noopener">Interactive API docs</a></dd>
        <dt>Project</dt><dd><a href="https://github.com/Xpoteka/ManhuaScraper" target="_blank" rel="noopener">github.com/Xpoteka/ManhuaScraper</a></dd>
      </dl></div></div>`;
    if ($("#reviewLink")) $("#reviewLink").onclick = () => { ui.filter = "review"; saveUi(); };
    $("#runNow").onclick = async () => { await api("/system/check-now", { method: "POST" }); toast("Checking all monitored series for new chapters"); setTimeout(draw, 1500); };
    $("#runLists").onclick = async () => { const r = await api("/importlists/sync", { method: "POST" }); toast(r.started ? "Reading every import list now" : "A sync is already running"); setTimeout(draw, 1500); };
  };
  view.innerHTML = `
    <div class="toolbar"><button class="tbtn" id="rf">${icon("refresh")}Refresh</button><div class="spacer"></div>
      ${settingsTabs("system")}</div>
    <div class="page page-narrow" id="sys"></div>`;
  $("#rf").onclick = draw;
  await draw();
  every(10000, draw);
}

// ================================================================== statistics

function fmtBytes(n) {
  if (!n) return "0 B";
  const u = ["B", "KB", "MB", "GB", "TB", "PB"];
  const i = Math.min(u.length - 1, Math.floor(Math.log(n) / Math.log(1024)));
  return `${(n / 1024 ** i).toFixed(i >= 3 ? 2 : i ? 1 : 0)} ${u[i]}`;
}
const fmtNum = n => Number(n || 0).toLocaleString();

const STATE_LABELS = [
  ["downloaded", "Downloaded"], ["missing", "Missing"], ["queued", "Queued"], ["downloading", "Downloading"],
  ["failed", "Failed"], ["skipped", "Skipped"],
];

/** Horizontal bars, one hue: label, bar, value. */
function hbars(rows, fmt = fmtNum) {
  const max = Math.max(1, ...rows.map(r => r.value));
  return `<div class="hbars">${rows.map(r => `
    <div class="hbar" title="${esc(r.label)}: ${esc(fmt(r.value))}">
      <span class="l ellipsis">${r.href ? `<a href="${r.href}">${esc(r.label)}</a>` : esc(r.label)}</span>
      <span class="b"><i style="width:${Math.max(r.value ? 1.5 : 0, (100 * r.value) / max)}%"></i></span>
      <span class="v">${esc(fmt(r.value))}${r.sub ? ` <span class="faint">${esc(r.sub)}</span>` : ""}</span>
    </div>`).join("")}</div>`;
}

/** Daily downloads as an SVG column chart, failures stacked on top. Hover shows the day's numbers. */
function activityChart(days, width = 720) {
  const W = Math.max(280, Math.round(width)), H = W < 500 ? 170 : 220, padL = 40, padB = 22, padT = 10;
  const max = Math.max(4, ...days.map(d => d.downloaded + d.failed));
  const step = Math.pow(10, Math.floor(Math.log10(max))) / 2;
  const top = Math.ceil(max / (2 * step)) * 2 * step;  // even multiple of a round step, so the middle tick is round too
  const bw = (W - padL) / days.length;
  const y = v => padT + (H - padT - padB) * (1 - v / top);
  const ticks = [0, top / 2, top].map(t => `<g class="tick"><line x1="${padL}" x2="${W}" y1="${y(t)}" y2="${y(t)}"/><text x="${padL - 6}" y="${y(t) + 4}" text-anchor="end">${fmtNum(Math.round(t))}</text></g>`).join("");
  const labelEvery = Math.ceil(days.length / 6);
  const bars = days.map((d, i) => {
    const x = padL + i * bw + Math.max(1, bw * 0.15), w = Math.max(1, bw * 0.7);
    const yd = y(d.downloaded), yf = y(d.downloaded + d.failed);
    const date = new Date(d.date + "T00:00:00");
    const label = date.toLocaleDateString(undefined, { month: "short", day: "numeric" });
    return `<g class="col" tabindex="0" data-tip="${esc(label)}: ${fmtNum(d.downloaded)} downloaded${d.failed ? `, ${fmtNum(d.failed)} failed` : ""}">
      <rect class="hit" x="${padL + i * bw}" y="${padT}" width="${bw}" height="${H - padT - padB}"/>
      ${d.downloaded ? `<rect class="ok" x="${x}" y="${yd}" width="${w}" height="${y(0) - yd}" rx="${Math.min(3, w / 2)}"/>` : ""}
      ${d.failed ? `<rect class="bad" x="${x}" y="${yf}" width="${w}" height="${Math.max(1, yd - yf - (d.downloaded ? 2 : 0))}" rx="${Math.min(3, w / 2)}"/>` : ""}
      ${i % labelEvery === 0 ? `<text class="xl" x="${padL + i * bw + bw / 2}" y="${H - 6}" text-anchor="middle">${esc(label)}</text>` : ""}
    </g>`;
  }).join("");
  return `<div class="chart"><svg viewBox="0 0 ${W} ${H}" width="${W}" height="${H}" role="img" aria-label="Chapters downloaded per day">${ticks}${bars}</svg><div class="chart-tip" hidden></div></div>`;
}

async function statsPage(daysArg) {
  const token = routeToken;
  let days = +(daysArg || 30);
  let gen = 0;
  let measurePoll = null;
  let toastWhenMeasured = false;
  const clearMeasurePoll = () => { if (measurePoll) { clearTimeout(measurePoll); measurePoll = null; } };
  const draw = async (refresh = false) => {
    const mine = ++gen;
    if (refresh) toastWhenMeasured = true;
    const [st, sources] = await Promise.all([api(`/stats?days=${days}${refresh ? "&refresh=true" : ""}`), getSources()]);
    if (token !== routeToken || mine !== gen) return;
    clearMeasurePoll();
    const ch = st.chapters, se = st.series, files = st.files, disk = st.disk;
    const total = ch.available;
    const dl = ch.by_state.downloaded;
    const sum30 = st.activity.reduce((a, d) => a + d.downloaded, 0);
    const fail30 = st.activity.reduce((a, d) => a + d.failed, 0);
    const measuring = !!files.measuring;
    const measureProgress = files.to_measure ? `measuring ${fmtNum(files.measured)} / ${fmtNum(files.to_measure)}…` : "measuring…";
    if (!measuring && toastWhenMeasured) {
      toastWhenMeasured = false;
      toast("Library size measured", "success");
    }
    const tile = (label, value, sub = "", href = "") => `<${href ? `a href="${href}"` : "div"} class="tile"><div class="tl">${label}</div><div class="tv">${value}</div>${sub ? `<div class="ts">${sub}</div>` : ""}</${href ? "a" : "div"}>`;
    const stateBar = STATE_LABELS.filter(([k]) => ch.by_state[k]).map(([k, l]) =>
      `<i class="seg-${k}" style="flex:${ch.by_state[k]}" title="${l}: ${fmtNum(ch.by_state[k])}"></i>`).join("");
    const libShare = disk && disk.total ? (100 * files.size) / disk.total : 0;
    const otherShare = disk && disk.total ? Math.max(0, (100 * disk.used) / disk.total - libShare) : 0;
    const sizeSub = measuring ? measureProgress : dl ? `${fmtBytes(files.average_chapter)} per chapter` : "";

    $("#stats").innerHTML = `
      <div class="tiles">
        ${tile("Series", fmtNum(se.total), `${fmtNum(se.monitored)} monitored · ${fmtNum(se.complete)} all downloaded`, "#/")}
        ${tile("Chapters downloaded", fmtNum(dl), `of ${fmtNum(total)} available${total ? ` · ${Math.round((100 * dl) / total)}%` : ""}`)}
        ${tile("Missing", fmtNum(ch.missing), `${fmtNum(ch.by_state.queued + ch.by_state.downloading)} queued · ${fmtNum(ch.by_state.failed)} failed`, "#/wanted/missing")}
        ${tile("Library size", fmtBytes(files.size), sizeSub)}
        ${tile("Pages", fmtNum(ch.pages), dl ? `${Math.round(ch.pages / dl)} per chapter` : "")}
        ${tile(`Last ${days} days`, fmtNum(sum30), `chapters downloaded${fail30 ? ` · ${fmtNum(fail30)} failed` : ""}`, "#/activity/history")}
      </div>

      <div class="card"><div class="card-head"><h3>Downloads per day</h3><span class="spacer" style="flex:1"></span>
          <span class="legend small"><span><i class="caught-up"></i>Downloaded</span><span><i class="failed"></i>Failed</span></span>
          <div class="seg" id="days">${[7, 30, 90, 365].map(d => `<button data-days="${d}" class="${d === days ? "on" : ""}">${d === 365 ? "1y" : d + "d"}</button>`).join("")}</div></div>
        <div class="card-body chart-body" id="chartBody">${activityChart(st.activity, ($("#stats").clientWidth || 760) - 70)}</div></div>

      <div class="stats-grid">
        <div class="card"><div class="card-head"><h3>Chapters</h3><span class="muted small">${fmtNum(ch.total)} known</span></div><div class="card-body">
          <div class="state-bar">${stateBar || `<i style="flex:1;background:var(--surface-3)"></i>`}</div>
          <table class="list compact"><tbody>
            ${STATE_LABELS.map(([k, l]) => `<tr><td><span class="pill ${k}">${l}</span></td><td class="act">${fmtNum(ch.by_state[k])}</td></tr>`).join("")}
            <tr><td><span class="pill locked">Locked on the site</span></td><td class="act">${fmtNum(ch.locked)}</td></tr>
            ${ch.ignored ? `<tr><td><span class="pill skipped">Ignored</span></td><td class="act">${fmtNum(ch.ignored)}</td></tr>` : ""}
          </tbody></table></div></div>

        <div class="card"><div class="card-head"><h3>Storage</h3>
            ${measuring
              ? `<span class="muted small">${measureProgress}</span>`
              : `<span class="muted small" title="${esc(fmtDate(files.measured_at, true))}">measured ${ago(files.measured_at)}</span>`}
            <span style="flex:1"></span><button class="btn small ghost" id="remeasure" ${measuring ? "disabled" : ""}>${icon("refresh")} ${measuring ? "Measuring…" : "Measure"}</button></div><div class="card-body">
          ${disk ? `<div class="disk-bar" title="Library ${fmtBytes(files.size)}, other ${fmtBytes(Math.max(0, disk.used - files.size))}, free ${fmtBytes(disk.free)}">
              <i class="lib" style="width:${libShare}%"></i><i class="other" style="width:${otherShare}%"></i></div>
            <div class="legend small" style="margin:10px 0 4px"><span><i class="caught-up"></i>ManhuaScraper ${fmtBytes(files.size)}</span><span><i class="unmonitored"></i>Other files ${fmtBytes(Math.max(0, disk.used - files.size))}</span><span><i class="free"></i>Free ${fmtBytes(disk.free)}</span></div>
            <dl class="kv"><dt>Disk</dt><dd>${fmtBytes(disk.total)} total, ${Math.round((100 * disk.used) / disk.total)}% used</dd>
              ${dl && ch.by_state.missing && files.average_chapter ? `<dt>Missing chapters</dt><dd>about ${fmtBytes(files.average_chapter * ch.by_state.missing)} more to download</dd>` : ""}
              ${files.missing_files ? `<dt>Files gone</dt><dd class="lvl-warning">${fmtNum(files.missing_files)} downloaded chapters have no file any more</dd>` : ""}</dl>`
            : `<p class="muted">The library folder can't be read.</p>`}
        </div></div>

        <div class="card"><div class="card-head"><h3>Series by status</h3></div><div class="card-body">
          ${hbars(Object.entries(se.by_status).sort((a, b) => b[1] - a[1]).map(([k, v]) => ({ label: k[0].toUpperCase() + k.slice(1), value: v })))}
          ${Object.keys(se.by_type).length > 1 ? `<h4 class="sub-h">By type</h4>${hbars(Object.entries(se.by_type).sort((a, b) => b[1] - a[1]).map(([k, v]) => ({ label: k[0].toUpperCase() + k.slice(1), value: v })))}` : ""}
          ${se.needs_match ? `<p class="small muted" style="margin:12px 0 0">${fmtNum(se.needs_match)} series still need a metadata match.</p>` : ""}
        </div></div>

        <div class="card"><div class="card-head"><h3>Sites</h3><span class="muted small">chapters downloaded</span></div><div class="card-body">
          ${st.sites.length ? hbars(st.sites.sort((a, b) => b.downloaded - a.downloaded).map(x => ({ label: sourceName(x.source), value: x.downloaded, sub: `· ${fmtNum(x.series)} series` })))
            : `<p class="muted">No site linked yet.</p>`}
        </div></div>

        <div class="card"><div class="card-head"><h3>Largest series</h3><span class="muted small">on disk</span></div><div class="card-body">
          ${files.largest.length ? hbars(files.largest.map(x => ({ label: x.title, value: x.size, href: `#/series/${x.series_id}`, sub: `· ${fmtNum(x.chapters)} ch` })), fmtBytes)
            : `<p class="muted">${measuring ? "Measuring library files…" : "Nothing downloaded yet."}</p>`}
        </div></div>

        <div class="card"><div class="card-head"><h3>Top genres</h3></div><div class="card-body">
          ${st.genres.length ? hbars(st.genres.map(g => ({ label: g.genre, value: g.count }))) : `<p class="muted">No genres yet.</p>`}
        </div></div>
      </div>`;

    const safeDraw = (rf = false) => draw(rf).catch(err => toast(err.message, "error"));
    $("#days").onclick = e => { const b = e.target.closest("[data-days]"); if (b) { days = +b.dataset.days; safeDraw(); } };
    $("#remeasure").onclick = async e => {
      const btn = e.currentTarget;
      btn.disabled = true;
      try { await draw(true); } catch (err) { btn.disabled = false; toastWhenMeasured = false; toast(err.message, "error"); }
    };
    // Chart tooltip: follows the hovered (or focused) day.
    const chart = $("#stats .chart"), tip = $(".chart-tip", chart);
    const show = g => {
      if (!g) { tip.hidden = true; return; }
      const r = g.querySelector(".hit").getBoundingClientRect(), c = chart.getBoundingClientRect();
      tip.textContent = g.dataset.tip;
      tip.hidden = false;
      tip.style.left = `${Math.min(c.width - tip.offsetWidth - 4, Math.max(4, r.left - c.left + r.width / 2 - tip.offsetWidth / 2))}px`;
      $$(".col", chart).forEach(x => x.classList.toggle("hover", x === g));
    };
    chart.onmousemove = e => show(e.target.closest(".col"));
    chart.onmouseleave = () => { show(null); $$(".col", chart).forEach(x => x.classList.remove("hover")); };
    chart.onfocusin = e => show(e.target.closest(".col"));
    chart.addEventListener("touchstart", e => show(e.target.closest(".col")), { passive: true });

    if (measuring && token === routeToken) {
      measurePoll = setTimeout(() => {
        measurePoll = null;
        if (token === routeToken && !document.hidden) draw().catch(() => {});
      }, 3000);
      timers.push(measurePoll);
    }
  };
  view.innerHTML = `
    <div class="toolbar"><button class="tbtn" id="rf">${icon("refresh")}Refresh</button><div class="spacer"></div>
      ${settingsTabs("stats")}</div>
    <div class="page" id="stats"><div class="loading"><span class="spinner"></span></div></div>`;
  $("#rf").onclick = () => draw().catch(err => toast(err.message, "error"));
  await draw();
  every(60000, () => token === routeToken && !document.hidden && !measurePoll && draw().catch(() => {}));
}

// ================================================================== calendar

const CAL_KIND = {
  released: "Released",
  known: "Free on the site",
  estimate: "Estimate",
  late: "Late",
};
const CONF_LABEL = { high: "High confidence", medium: "Medium confidence", low: "Low confidence" };
const dayKey = d => `${d.getFullYear()}-${String(d.getMonth() + 1).padStart(2, "0")}-${String(d.getDate()).padStart(2, "0")}`;
const startOfDay = d => new Date(d.getFullYear(), d.getMonth(), d.getDate());
const addDays = (d, n) => new Date(d.getFullYear(), d.getMonth(), d.getDate() + n);
const mondayOf = d => addDays(startOfDay(d), -((d.getDay() + 6) % 7));
const fmtTime = d => d.toLocaleTimeString(undefined, { hour: "2-digit", minute: "2-digit" });

/** "Ch. 12", "Ch. 12–14", or "Ch. 3, 7 (2)" for a gap. */
function chLabel(numbers) {
  if (!numbers?.length) return "";
  if (numbers.length === 1) return `Ch. ${num(numbers[0])}`;
  const a = numbers[0], b = numbers[numbers.length - 1];
  return b - a === numbers.length - 1 ? `Ch. ${num(a)}–${num(b)}` : `Ch. ${num(a)}–${num(b)} (${numbers.length})`;
}

/** What a calendar entry looks like: CSS class, short text, longer explanation. */
function calEntry(e) {
  const at = parseDate(e.at);
  const ch = chLabel(e.numbers);
  if (e.kind === "released") {
    const want = e.numbers.length - (e.locked || 0) - (e.ignored || 0);
    const done = want > 0 && e.downloaded >= want;
    const cls = done ? "rel-done" : e.locked >= e.numbers.length ? "rel-locked" : !e.monitored ? "rel-off" : "rel-missing";
    const state = done ? "downloaded" : e.locked >= e.numbers.length ? "locked on the site" : `${e.downloaded} of ${want} downloaded`;
    return { cls, ch, tip: `${e.title} · ${ch} · out ${fmtDate(e.at, true)} · ${state}`, badge: done ? "Downloaded" : e.locked >= e.numbers.length ? "Locked" : e.monitored ? "Missing" : "Not monitored" };
  }
  if (e.kind === "known") {
    return { cls: "known", ch, time: fmtTime(at), badge: `Free at ${fmtTime(at)}`,
      tip: `${e.title} · ${ch} · free${e.source ? ` on ${sourceName(e.source)}` : ""} at ${fmtDate(e.at, true)} (known date)` };
  }
  if (e.kind === "late") {
    return { cls: `late conf-${e.confidence}`, ch, badge: `Late · ${Math.round(e.overdue_days)} d`,
      tip: `${e.title} · ${ch} · expected around ${fmtDate(e.at)}, ${Math.round(e.overdue_days)} days late` };
  }
  return { cls: `estimate conf-${e.confidence}`, ch: `~${ch}`, badge: e.due ? "Due" : CONF_LABEL[e.confidence],
    tip: `${e.title} · ${ch} · estimated around ${fmtDate(e.at)} from past releases (${CONF_LABEL[e.confidence].toLowerCase()})${e.due ? ", due now" : ""}` };
}

const confDots = c => `<span class="conf-dots conf-${c}" title="${esc(CONF_LABEL[c] || "")}" aria-label="${esc(CONF_LABEL[c] || "")}"><i></i><i></i><i></i></span>`;

function watchLabel(w) {
  if (w.status === "delayed") return ["warning", "Delayed"];
  if (w.hiatus_source === "indexer") return ["hiatus", "On hiatus"];
  return ["hiatus", "Probably on hiatus"];
}

function forecastText(fc) {
  if (!fc) return "";
  if (fc.next_kind === "known") return `Ch. ${num(fc.next_chapter)} · free ${fmtDate(fc.next_at, true)}${fc.next_source ? ` on ${esc(sourceName(fc.next_source))}` : ""}`;
  if (fc.status === "delayed") return `<span class="lvl-warning">Late</span> · Ch. ${num(fc.next_chapter)} expected ${ago(fc.expected_at)}`;
  if (fc.status === "hiatus") return `<span class="lvl-warning">${fc.hiatus_source === "indexer" ? "On hiatus" : "Probably on hiatus"}</span>`;
  if (fc.next_kind === "estimate") return `~Ch. ${num(fc.next_chapter)} · around ${fmtDate(fc.next_at)} ${confDots(fc.confidence)}`;
  if (fc.status === "ended") return "No more chapters expected";
  return `<span class="muted">Not enough releases to estimate</span>`;
}

const CAL_VIEWS = [["month", "grid", "Month"], ["week", "week", "Week"], ["day", "day", "Day"], ["agenda", "table", "Agenda"]];
let calAnchor = null; // the day the calendar shows (month view: its month; agenda: from this day)

async function calendarPage() {
  const hash = location.hash;
  await getSources();
  if (!ui.calView) ui.calView = innerWidth <= 720 ? "agenda" : "month";
  if (ui.calMonitored == null) ui.calMonitored = false;
  if (ui.calReleased == null) ui.calReleased = true;
  if (ui.calEstimates == null) ui.calEstimates = true;
  calAnchor = calAnchor || startOfDay(new Date());
  let selected = null; // selected day in the month view
  let data = null, showAllWatch = false;

  if (!CAL_VIEWS.some(([k]) => k === ui.calView)) ui.calView = "month";
  const range = () => {
    if (ui.calView === "agenda") return [addDays(calAnchor, -1), addDays(calAnchor, 35)];
    if (ui.calView === "week") return [mondayOf(calAnchor), addDays(mondayOf(calAnchor), 7)];
    if (ui.calView === "day") return [startOfDay(calAnchor), addDays(startOfDay(calAnchor), 1)];
    const first = new Date(calAnchor.getFullYear(), calAnchor.getMonth(), 1);
    const start = mondayOf(first);
    const last = new Date(calAnchor.getFullYear(), calAnchor.getMonth() + 1, 0);
    return [start, addDays(mondayOf(last), 7)];
  };
  const visible = e => (!ui.calMonitored || e.monitored) && (ui.calReleased || e.kind !== "released")
    && (ui.calEstimates || (e.kind !== "estimate" && e.kind !== "late"));
  const byDay = () => {
    const out = {};
    for (const e of data.entries.filter(visible)) (out[dayKey(parseDate(e.at))] ||= []).push(e);
    return out;
  };
  const title = () => {
    if (ui.calView === "month") return calAnchor.toLocaleDateString(undefined, { month: "long", year: "numeric" });
    if (ui.calView === "day") return calAnchor.toLocaleDateString(undefined, { weekday: "long", month: "long", day: "numeric", year: "numeric" });
    if (ui.calView === "week") {
      const a = mondayOf(calAnchor), b = addDays(a, 6);
      return `${a.toLocaleDateString(undefined, { month: "short", day: "numeric" })} – ${b.toLocaleDateString(undefined, { month: "short", day: "numeric", year: "numeric" })}`;
    }
    const [a, b] = range();
    return `${addDays(a, 1).toLocaleDateString(undefined, { month: "short", day: "numeric" })} – ${addDays(b, -1).toLocaleDateString(undefined, { month: "short", day: "numeric", year: "numeric" })}`;
  };
  const chip = e => {
    const v = calEntry(e);
    return `<a class="cal-ev ${v.cls}" href="#/series/${e.series_id}" title="${esc(v.tip)}"><span class="t">${esc(e.title)}</span><span class="c">${esc(v.ch)}${v.time ? ` · ${esc(v.time)}` : ""}</span></a>`;
  };
  const row = e => {
    const v = calEntry(e);
    const conf = e.kind === "estimate" || e.kind === "late" ? confDots(e.confidence) : "";
    return `<a class="cal-row ${v.cls}" href="#/series/${e.series_id}" title="${esc(v.tip)}">
      <span class="poster-cell">${seriesCover(e.series_id, 34)}</span>
      <span class="main"><span class="t">${esc(e.title)}</span><span class="c">${esc(v.ch)}${e.kind === "known" && e.source ? ` · ${esc(sourceName(e.source))}` : ""}</span></span>
      <span class="side"><span class="cal-badge ${v.cls}">${esc(v.badge)}</span>${conf}</span></a>`;
  };
  const dayName = d => {
    const t = startOfDay(new Date());
    const diff = Math.round((d - t) / 86400000);
    const base = d.toLocaleDateString(undefined, { weekday: "long", month: "short", day: "numeric" });
    return diff === 0 ? `Today · ${base}` : diff === 1 ? `Tomorrow · ${base}` : diff === -1 ? `Yesterday · ${base}` : base;
  };

  const renderMonth = days => {
    const [start, end] = range();
    const today = dayKey(new Date());
    const heads = [...Array(7)].map((_, i) => addDays(start, i).toLocaleDateString(undefined, { weekday: "short" }));
    let cells = "";
    for (let d = start; d < end; d = addDays(d, 1)) {
      const k = dayKey(d), list = days[k] || [];
      const other = d.getMonth() !== calAnchor.getMonth();
      const max = 4;
      cells += `<div class="cal-cell ${other ? "other" : ""} ${k === today ? "today" : ""} ${k === selected ? "sel" : ""}" data-day="${k}" role="gridcell" tabindex="0" aria-label="${esc(d.toLocaleDateString(undefined, { weekday: "long", month: "long", day: "numeric" }))}: ${list.length} entries">
        <div class="cal-date">${d.getDate()}</div>
        <div class="cal-evs">${list.slice(0, max).map(chip).join("")}${list.length > max ? `<button class="cal-more" data-day="${k}">+${list.length - max} more</button>` : ""}</div>
        <div class="cal-dots">${list.slice(0, 6).map(e => `<i class="${calEntry(e).cls}"></i>`).join("")}${list.length > 6 ? `<b>+${list.length - 6}</b>` : ""}</div>
      </div>`;
    }
    const sel = selected && days[selected];
    return `<div class="cal-month" role="grid" aria-label="${esc(title())}">${heads.map(h => `<div class="cal-head" role="columnheader">${esc(h)}</div>`).join("")}${cells}</div>
      ${selected ? `<div class="card cal-day"><div class="card-head"><h3>${esc(dayName(new Date(selected + "T00:00")))}</h3><span class="spacer" style="flex:1"></span><button class="btn small ghost" data-openday="${selected}">Open day</button><button class="btn small ghost" id="calClose" aria-label="Close">${icon("x")}</button></div>
        <div class="cal-list">${sel ? sel.map(row).join("") : `<p class="muted" style="padding:6px 18px">Nothing on this day.</p>`}</div></div>` : ""}`;
  };

  // Series that owe a chapter: shown on top of today's Day view.
  const lateNow = () => data.watch.filter(w => w.status === "delayed" && (!ui.calMonitored || w.monitored) && ui.calEstimates)
    .map(w => ({ series_id: w.series_id, title: w.title, monitored: w.monitored, kind: "late", at: w.expected_at,
      numbers: [w.next_chapter], confidence: w.confidence || "low", overdue_days: w.overdue_days || 0 }));

  const renderWeek = days => {
    const [start] = range();
    const today = dayKey(new Date());
    let cols = "";
    for (let i = 0; i < 7; i++) {
      const d = addDays(start, i), k = dayKey(d), list = days[k] || [];
      cols += `<section class="cal-wday ${k === today ? "today" : ""}" aria-label="${esc(dayName(d))}">
        <button class="cal-wday-head" data-openday="${k}" title="Open this day">
          <span class="wd">${esc(d.toLocaleDateString(undefined, { weekday: "short" }))}</span><span class="dn">${d.getDate()}</span>
          <span class="wn">${list.length ? `${list.length} ${list.length === 1 ? "entry" : "entries"}` : ""}</span></button>
        <div class="cal-wday-body">${list.length ? list.map(row).join("") : `<p class="cal-none">Nothing</p>`}</div></section>`;
    }
    return `<div class="cal-week">${cols}</div>`;
  };

  const renderDay = days => {
    const k = dayKey(calAnchor);
    const isToday = k === dayKey(new Date());
    const list = days[k] || [];
    const late = isToday ? lateNow().filter(l => !list.some(e => e.kind === "late" && e.series_id === l.series_id)) : [];
    const groups = [
      ["Late", late.concat(list.filter(e => e.kind === "late")), "late-group"],
      ["Known dates", list.filter(e => e.kind === "known"), ""],
      ["Came out", list.filter(e => e.kind === "released"), ""],
      ["Estimated", list.filter(e => e.kind === "estimate"), ""],
    ].filter(([, l]) => l.length);
    if (!groups.length) return emptyState("clock", isToday ? "Nothing today" : "Nothing on this day", "No releases, known dates or estimates.");
    const withTime = e => {
      const r = row(e);
      return e.kind === "known" || e.kind === "released"
        ? r.replace('<span class="side">', `<span class="side"><span class="small muted">${esc(fmtTime(parseDate(e.at)))}</span>`) : r;
    };
    return groups.map(([h, l, cls]) => `<div class="cal-group ${cls}"><h2 class="section">${h} <span class="count">${l.length}</span></h2>
      <div class="card cal-list">${l.map(withTime).join("")}</div></div>`).join("");
  };

  const renderAgenda = days => {
    const [start, end] = range();
    const today = startOfDay(new Date());
    const late = data.entries.filter(e => e.kind === "late" && visible(e));
    let out = "";
    if (late.length && calAnchor <= today) {
      out += `<div class="cal-group late-group"><h2 class="section">Late</h2><div class="card cal-list">${late.map(row).join("")}</div></div>`;
    }
    for (let d = addDays(start, 1); d < end; d = addDays(d, 1)) {
      const list = (days[dayKey(d)] || []).filter(e => e.kind !== "late");
      if (!list.length) continue;
      out += `<div class="cal-group"><h2 class="section">${esc(dayName(d))}</h2><div class="card cal-list">${list.map(row).join("")}</div></div>`;
    }
    return out || emptyState("clock", "Nothing in these weeks", "No releases, known dates or estimates. Series need a few dated chapters before ManhuaScraper can estimate the next one.");
  };

  const renderWatch = () => {
    const list = data.watch.filter(w => !ui.calMonitored || w.monitored);
    if (!list.length) return "";
    const shown = showAllWatch ? list : list.slice(0, 8);
    return `<div class="card watch"><div class="card-head"><h3>Delayed and on hiatus</h3><span class="muted small">${list.length} series</span></div>
      <table class="list"><tbody>${shown.map(w => {
        const [cls, label] = watchLabel(w);
        const last = `${w.last_chapter != null ? `Ch. ${num(w.last_chapter)} · ` : ""}${w.last_release_at ? ago(w.last_release_at) : "no dates"}`;
        return `<tr><td><a class="poster-cell" href="#/series/${w.series_id}">${seriesCover(w.series_id, 34)}<span class="watch-main">${esc(w.title)}
            <span class="show-sm watch-sub"><span class="pill ${cls}">${label}</span> <span class="small muted">${esc(last)}</span></span>
            <span class="small muted show-sm watch-note">${esc(w.note || "")}</span></span></a></td>
          <td class="nowrap hide-sm"><span class="pill ${cls}" title="${esc(w.hiatus_source === "indexer" ? "Your metadata source lists this series as on hiatus" : w.status === "delayed" ? "Later than usual" : "Much later than usual")}">${label}</span></td>
          <td class="hide-sm muted small">${esc(w.note || (w.hiatus_source === "indexer" ? "Listed as on hiatus" : ""))}</td>
          <td class="act muted small nowrap hide-sm" title="${esc(fmtDate(w.last_release_at, true))}">${esc(last)}</td></tr>`;
      }).join("")}</tbody></table>
      ${list.length > shown.length ? `<div class="card-body"><button class="link-btn" id="watchAll">Show all ${list.length}</button></div>` : ""}</div>`;
  };

  const render = () => {
    if (!data) return;
    const days = byDay();
    const c = data.counts || {};
    const summary = [["on_schedule", "on schedule"], ["delayed", "delayed"], ["hiatus", "on hiatus"], ["unknown", "not enough history"], ["ended", "finished"]]
      .filter(([k]) => c[k]).map(([k, l]) => `<span class="sum-${k}">${fmtNum(c[k])} ${l}</span>`).join(" · ");
    $("#calTitle").textContent = title();
    $("#cal").innerHTML = `
      <div class="cal-legend legend small">
        <span><i class="rel-done"></i>Downloaded</span><span><i class="rel-missing"></i>Out, not downloaded</span>
        <span><i class="known"></i>Known date</span><span><i class="estimate"></i>Estimate</span><span><i class="late"></i>Late</span>
        <span class="spacer"></span><span class="muted cal-summary">${summary}</span>
      </div>
      ${({ month: renderMonth, week: renderWeek, day: renderDay, agenda: renderAgenda })[ui.calView](days)}
      ${renderWatch()}`;
  };

  const load = async () => {
    const [a, b] = range();
    const d = await api(`/calendar?start=${encodeURIComponent(a.toISOString())}&end=${encodeURIComponent(b.toISOString())}`);
    if (location.hash !== hash) return;
    data = d;
    render();
  };

  const optItem = (key, label) => `<button data-opt="${key}"><span class="check">${ui[key] ? icon("check") : ""}</span>${label}</button>`;
  view.innerHTML = `
    <div class="toolbar">
      <button class="tbtn" id="calPrev" aria-label="Previous">${icon("chevron", "flip")}Previous</button>
      <button class="tbtn" id="calToday">${icon("clock")}Today</button>
      <button class="tbtn" id="calNext" aria-label="Next">${icon("chevron")}Next</button>
      <div class="spacer"></div>
      <div class="seg" role="group" aria-label="View">
        ${CAL_VIEWS.map(([k, ic, l]) =>
          `<button data-calview="${k}" class="${ui.calView === k ? "on" : ""}" aria-pressed="${ui.calView === k}" title="${l}" aria-label="${l}">${icon(ic)}<span class="hide-sm">${l}</span></button>`).join("")}
      </div>
      <div class="sep"></div>
      <details class="menu" id="calOpts"><summary class="tbtn">${icon("filter")}Options</summary>
        <div class="menu-pop"><div class="label">Show</div>
          ${optItem("calMonitored", "Monitored series only")}${optItem("calReleased", "Chapters that came out")}${optItem("calEstimates", "Estimates")}
        </div></details>
      <button class="tbtn" id="calIcal">${icon("calendar")}iCal</button>
    </div>
    <div class="page">
      <div class="page-head"><h1 id="calTitle"></h1>
        <span class="muted small">Estimates come from each series' past releases. Known dates come from the sites (early access ending).</span></div>
      <div id="cal"><div class="loading"><span class="spinner"></span></div></div>
    </div>`;

  const move = dir => {
    const step = { week: 7, day: 1, agenda: 35 }[ui.calView];
    calAnchor = ui.calView === "month" ? new Date(calAnchor.getFullYear(), calAnchor.getMonth() + dir, 1) : addDays(calAnchor, step * dir);
    selected = null;
    load();
  };
  $("#calPrev").onclick = () => move(-1);
  $("#calNext").onclick = () => move(1);
  $("#calToday").onclick = () => { calAnchor = startOfDay(new Date()); selected = ui.calView === "month" ? dayKey(calAnchor) : null; load(); };
  const setView = (v, anchor) => {
    const [a, b] = range();
    ui.calView = v; saveUi();
    $$("[data-calview]").forEach(x => { const on = x.dataset.calview === v; x.classList.toggle("on", on); x.setAttribute("aria-pressed", String(on)); });
    const today = startOfDay(new Date());
    // Keep today when it is on screen, else the day the old view was showing.
    if (anchor) calAnchor = anchor;
    else if (today >= a && today < b) calAnchor = today;
    selected = null;
    window.scrollTo(0, 0);
    return load();
  };
  view.onclick = e => {
    const v = e.target.closest("[data-calview]");
    if (v) return setView(v.dataset.calview);
    const od = e.target.closest("[data-openday]");
    if (od) return setView("day", new Date(od.dataset.openday + "T00:00"));
    const o = e.target.closest("[data-opt]");
    if (o) {
      ui[o.dataset.opt] = !ui[o.dataset.opt]; saveUi();
      o.querySelector(".check").innerHTML = ui[o.dataset.opt] ? icon("check") : "";
      return render();
    }
    if (e.target.closest("#watchAll")) { showAllWatch = true; return render(); }
    if (e.target.closest("#calClose")) { selected = null; return render(); }
    if (e.target.closest("a")) return;
    const cell = e.target.closest("[data-day]");
    if (cell) {
      selected = selected === cell.dataset.day ? null : cell.dataset.day;
      render();
      if (selected) $(".cal-day")?.scrollIntoView({ block: "nearest", behavior: "smooth" });
    }
  };
  view.onkeydown = e => {
    const cell = e.target.closest?.(".cal-cell");
    if (cell && (e.key === "Enter" || e.key === " ")) { e.preventDefault(); cell.click(); }
  };
  $("#calIcal").onclick = () => icalDialog();
  await load();
  every(5 * 60000, () => location.hash === hash && load());
}

async function icalDialog() {
  let key = "";
  try { const a = await getAuth(); key = a.enabled ? a.api_key : ""; } catch { /* shown without a key */ }
  const base = `${location.origin}/api/calendar.ics${key ? `?apikey=${encodeURIComponent(key)}` : ""}`;
  modal({
    title: "Subscribe in your calendar app",
    body: `<p style="margin-top:0">Add this address as a calendar subscription (Apple Calendar: File › New Calendar Subscription; Google Calendar: Other calendars › From URL). Known dates are timed events; estimates are all-day events marked “estimate”.</p>
      <div class="add-form compact"><input class="input" id="icalUrl" readonly value="${esc(base)}"><button class="btn primary" id="icalCopy">Copy</button></div>
      <label class="small" style="display:flex;gap:8px;align-items:center;margin-top:12px"><input type="checkbox" id="icalUnmon"> Include series that are not monitored</label>
      <p class="small muted">Your calendar app has to reach ManhuaScraper at this address, so this works on your home network (or over a VPN).
        The address includes your API key; anyone who has it can read the feed. Settings › Security can make a new key.</p>`,
    onMount: bg => {
      const url = $("#icalUrl", bg);
      $("#icalUnmon", bg).onchange = e => { url.value = e.target.checked ? `${base}${key ? "&" : "?"}unmonitored=true` : base; };
      $("#icalCopy", bg).onclick = async () => {
        try { await navigator.clipboard.writeText(url.value); toast("Calendar address copied", "success"); }
        catch { url.select(); document.execCommand("copy"); toast("Calendar address copied", "success"); }
      };
    },
  });
}

// ================================================================== chrome: sidebar, search, status

// Keep every spinner on one shared clock. A spinner that is drawn again (the queue redraws every few
// seconds) then carries on where it was instead of jumping back to the start, and all spinners on a
// page turn together.
if (document.getAnimations) {
  let spinSync = 0;
  const syncSpinners = () => {
    spinSync = 0;
    document.getAnimations().forEach(a => { if (a.animationName === "spin" && a.startTime !== 0) a.startTime = 0; });
  };
  new MutationObserver(() => { spinSync ||= requestAnimationFrame(syncSpinners); })
    .observe(document.body, { childList: true, subtree: true, attributes: true, attributeFilter: ["class"] });
}

function closeSidebar() {
  $("#sidebar").classList.remove("open");
  $("#scrim").hidden = true;
  $("#menuToggle").setAttribute("aria-expanded", "false");
}
$("#menuToggle").onclick = () => {
  const open = !$("#sidebar").classList.contains("open");
  $("#sidebar").classList.toggle("open", open);
  $("#scrim").hidden = !open;
  $("#menuToggle").setAttribute("aria-expanded", String(open));
};
$("#scrim").onclick = closeSidebar;
$("#themeToggle").onclick = () => {
  ui.theme = document.documentElement.dataset.theme === "dark" ? "light" : "dark";
  saveUi();
  applyTheme();
  if (location.hash === "#/settings") settingsPage();
};
// 18+ quick toggle: shows or hides 18+ series and sites everywhere (the "Show 18+ content" setting).
let showAdult = null;
let adultButtonShown = null;  // the "18+ button in the header" setting; null until the first status
function setAdultButtonShown(shown) {
  adultButtonShown = shown;
  $("#adultToggle").hidden = !shown || showAdult === null;
}
function setAdultButton(on) {
  showAdult = on;
  const b = $("#adultToggle");
  b.hidden = adultButtonShown === false;
  b.classList.toggle("on", on);
  b.setAttribute("aria-pressed", String(on));
  b.title = on ? "18+ content is shown. Click to hide it." : "18+ content is hidden. Click to show it.";
  b.setAttribute("aria-label", b.title);
}
/** Forget everything fetched while the old setting applied. */
function adultChanged(on) {
  setAdultButton(on);
  libraryCache = { at: 0, list: [], etag: "", rich: false };
  libraryLoading = null;
  libraryEpoch++;
  sourcesCache = null;
  addState.results = null;
}
async function toggleAdultContent() {
  if (showAdult === null) return;  // not known yet: the first status answer says
  const on = !showAdult;
  try {
    await api("/settings", { method: "PUT", body: { show_adult: on } });
    adultChanged(on);
    toast(on ? "18+ content shown" : "18+ content hidden", "success");
    route();
  } catch (e) { toast(e.message, "error"); }
}
$("#adultToggle").onclick = toggleAdultContent;
// Three quick taps (or clicks) on the logo: the same switch, for when the button is hidden from the header.
// The first tap still goes to the library as usual; taps are counted by time, since touch screens don't count them.
let logoTaps = [];
$(".logo").addEventListener("click", () => {
  const now = Date.now();
  logoTaps = [...logoTaps.filter(t => now - t < 700), now];
  if (logoTaps.length >= 3) { logoTaps = []; toggleAdultContent(); }
});
matchMedia("(prefers-color-scheme: dark)").addEventListener?.("change", () => ui.theme === "auto" && applyTheme());

// Header search: jumps to a series in the library, and filters the library page while typing.
const searchInput = $("#searchInput");
const searchBox = $("#searchResults");
let searchIdx = 0;
function closeSearch() { searchBox.hidden = true; searchInput.setAttribute("aria-expanded", "false"); }
async function updateSearch() {
  const q = searchInput.value.trim().toLowerCase();
  if (stillOn("#/") && libFilterHook) libFilterHook(q);
  if (!q) return closeSearch();
  const lib = await getLibrary();
  // The box may have changed (or been cleared) while the library loaded: the newer call draws the results.
  if (searchInput.value.trim().toLowerCase() !== q) return;
  const hits = lib.filter(s => s.title.toLowerCase().includes(q) || (s.library_title || "").toLowerCase().includes(q) || (s.alt_titles || []).some(a => a.toLowerCase().includes(q))).slice(0, 8);
  searchIdx = 0;
  searchBox.innerHTML = hits.length
    ? hits.map((s, i) => `<a href="#/series/${s.id}" role="option" class="${i === 0 ? "active" : ""}">${seriesCover(s.id, 34)}<span style="min-width:0"><span class="ellipsis" style="display:block;font-weight:600">${esc(s.title)}</span><span class="muted small">${esc(sitesLabel(s))} · ${s.downloaded_count}/${s.chapter_count} chapters</span></span></a>`).join("")
    : `<div class="empty-row">Not in your library. <a href="#/add" id="searchAdd">Search the sites for “${esc(searchInput.value.trim())}”</a></div>`;
  searchBox.hidden = false;
  searchInput.setAttribute("aria-expanded", "true");
  const add = $("#searchAdd");
  if (add) add.onclick = () => { addState.q = searchInput.value.trim(); addState.results = null; setTimeout(runSearch, 50); searchInput.value = ""; };
}
searchInput.addEventListener("input", updateSearch);
searchInput.addEventListener("focus", () => searchInput.value && updateSearch());
searchInput.addEventListener("keydown", e => {
  const items = $$("a[role=option]", searchBox);
  if (e.key === "ArrowDown" || e.key === "ArrowUp") {
    e.preventDefault();
    if (!items.length) return;
    searchIdx = (searchIdx + (e.key === "ArrowDown" ? 1 : -1) + items.length) % items.length;
    items.forEach((a, i) => a.classList.toggle("active", i === searchIdx));
  } else if (e.key === "Enter") {
    e.preventDefault();
    if (items[searchIdx]) { location.hash = items[searchIdx].getAttribute("href"); searchInput.value = ""; searchInput.blur(); }
  } else if (e.key === "Escape") { searchInput.value = ""; updateSearch(); searchInput.blur(); }
});
document.addEventListener("click", e => {
  if (!e.target.closest("#search")) closeSearch();
  if (e.target.closest("#searchResults a")) { searchInput.value = ""; }
  // Close an open toolbar menu when clicking elsewhere or picking an item.
  $$("details.menu[open]").forEach(d => { if (!d.contains(e.target) || e.target.closest(".menu-pop button")) d.open = false; });
});
document.addEventListener("keydown", e => {
  if (e.key === "/" && !/INPUT|TEXTAREA|SELECT/.test(document.activeElement.tagName)) { e.preventDefault(); searchInput.focus(); }
});

async function pollStatus() {
  if (document.hidden) return;  // nobody is looking: the next look starts it again (see below)
  try {
    // The badges come with the status (its "queue" counts): the header used to fetch the whole queue for them,
    // 500 chapters every 3 seconds on every page.
    const st = await api("/status");
    const q = st.queue || { total: 0, failed: 0 };
    for (const b of [$("#queueBadge"), $("#queueBadgeTab")]) { b.hidden = !q.total; b.textContent = q.total > 99 ? "99+" : q.total; }
    const fb = $("#failedBadge");
    fb.hidden = !q.failed; fb.textContent = q.failed > 99 ? "99+" : q.failed;
    const d = st.downloading;
    const n = (st.downloads || []).length;
    const chip = $("#activityChip");
    chip.hidden = !d;
    if (d) {
      const pct = d.total ? Math.round((100 * d.done) / d.total) : 0;
      chip.innerHTML = `${icon("download")}<span class="ellipsis">${n > 1 ? `${n} downloading · ` : ""}${esc(d.series_title)} · ${esc(d.chapter_name)}</span><span class="mini"><span style="width:${pct}%"></span></span>`;
      chip.title = n > 1 ? `${n} chapters downloading` : `${d.done} of ${d.total || "?"} pages`;
    }
    if (typeof st.show_adult === "boolean" && st.show_adult !== showAdult) {
      // The first answer only says how the button looks: what is loaded already was loaded with this setting.
      if (showAdult === null) setAdultButton(st.show_adult);
      else { adultChanged(st.show_adult); route(); }  // switched in another browser
    }
    if (typeof st.adult_button === "boolean" && st.adult_button !== adultButtonShown) setAdultButtonShown(st.adult_button);
    $("#sidebarFoot").textContent = `v${st.version}${st.next_check ? ` · next check ${ago(st.next_check)}` : ""}`;
  } catch { /* server restarting */ }
}

hydrateIcons();
$("#menuToggle").innerHTML = icon("menu");
$(".search-ico").innerHTML = icon("search");
applyTheme();
$("#logoutBtn").innerHTML = icon("logout");
// The log-out button only makes sense with a password session (not with logins off).
fetch("/api/auth/status").then(r => r.json()).then(st => { $("#logoutBtn").hidden = !st.username; }).catch(() => {});
setInterval(pollStatus, 3000);
document.addEventListener("visibilitychange", pollStatus);
pollStatus();
route();
