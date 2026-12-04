/* ManhuaScraper web UI: a small hash-routed single page app, no build step. */
"use strict";

// ------------------------------------------------------------------ helpers

const $ = (sel, root = document) => root.querySelector(sel);
const view = $("#view");

function esc(s) {
  return String(s ?? "").replace(/[&<>"']/g, c => ({ "&": "&amp;", "<": "&lt;", ">": "&gt;", '"': "&quot;", "'": "&#39;" }[c]));
}

async function api(path, opts = {}) {
  const init = { ...opts, headers: { "Content-Type": "application/json", ...(opts.headers || {}) } };
  if (init.body && typeof init.body !== "string") init.body = JSON.stringify(init.body);
  const res = await fetch("/api" + path, init);
  if (res.status === 204) return null;
  const data = await res.json().catch(() => null);
  if (!res.ok) throw new Error((data && data.detail) || `HTTP ${res.status}`);
  return data;
}

function toast(msg, kind = "info") {
  const el = document.createElement("div");
  el.className = `toast ${kind}`;
  el.textContent = msg;
  $("#toasts").appendChild(el);
  setTimeout(() => el.remove(), kind === "error" ? 8000 : 4000);
}

function fmtDate(v, withTime = false) {
  if (!v) return "";
  const d = new Date(v.endsWith && !/[zZ]|[+-]\d\d:?\d\d$/.test(v) ? v + "Z" : v);
  return withTime ? d.toLocaleString() : d.toLocaleDateString();
}

function ago(v) {
  if (!v) return "never";
  const d = new Date(/[zZ]|[+-]\d\d:?\d\d$/.test(v) ? v : v + "Z");
  const s = (Date.now() - d) / 1000;
  const abs = Math.abs(s);
  const fmt = abs < 60 ? `${Math.round(abs)}s` : abs < 3600 ? `${Math.round(abs / 60)} min` : abs < 86400 ? `${Math.round(abs / 3600)} h` : `${Math.round(abs / 86400)} d`;
  return s >= 0 ? `${fmt} ago` : `in ${fmt}`;
}

const num = n => (Number.isInteger(n) ? String(n) : String(+n.toFixed(2)));

function modal(html, onMount) {
  const bg = document.createElement("div");
  bg.className = "modal-bg";
  bg.innerHTML = `<div class="modal">${html}</div>`;
  bg.addEventListener("click", e => { if (e.target === bg) bg.remove(); });
  document.body.appendChild(bg);
  onMount && onMount(bg, () => bg.remove());
  return bg;
}

let sourcesCache = null;
async function getSources() {
  if (!sourcesCache) sourcesCache = await api("/sources");
  return sourcesCache;
}
const sourceName = key => (sourcesCache || []).find(s => s.key === key)?.name || key;

// ------------------------------------------------------------------ router

let timer = null;
function every(ms, fn) { clearInterval(timer); timer = setInterval(fn, ms); }

const routes = [
  [/^\/?$/, seriesIndex, "series"],
  [/^\/add$/, addSeries, "add"],
  [/^\/series\/(\d+)$/, seriesDetail, "series"],
  [/^\/activity$/, activity, "activity"],
  [/^\/history$/, history, "history"],
  [/^\/settings$/, settings, "settings"],
];

async function route() {
  clearInterval(timer);
  const path = location.hash.replace(/^#/, "") || "/";
  const [pathname, query] = path.split("?");
  for (const [re, fn, nav] of routes) {
    const m = pathname.match(re);
    if (m) {
      document.querySelectorAll(".sidebar a").forEach(a => a.classList.toggle("active", a.dataset.nav === nav));
      $("#sidebar").classList.remove("open");
      view.innerHTML = `<div class="content"><span class="spinner"></span></div>`;
      try {
        await fn(...m.slice(1), new URLSearchParams(query || ""));
      } catch (e) {
        view.innerHTML = `<div class="empty"><h2>Something went wrong</h2><p>${esc(e.message)}</p></div>`;
      }
      window.scrollTo(0, 0);
      return;
    }
  }
  view.innerHTML = `<div class="empty"><h2>Page not found</h2></div>`;
}
window.addEventListener("hashchange", route);

// ------------------------------------------------------------------ series index

const indexState = { filter: "", sort: "title", hideUnmonitored: false };

async function seriesIndex() {
  await getSources();
  const series = await api("/series");
  const render = () => {
    let list = series.filter(s => !indexState.filter || s.title.toLowerCase().includes(indexState.filter.toLowerCase()) || (s.alt_titles || []).some(a => a.toLowerCase().includes(indexState.filter.toLowerCase())));
    if (indexState.hideUnmonitored) list = list.filter(s => s.monitored);
    const sorters = {
      title: (a, b) => a.title.localeCompare(b.title),
      added: (a, b) => (b.added_at || "").localeCompare(a.added_at || ""),
      updated: (a, b) => (b.latest_chapter_at || "").localeCompare(a.latest_chapter_at || ""),
      missing: (a, b) => (b.chapter_count - b.downloaded_count) - (a.chapter_count - a.downloaded_count),
    };
    list.sort(sorters[indexState.sort]);
    const grid = list.length ? `<div class="posters">${list.map(posterCard).join("")}</div>` :
      series.length ? `<div class="empty"><h2>No series match</h2></div>` :
      `<div class="empty"><h2>Your library is empty</h2><p>Add a series to start indexing and downloading chapters.</p><a class="btn primary" href="#/add">＋ Add New Series</a></div>`;
    $("#grid").innerHTML = grid;
    $("#count").textContent = `${list.length} series`;
  };
  view.innerHTML = `
    <div class="toolbar">
      <button class="tbtn" id="checkAll"><span class="i">⟳</span>Check All</button>
      <a class="tbtn" href="#/add"><span class="i">＋</span>Add New</a>
      <div class="spacer"></div>
      <span class="muted small" id="count"></span>
      <button class="tbtn ${indexState.hideUnmonitored ? "on" : ""}" id="hideUnmon"><span class="i">◉</span>Monitored only</button>
      <select id="sort" style="margin-left:8px">
        <option value="title">Sort: Title</option>
        <option value="updated">Sort: Latest chapter</option>
        <option value="added">Sort: Date added</option>
        <option value="missing">Sort: Most missing</option>
      </select>
    </div>
    <div class="content"><div id="grid"></div></div>`;
  $("#sort").value = indexState.sort;
  $("#sort").onchange = e => { indexState.sort = e.target.value; render(); };
  $("#hideUnmon").onclick = e => { indexState.hideUnmonitored = !indexState.hideUnmonitored; e.currentTarget.classList.toggle("on"); render(); };
  $("#checkAll").onclick = async () => { await api("/system/check-now", { method: "POST" }); toast("Checking all monitored series for new chapters"); };
  $("#topSearchInput").oninput = e => { indexState.filter = e.target.value; render(); };
  $("#topSearchInput").value = indexState.filter;
  render();
}

function posterCard(s) {
  const pct = s.chapter_count ? Math.round((100 * s.downloaded_count) / Math.max(1, s.chapter_count - s.locked_count)) : 0;
  const barCls = s.failed_count ? "failed" : pct < 100 ? "partial" : "";
  const flag = !s.monitored ? "unmon" : s.status === "completed" && pct >= 100 ? "done" : "";
  return `
    <a class="poster" href="#/series/${s.id}" title="${esc(s.title)}">
      <div class="img" style="background-image:url('${s.cover}')"><span class="flag ${flag}"></span></div>
      <div class="bar ${barCls}"><span style="width:${Math.min(100, pct)}%"></span></div>
      <div class="meta">
        <div class="t">${esc(s.title)}</div>
        <div class="s"><span>${s.downloaded_count} / ${s.chapter_count - s.locked_count} ch</span><span>${esc(sourceName(s.source))}</span></div>
      </div>
    </a>`;
}

// ------------------------------------------------------------------ add series

const addState = { source: null, q: "", results: null };

async function addSeries(_, params) {
  const sources = await getSources();
  addState.source = addState.source || sources[0]?.key;
  view.innerHTML = `
    <div class="content">
      <form class="add-form" id="addForm">
        <select id="addSource">${sources.map(s => `<option value="${s.key}">${esc(s.name)}</option>`).join("")}</select>
        <input type="search" id="addQuery" placeholder="Search for a series, or paste a link from the site" autofocus>
        <button class="btn primary">Search</button>
      </form>
      <div id="addResults" class="results"></div>
    </div>`;
  $("#addSource").value = addState.source;
  $("#addQuery").value = addState.q;
  $("#addSource").onchange = e => { addState.source = e.target.value; };
  $("#addForm").onsubmit = async e => {
    e.preventDefault();
    addState.q = $("#addQuery").value.trim();
    await runSearch();
  };
  if (addState.results) renderResults();
}

async function runSearch() {
  const box = $("#addResults");
  box.innerHTML = `<div class="muted"><span class="spinner"></span> Searching ${esc(sourceName(addState.source))}…</div>`;
  try {
    addState.results = await api(`/search?source=${encodeURIComponent(addState.source)}&q=${encodeURIComponent(addState.q)}`);
  } catch (e) {
    box.innerHTML = `<div class="empty"><h2>Search failed</h2><p>${esc(e.message)}</p></div>`;
    return;
  }
  renderResults();
}

function renderResults() {
  const box = $("#addResults");
  if (!addState.results.length) { box.innerHTML = `<div class="empty"><h2>No results</h2></div>`; return; }
  box.innerHTML = addState.results.map((r, i) => `
    <div class="result">
      <div class="c" style="background-image:url('${esc(r.cover_url || "")}')"></div>
      <div class="info">
        <div class="t">${esc(r.title)}</div>
        <div class="muted small"><span class="pill source">${esc(sourceName(r.source))}</span> ${r.url ? `<a href="${esc(r.url)}" target="_blank" rel="noopener">${esc(r.url)}</a>` : esc(r.series_id)}</div>
      </div>
      <div class="actions">
        ${r.library_id ? `<a class="btn" href="#/series/${r.library_id}">✓ In library</a>` : `<button class="btn primary" data-add="${i}">＋ Add</button>`}
      </div>
    </div>`).join("");
  box.querySelectorAll("[data-add]").forEach(b => b.onclick = () => addDialog(addState.results[+b.dataset.add]));
}

function addDialog(r) {
  modal(`
    <h3>Add ${esc(r.title)}</h3>
    <label class="field"><span>Monitor</span>
      <select id="mMonitor">
        <option value="all">All chapters: download everything, then new ones</option>
        <option value="future">Future chapters: only download new releases</option>
        <option value="none">None: index only, download nothing</option>
      </select>
    </label>
    <div class="row"><button class="btn" data-close>Cancel</button><button class="btn primary" id="mAdd">Add Series</button></div>`,
    (bg, close) => {
      bg.querySelector("[data-close]").onclick = close;
      bg.querySelector("#mAdd").onclick = async e => {
        e.target.disabled = true;
        e.target.innerHTML = `<span class="spinner"></span> Indexing…`;
        try {
          const { id } = await api("/series", { method: "POST", body: { source: r.source, series_id: r.series_id, monitor: bg.querySelector("#mMonitor").value } });
          close();
          toast(`Added ${r.title}`, "success");
          location.hash = `#/series/${id}`;
        } catch (err) {
          toast(err.message, "error");
          e.target.disabled = false;
          e.target.textContent = "Add Series";
        }
      };
    });
}

// ------------------------------------------------------------------ series detail

async function seriesDetail(id) {
  await getSources();
  const s = await api(`/series/${id}`);
  const counts = s.chapters.reduce((a, c) => ((a[c.state] = (a[c.state] || 0) + 1), a), {});
  const downloadable = s.chapters.filter(c => !c.locked).length;
  view.innerHTML = `
    <div class="toolbar">
      <button class="tbtn" id="refresh"><span class="i">⟳</span>Refresh</button>
      <button class="tbtn" id="dlMissing"><span class="i">⇣</span>Download Missing</button>
      <button class="tbtn" id="queueSel" disabled><span class="i">☑</span>Download Selected</button>
      <div class="spacer"></div>
      ${s.url ? `<a class="tbtn" href="${esc(s.url)}" target="_blank" rel="noopener"><span class="i">↗</span>Open on site</a>` : ""}
      <button class="tbtn" id="del"><span class="i">🗑</span>Delete</button>
    </div>
    <div class="hero">
      <div class="backdrop" style="background-image:url('${s.cover}')"></div>
      <div class="inner">
        <div class="cover" style="background-image:url('${s.cover}')"></div>
        <div>
          <h1><button class="monitor-toggle ${s.monitored ? "on" : ""}" id="mon" title="${s.monitored ? "Monitored: new chapters download automatically" : "Not monitored"}">${s.monitored ? "◉" : "○"}</button>${esc(s.title)}</h1>
          <div class="facts">
            <span><span class="pill ${s.status}">${s.status}</span></span>
            <span><span class="pill source">${esc(sourceName(s.source))}</span></span>
            ${s.authors.length ? `<span><b>Author</b>${esc(s.authors.join(", "))}</span>` : ""}
            ${s.artists.length ? `<span><b>Artist</b>${esc(s.artists.join(", "))}</span>` : ""}
            <span><b>Chapters</b>${counts.downloaded || 0} / ${downloadable} downloaded</span>
            ${counts.skipped ? `<span><b>Locked</b>${counts.skipped}</span>` : ""}
            <span><b>Checked</b>${ago(s.last_checked_at)}</span>
            <span><b>Folder</b>${esc(s.folder || "")}</span>
          </div>
          ${s.description ? `<div class="desc">${esc(s.description)}</div>` : ""}
          ${s.genres.length ? `<div class="tags">${s.genres.map(g => `<span>${esc(g)}</span>`).join("")}</div>` : ""}
        </div>
      </div>
    </div>
    <div class="content">
      <table class="list" id="chapters">
        <thead><tr>
          <th style="width:28px"><input type="checkbox" id="selAll"></th>
          <th>#</th><th>Title</th><th>Released</th><th>Status</th><th></th>
        </tr></thead>
        <tbody>${s.chapters.map(chapterRow).join("") || `<tr><td colspan="6" class="muted">No chapters found.</td></tr>`}</tbody>
      </table>
    </div>`;

  const selected = () => [...view.querySelectorAll("tbody input[type=checkbox]:checked")].map(c => +c.value);
  const updateSel = () => { $("#queueSel").disabled = !selected().length; };
  view.querySelectorAll("tbody input[type=checkbox]").forEach(c => c.onchange = updateSel);
  $("#selAll").onchange = e => { view.querySelectorAll("tbody input[type=checkbox]:not(:disabled)").forEach(c => (c.checked = e.target.checked)); updateSel(); };
  $("#queueSel").onclick = async () => {
    const r = await api("/chapters/queue", { method: "POST", body: { ids: selected(), queue: true } });
    toast(`Queued ${r.changed} chapter(s)`, "success");
    seriesDetail(id);
  };
  view.querySelectorAll("[data-q]").forEach(b => b.onclick = async () => {
    const queue = b.dataset.q === "1";
    await api("/chapters/queue", { method: "POST", body: { ids: [+b.dataset.id], queue } });
    seriesDetail(id);
  });
  $("#mon").onclick = async () => { await api(`/series/${id}`, { method: "PATCH", body: { monitored: !s.monitored } }); seriesDetail(id); };
  $("#refresh").onclick = async e => {
    e.currentTarget.disabled = true;
    try {
      const r = await api(`/series/${id}/refresh`, { method: "POST" });
      toast(r.new_chapters ? `${r.new_chapters} new chapter(s) found` : "No new chapters", "success");
    } catch (err) { toast(err.message, "error"); }
    seriesDetail(id);
  };
  $("#dlMissing").onclick = async () => {
    const r = await api(`/series/${id}/download-missing`, { method: "POST" });
    toast(`Queued ${r.queued} chapter(s)`, "success");
    seriesDetail(id);
  };
  $("#del").onclick = () => modal(`
    <h3>Delete ${esc(s.title)}?</h3>
    <p>This removes the series from the library.</p>
    <label><input type="checkbox" id="delFiles"> Also delete downloaded files (${esc(s.folder || "")})</label>
    <div class="row"><button class="btn" data-close>Cancel</button><button class="btn danger" id="doDel">Delete</button></div>`,
    (bg, close) => {
      bg.querySelector("[data-close]").onclick = close;
      bg.querySelector("#doDel").onclick = async () => {
        await api(`/series/${id}?delete_files=${bg.querySelector("#delFiles").checked}`, { method: "DELETE" });
        close();
        toast(`Deleted ${s.title}`);
        location.hash = "#/";
      };
    });

  // Live-update while chapters are queued or downloading.
  if (counts.queued || counts.downloading) every(4000, async () => {
    if (location.hash !== `#/series/${id}`) return;
    const fresh = await api(`/series/${id}`);
    const tbody = $("#chapters tbody");
    if (tbody && fresh.chapters.some((c, i) => c.state !== s.chapters[i]?.state)) seriesDetail(id);
  });
}

function chapterRow(c) {
  const label = c.locked && c.state === "skipped" ? "locked" : c.state;
  const action = c.state === "queued"
    ? `<button class="btn small" data-q="0" data-id="${c.id}" title="Remove from queue">✕</button>`
    : c.state === "downloading" ? `<span class="spinner"></span>`
    : c.locked ? ""
    : `<button class="btn small" data-q="1" data-id="${c.id}" title="${c.state === "downloaded" ? "Download again" : "Download"}">⇣</button>`;
  return `<tr>
    <td><input type="checkbox" value="${c.id}" ${c.locked ? "disabled" : ""}></td>
    <td class="num">${num(c.number)}</td>
    <td>${c.url ? `<a href="${esc(c.url)}" target="_blank" rel="noopener">${esc(c.title || "Chapter " + num(c.number))}</a>` : esc(c.title || "")}
        ${c.error ? `<div class="small lvl-error" title="${esc(c.error)}">${esc(c.error.slice(0, 140))}</div>` : ""}
        ${c.file_path ? `<div class="small muted">${esc(c.file_path)}${c.page_count ? ` · ${c.page_count} pages` : ""}</div>` : ""}</td>
    <td class="muted">${fmtDate(c.published_at)}</td>
    <td><span class="pill ${c.state}">${label}</span></td>
    <td class="act">${action}</td>
  </tr>`;
}

// ------------------------------------------------------------------ activity

async function activity() {
  const draw = async () => {
    const q = await api("/queue");
    const cur = q.current;
    const pct = cur && cur.total ? Math.round((100 * cur.done) / cur.total) : 0;
    $("#act").innerHTML = `
      <h3>Downloading</h3>
      ${cur ? `<table class="list"><tr><td><a href="#/series/${q.items.find(i => i.id === cur.chapter_id)?.series_id || ""}">${esc(cur.series_title)}</a></td><td>${esc(cur.chapter_name)}</td>
        <td style="width:40%"><div class="progress"><span style="width:${pct}%"></span></div></td><td class="muted small">${cur.done} / ${cur.total || "?"} pages</td></tr></table>`
        : `<p class="muted">Nothing downloading right now.</p>`}
      <h3>Queue <span class="muted small">(${q.total})</span></h3>
      ${q.items.length ? `<table class="list"><thead><tr><th>Series</th><th>Chapter</th><th>Status</th><th>Queued</th><th></th></tr></thead><tbody>
        ${q.items.map(i => `<tr><td><a href="#/series/${i.series_id}">${esc(i.series_title)}</a></td><td>${num(i.number)} ${i.title ? `<span class="muted">${esc(i.title)}</span>` : ""}
          ${i.error ? `<div class="small lvl-warning">Retrying: ${esc(i.error.slice(0, 120))}</div>` : ""}</td>
          <td><span class="pill ${i.state}">${i.state}</span></td><td class="muted small"></td>
          <td class="act">${i.state === "queued" ? `<button class="btn small" data-rm="${i.id}">✕</button>` : ""}</td></tr>`).join("")}
        </tbody></table>${q.total > q.items.length ? `<p class="muted small">…and ${q.total - q.items.length} more</p>` : ""}` : `<p class="muted">The queue is empty.</p>`}
      ${q.failed.length ? `<h3>Failed</h3><table class="list"><tbody>
        ${q.failed.map(i => `<tr><td><a href="#/series/${i.series_id}">${esc(i.series_title)}</a></td><td>${num(i.number)}</td>
          <td class="small lvl-error">${esc((i.error || "").slice(0, 200))}</td><td class="act"><button class="btn small" data-retry="${i.id}">Retry</button></td></tr>`).join("")}
        </tbody></table>` : ""}`;
    view.querySelectorAll("[data-rm]").forEach(b => b.onclick = async () => { await api("/chapters/queue", { method: "POST", body: { ids: [+b.dataset.rm], queue: false } }); draw(); });
    view.querySelectorAll("[data-retry]").forEach(b => b.onclick = async () => { await api("/chapters/queue", { method: "POST", body: { ids: [+b.dataset.retry], queue: true } }); draw(); });
  };
  view.innerHTML = `<div class="toolbar"><button class="tbtn" id="rf"><span class="i">⟳</span>Refresh</button>
    <button class="tbtn" id="chk"><span class="i">⌕</span>Check for new chapters</button></div><div class="content" id="act"></div>`;
  $("#rf").onclick = draw;
  $("#chk").onclick = async () => { await api("/system/check-now", { method: "POST" }); toast("Checking all monitored series"); };
  await draw();
  every(2000, () => location.hash === "#/activity" && draw());
}

// ------------------------------------------------------------------ history

async function history() {
  const events = await api("/history?limit=300");
  view.innerHTML = `<div class="content">
    ${events.length ? `<table class="list"><thead><tr><th>When</th><th>Event</th><th>Details</th></tr></thead><tbody>
      ${events.map(e => `<tr><td class="muted small" style="white-space:nowrap" title="${esc(fmtDate(e.at, true))}">${ago(e.at)}</td>
        <td><span class="lvl-${e.level}">●</span> ${esc(e.kind)}</td>
        <td>${e.series_id ? `<a href="#/series/${e.series_id}">${esc(e.message)}</a>` : esc(e.message)}</td></tr>`).join("")}
    </tbody></table>` : `<div class="empty"><h2>No history yet</h2></div>`}</div>`;
}

// ------------------------------------------------------------------ settings

async function settings() {
  const [s, sources, st] = await Promise.all([api("/settings"), getSources(), api("/status")]);
  view.innerHTML = `
    <div class="toolbar"><button class="tbtn" id="save"><span class="i">💾</span>Save Changes</button></div>
    <div class="content" style="max-width:900px">
      <h3>Monitoring</h3>
      <label class="field"><span>Check for new chapters every</span>
        <span><input type="number" id="interval" min="5" value="${s.check_interval_minutes}" style="width:100px"> minutes</span></label>
      <label class="field"><span>Last check</span><span class="muted">${st.last_check ? fmtDate(st.last_check, true) : "not yet"} · next ${st.next_check ? ago(st.next_check) : "soon"}</span></label>
      <h3>Downloads</h3>
      <label class="field"><span>Retry failed downloads</span><span><input type="checkbox" id="retry" ${s.retry_failed ? "checked" : ""}></span></label>
      <label class="field"><span>Attempts per chapter</span><input type="number" id="maxRetries" min="1" max="10" value="${s.max_retries}" style="width:100px"></label>
      <h3>Folders</h3>
      <label class="field"><span>Library</span><code>${esc(s.library_dir)}</code></label>
      <small class="muted">Set with the MANHUASCRAPER_LIBRARY environment variable (a volume in Docker). Point Komga or Kavita at this folder.</small>
      <label class="field" style="margin-top:12px"><span>App data</span><code>${esc(s.data_dir)}</code></label>
      <h3>Sources</h3>
      <table class="list"><tbody>${sources.map(x => `<tr><td>${esc(x.name)}</td><td class="muted">${esc(x.key)}</td><td><a href="${esc(x.url)}" target="_blank" rel="noopener">${esc(x.url)}</a></td></tr>`).join("")}</tbody></table>
      <p class="muted small">ManhuaScraper ${esc(st.version)}</p>
    </div>`;
  $("#save").onclick = async () => {
    try {
      await api("/settings", { method: "PUT", body: { check_interval_minutes: +$("#interval").value, retry_failed: $("#retry").checked, max_retries: +$("#maxRetries").value } });
      toast("Settings saved", "success");
    } catch (e) { toast(e.message, "error"); }
  };
}

// ------------------------------------------------------------------ chrome

async function pollStatus() {
  try {
    const [st, q] = await Promise.all([api("/status"), api("/queue")]);
    const badge = $("#queueBadge");
    badge.hidden = !q.total;
    badge.textContent = q.total;
    const d = st.downloading;
    $("#topStatus").innerHTML = d ? `⇣ ${esc(d.series_title)} · ${esc(d.chapter_name)} (${d.done}/${d.total || "?"})` : st.next_check ? `Next check ${ago(st.next_check)}` : "";
  } catch { /* server restarting */ }
}

$("#menuToggle").onclick = () => $("#sidebar").classList.toggle("open");
$("#topSearch").onsubmit = e => { e.preventDefault(); indexState.filter = $("#topSearchInput").value; if (location.hash !== "#/" && location.hash !== "") location.hash = "#/"; };
setInterval(pollStatus, 3000);
pollStatus();
route();
