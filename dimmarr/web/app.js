/* Dimmarr web UI - plain JavaScript, no build step. */
(function () {
"use strict";

const D = window.Dimmarr;
if (!D) { location.href = (location.pathname.split("/").slice(0, -1).join("/") || "") + "/login"; return; }
const BASE = D.urlBase || "";

// ------------------------------------------------------------------ helpers
const $ = (s, el = document) => el.querySelector(s);
const $$ = (s, el = document) => Array.from(el.querySelectorAll(s));
const esc = s => String(s ?? "").replace(/[&<>"']/g, c => ({ "&": "&amp;", "<": "&lt;", ">": "&gt;", '"': "&quot;", "'": "&#39;" }[c]));
function h(html) { const t = document.createElement("template"); t.innerHTML = html.trim(); return t.content.firstElementChild; }
const sleep = ms => new Promise(r => setTimeout(r, ms));
function debounce(fn, ms) { let t; return (...a) => { clearTimeout(t); t = setTimeout(() => fn(...a), ms); }; }

const ICONS = {
  menu: '<line x1="3" y1="6" x2="21" y2="6"/><line x1="3" y1="12" x2="21" y2="12"/><line x1="3" y1="18" x2="21" y2="18"/>',
  search: '<circle cx="11" cy="11" r="7"/><line x1="21" y1="21" x2="16.6" y2="16.6"/>',
  sun: '<circle cx="12" cy="12" r="4"/><path d="M12 2v2M12 20v2M4.9 4.9l1.4 1.4M17.7 17.7l1.4 1.4M2 12h2M20 12h2M4.9 19.1l1.4-1.4M17.7 6.3l1.4-1.4"/>',
  moon: '<path d="M21 12.8A9 9 0 1 1 11.2 3a7 7 0 0 0 9.8 9.8z"/>',
  auto: '<circle cx="12" cy="12" r="9"/><path d="M12 3v18" /><path d="M12 3a9 9 0 0 1 0 18z" fill="currentColor"/>',
  logout: '<path d="M9 21H5a2 2 0 0 1-2-2V5a2 2 0 0 1 2-2h4"/><polyline points="16 17 21 12 16 7"/><line x1="21" y1="12" x2="9" y2="12"/>',
  tv: '<rect x="2" y="7" width="20" height="14" rx="2"/><polyline points="17 2 12 7 7 2"/>',
  film: '<rect x="2" y="3" width="20" height="18" rx="2"/><path d="M7 3v18M17 3v18M2 8h5M2 13h5M2 18h5M17 8h5M17 13h5M17 18h5"/>',
  wand: '<path d="M15 4V2M15 16v-2M8 9h2M20 9h2M17.8 11.8l1.4 1.4M17.8 6.2l1.4-1.4M12.2 6.2l-1.4-1.4"/><path d="M15 9 3 21"/>',
  activity: '<polyline points="22 12 18 12 15 21 9 3 6 12 2 12"/>',
  sliders: '<line x1="4" y1="21" x2="4" y2="14"/><line x1="4" y1="10" x2="4" y2="3"/><line x1="12" y1="21" x2="12" y2="12"/><line x1="12" y1="8" x2="12" y2="3"/><line x1="20" y1="21" x2="20" y2="16"/><line x1="20" y1="12" x2="20" y2="3"/><line x1="1" y1="14" x2="7" y2="14"/><line x1="9" y1="8" x2="15" y2="8"/><line x1="17" y1="16" x2="23" y2="16"/>',
  server: '<rect x="2" y="2" width="20" height="8" rx="2"/><rect x="2" y="14" width="20" height="8" rx="2"/><line x1="6" y1="6" x2="6.01" y2="6"/><line x1="6" y1="18" x2="6.01" y2="18"/>',
  refresh: '<polyline points="23 4 23 10 17 10"/><polyline points="1 20 1 14 7 14"/><path d="M3.5 9a9 9 0 0 1 14.8-3.4L23 10M1 14l4.7 4.4A9 9 0 0 0 20.5 15"/>',
  play: '<polygon points="6 3 20 12 6 21 6 3"/>',
  pause: '<rect x="6" y="4" width="4" height="16"/><rect x="14" y="4" width="4" height="16"/>',
  trash: '<polyline points="3 6 5 6 21 6"/><path d="M19 6l-1 14a2 2 0 0 1-2 2H8a2 2 0 0 1-2-2L5 6M10 11v6M14 11v6M9 6V4a1 1 0 0 1 1-1h4a1 1 0 0 1 1 1v2"/>',
  check: '<polyline points="20 6 9 17 4 12"/>',
  x: '<line x1="18" y1="6" x2="6" y2="18"/><line x1="6" y1="6" x2="18" y2="18"/>',
  alert: '<path d="M10.3 3.9 1.8 18a2 2 0 0 0 1.7 3h17a2 2 0 0 0 1.7-3L13.7 3.9a2 2 0 0 0-3.4 0z"/><line x1="12" y1="9" x2="12" y2="13"/><line x1="12" y1="17" x2="12.01" y2="17"/>',
  info: '<circle cx="12" cy="12" r="10"/><line x1="12" y1="16" x2="12" y2="12"/><line x1="12" y1="8" x2="12.01" y2="8"/>',
  eye: '<path d="M1 12s4-8 11-8 11 8 11 8-4 8-11 8-11-8-11-8z"/><circle cx="12" cy="12" r="3"/>',
  save: '<path d="M19 21H5a2 2 0 0 1-2-2V5a2 2 0 0 1 2-2h11l5 5v11a2 2 0 0 1-2 2z"/><polyline points="17 21 17 13 7 13 7 21"/><polyline points="7 3 7 8 15 8"/>',
  download: '<path d="M21 15v4a2 2 0 0 1-2 2H5a2 2 0 0 1-2-2v-4"/><polyline points="7 10 12 15 17 10"/><line x1="12" y1="15" x2="12" y2="3"/>',
  plus: '<line x1="12" y1="5" x2="12" y2="19"/><line x1="5" y1="12" x2="19" y2="12"/>',
  grid: '<rect x="3" y="3" width="7" height="7"/><rect x="14" y="3" width="7" height="7"/><rect x="14" y="14" width="7" height="7"/><rect x="3" y="14" width="7" height="7"/>',
  list: '<line x1="8" y1="6" x2="21" y2="6"/><line x1="8" y1="12" x2="21" y2="12"/><line x1="8" y1="18" x2="21" y2="18"/><line x1="3" y1="6" x2="3.01" y2="6"/><line x1="3" y1="12" x2="3.01" y2="12"/><line x1="3" y1="18" x2="3.01" y2="18"/>',
  filter: '<polygon points="22 3 2 3 10 12.5 10 19 14 21 14 12.5 22 3"/>',
  sort: '<path d="M3 6h13M3 12h9M3 18h5"/><polyline points="17 15 20 18 23 15"/><line x1="20" y1="6" x2="20" y2="18"/>',
  key: '<circle cx="7.5" cy="15.5" r="5.5"/><path d="m21 2-9.6 9.6M15.5 7.5l3 3L22 7l-3-3"/>',
  copy: '<rect x="9" y="9" width="13" height="13" rx="2"/><path d="M5 15H4a2 2 0 0 1-2-2V4a2 2 0 0 1 2-2h9a2 2 0 0 1 2 2v1"/>',
  back: '<line x1="19" y1="12" x2="5" y2="12"/><polyline points="12 19 5 12 12 5"/>',
  link: '<path d="M10 13a5 5 0 0 0 7.5.5l3-3a5 5 0 0 0-7-7l-1.7 1.7"/><path d="M14 11a5 5 0 0 0-7.5-.5l-3 3a5 5 0 0 0 7 7l1.7-1.7"/>',
  power: '<path d="M18.4 6.6a9 9 0 1 1-12.8 0"/><line x1="12" y1="2" x2="12" y2="12"/>',
  file: '<path d="M14 2H6a2 2 0 0 0-2 2v16a2 2 0 0 0 2 2h12a2 2 0 0 0 2-2V8z"/><polyline points="14 2 14 8 20 8"/>',
  chevron: '<polyline points="6 9 12 15 18 9"/>',
  clock: '<circle cx="12" cy="12" r="10"/><polyline points="12 6 12 12 16 14"/>',
  history: '<path d="M3 3v5h5"/><path d="M3.1 13a9 9 0 1 0 2.1-7.4L3 8"/><polyline points="12 7 12 12 15 14"/>',
  folder: '<path d="M3 7a2 2 0 0 1 2-2h4l2 2h8a2 2 0 0 1 2 2v8a2 2 0 0 1-2 2H5a2 2 0 0 1-2-2z"/>',
  lock: '<rect x="4" y="11" width="16" height="10" rx="2"/><path d="M8 11V7a4 4 0 0 1 8 0v4"/>',
  undo: '<path d="M3 7v6h6"/><path d="M21 17a9 9 0 0 0-15-6.7L3 13"/>',
  heart: '<path d="M20.8 4.6a5.5 5.5 0 0 0-7.8 0L12 5.7l-1-1.1a5.5 5.5 0 0 0-7.8 7.8l1 1.1L12 21l7.8-7.5 1-1.1a5.5 5.5 0 0 0 0-7.8z"/>',
};
const icon = (n, cls = "") => `<svg class="i ${cls}" viewBox="0 0 24 24">${ICONS[n] || ""}</svg>`;

async function api(method, path, body, opts = {}) {
  const r = await fetch(BASE + "/api/v1/" + path, {
    method, headers: { "X-Api-Key": D.apiKey, "X-Requested-With": "Dimmarr", ...(body ? { "Content-Type": "application/json" } : {}) },
    body: body ? JSON.stringify(body) : undefined,
  });
  if (r.status === 401) { location.href = BASE + "/login"; throw new Error("Unauthorized"); }
  if (r.ok && opts.binary) return r;
  const ct = r.headers.get("Content-Type") || "";
  const data = ct.includes("json") ? await r.json() : await r.text();
  if (!r.ok) { const e = new Error((data && data.error) || r.statusText); e.status = r.status; if (!opts.quiet) toast(e.message, "err"); throw e; }
  return data;
}
const GET = (p, o) => api("GET", p, null, o);
const POST = (p, b, o) => api("POST", p, b || {}, o);
const PUT = (p, b, o) => api("PUT", p, b, o);
const DEL = (p, o) => api("DELETE", p, null, o);

function toast(msg, kind = "info", ms = 4500) {
  const el = h(`<div class="toast ${kind}">${esc(msg)}</div>`);
  $("#toasts").appendChild(el);
  setTimeout(() => el.remove(), ms);
}

function ago(ts) {
  if (!ts) return "-";
  const s = Math.round(Date.now() / 1000 - ts);
  if (s < -60) return "in " + dur(-s);
  if (s < 45) return "just now";
  return dur(s) + " ago";
}
function dur(s) {
  s = Math.abs(Math.round(s));
  if (s < 60) return s + "s";
  if (s < 3600) return Math.round(s / 60) + " min";
  if (s < 86400) return (s / 3600).toFixed(s < 36000 ? 1 : 0).replace(".0", "") + " h";
  return Math.round(s / 86400) + " days";
}
function when(ts) { return ts ? new Date(ts * 1000).toLocaleString() : "-"; }
function bytes(n) { const u = ["B", "KB", "MB", "GB", "TB"]; let i = 0; while (n >= 1024 && i < u.length - 1) { n /= 1024; i++; } return n.toFixed(i ? 1 : 0) + " " + u[i]; }
function base(p) { return p.split("/").pop(); }

// ------------------------------------------------------------------ state
const S = { settings: null, schema: null, languages: [], langName: {}, library: {}, conn: {} };
async function loadSettings(force) {
  if (S.settings && !force) return S;
  const r = await GET("settings");
  S.settings = r.values; S.schema = r.schema; S.languages = r.languages; S.fp = r.styleFingerprint; S.derived = r.derived || {};
  S.langName = Object.fromEntries(r.languages.map(l => [l.code, l.name]));
  applyTheme();
  return S;
}
const langName = c => S.langName[c] || (c === "und" ? "Undetermined" : (c || "?").toUpperCase());

function applyTheme(t) {
  t = t || localStorage.getItem("dimmarr.theme") || (S.settings && S.settings.theme) || "auto";
  const eff = t === "auto" ? (matchMedia("(prefers-color-scheme: light)").matches ? "light" : "dark") : t;
  document.documentElement.setAttribute("data-theme", eff);
  $("#themeToggle").innerHTML = icon(t === "auto" ? "auto" : t === "dark" ? "moon" : "sun");
  $("#themeToggle").title = "Theme: " + t;
}

// ------------------------------------------------------------------ modal
function modal({ title, body, buttons = [], wide = false, onClose }) {
  const bg = h(`<div class="modal-bg"><div class="modal ${wide ? "wide" : ""}"><div class="modal-head"><span></span><button class="icon-btn x">${icon("x")}</button></div><div class="modal-body"></div><div class="modal-foot"><div class="left"></div></div></div></div>`);
  $(".modal-head span", bg).textContent = title;
  const b = $(".modal-body", bg);
  if (typeof body === "string") b.innerHTML = body; else b.appendChild(body);
  const close = () => { bg.remove(); document.removeEventListener("keydown", onKey); onClose && onClose(); };
  const onKey = e => { if (e.key === "Escape") close(); };
  document.addEventListener("keydown", onKey);
  $(".x", bg).onclick = close;
  bg.addEventListener("mousedown", e => { if (e.target === bg) close(); });
  const foot = $(".modal-foot", bg);
  if (!buttons.length) foot.remove();
  for (const bt of buttons) {
    const el = h(`<button class="btn ${bt.kind || ""}">${bt.icon ? icon(bt.icon) : ""}<span></span></button>`);
    $("span", el).textContent = bt.label;
    el.onclick = async () => {
      if (bt.onClick) {
        el.disabled = true;
        try { const keep = await bt.onClick(close, el); if (keep !== true && bt.close !== false) close(); }
        catch (e) { /* toast already shown */ }
        el.disabled = false;
      } else close();
    };
    (bt.left ? $(".left", foot) : foot).appendChild(el);
  }
  $("#modalRoot").appendChild(bg);
  return { el: bg, body: b, foot, close };
}
function confirmBox(title, text, okLabel = "OK", kind = "danger") {
  return new Promise(res => {
    modal({ title, body: `<p style="white-space:pre-line">${esc(text)}</p>`, onClose: () => res(false), buttons: [
      { label: "Cancel" }, { label: okLabel, kind, onClick: c => { res(true); c(); } }] });
  });
}

// ------------------------------------------------------------------ layout
const NAV = [
  { id: "series", label: "Series", icon: "tv", path: "/" },
  { id: "movies", label: "Movies", icon: "film", path: "/movies" },
  { id: "mass", label: "Mass Apply", icon: "wand", path: "/massapply" },
  { id: "activity", label: "Activity", icon: "activity", path: "/activity/queue", badge: "queue",
    sub: [["Queue", "/activity/queue"], ["History", "/activity/history"]] },
  { id: "settings", label: "Settings", icon: "sliders", path: "/settings/media",
    sub: [["Media Management", "/settings/media"], ["Subtitles", "/settings/subtitles"], ["Dimming", "/settings/dimming"],
          ["Processing", "/settings/processing"], ["Connections", "/settings/connections"], ["General", "/settings/general"], ["UI", "/settings/ui"]] },
  { id: "system", label: "System", icon: "server", path: "/system/status", badge: "health",
    sub: [["Status", "/system/status"], ["Tasks", "/system/tasks"], ["Backup", "/system/backup"], ["Updates", "/system/updates"], ["Logs", "/system/logs"]] },
];
function renderNav(path) {
  const nav = $("#sidebar");
  nav.innerHTML = NAV.map(n => {
    const active = n.id === "series" ? (path === "/" || path.startsWith("/series")) :
      n.id === "movies" ? path.startsWith("/movies") :
      n.sub ? path.startsWith("/" + n.path.split("/")[1]) : path.startsWith(n.path);
    return `<div class="nav-group ${active ? "active open" : ""}">
      <a href="${BASE}${n.path}" data-link>${icon(n.icon)}<span>${n.label}</span>${n.badge ? `<span class="badge" data-badge="${n.badge}" hidden></span>` : ""}</a>
      ${n.sub ? `<div class="nav-sub">${n.sub.map(([l, p]) => `<a href="${BASE}${p}" data-link class="${path === p ? "active" : ""}">${l}</a>`).join("")}</div>` : ""}
    </div>`;
  }).join("");
  updateBadges();
}
let badgeState = { queue: 0, health: [] };
function updateBadges() {
  const q = $('[data-badge="queue"]'); const hb = $('[data-badge="health"]');
  if (q) { q.hidden = !badgeState.queue; q.textContent = badgeState.queue > 999 ? Math.round(badgeState.queue / 1000) + "k" : badgeState.queue; q.className = "badge info"; }
  if (hb) {
    const errs = badgeState.health.filter(x => x.type === "error").length, warns = badgeState.health.filter(x => x.type === "warning").length;
    hb.hidden = !(errs + warns); hb.textContent = errs + warns; hb.className = "badge " + (errs ? "err" : "warn");
  }
}
async function poll() {
  try {
    const [st, hl] = await Promise.all([GET("system/status", { quiet: true }), GET("system/health", { quiet: true })]);
    badgeState = { queue: st.queued, health: hl };
    updateBadges();
  } catch (e) { /* offline */ }
}

function toolbar(buttons) {
  const tb = h(`<div class="toolbar"></div>`);
  for (const b of buttons) {
    if (b === "|") { tb.appendChild(h('<div class="sep"></div>')); continue; }
    if (b === "->") { tb.appendChild(h('<div class="spacer"></div>')); continue; }
    const el = h(`<button class="tb-btn ${b.on ? "on" : ""}" title="${esc(b.title || b.label)}">${icon(b.icon)}<span>${esc(b.label)}</span></button>`);
    if (b.id) el.id = b.id;
    if (b.disabled) el.disabled = true;
    el.onclick = async () => {
      if (!b.onClick) return;
      el.classList.add("spin"); el.disabled = true;
      try { await b.onClick(el); } catch (e) { /* toast shown */ }
      el.classList.remove("spin"); el.disabled = !!b.disabledAfter;
    };
    tb.appendChild(el);
  }
  return tb;
}
function page(gen, tbButtons, contentHtml = "") {
  if (gen !== GEN) return h(`<div class="content"></div>`);    // a page that was left: draw nowhere
  const main = $("#main");
  main.innerHTML = "";
  if (tbButtons) main.appendChild(toolbar(tbButtons));
  const c = h(`<div class="content">${contentHtml}</div>`);
  main.appendChild(c);
  return c;
}
const loading = () => '<div class="loading"><div class="spinner"></div>Loading…</div>';

// ------------------------------------------------------------------ router
const ROUTES = [];
function route(re, fn) { ROUTES.push([re, fn]); }
let cleanup = [];
let GEN = 0;                      // render generation: late responses of a page that was left are ignored
function onLeave(fn) { cleanup.push(fn); }
let canLeave = () => true;
let position = history.state?.position ?? 0;
history.replaceState({ position }, "");
function navigate(path, replace) {
  if (!canLeave()) return;
  if (replace) history.replaceState({ position }, "", BASE + path);
  else history.pushState({ position: ++position }, "", BASE + path);
  render();
}
async function render() {
  cleanup.forEach(f => { try { f(); } catch (e) {} }); cleanup = [];
  let path = location.pathname.slice(BASE.length) || "/";
  renderNav(path);
  $("#sidebar").classList.remove("open");
  window.scrollTo(0, 0);
  const gen = ++GEN;
  for (const [re, fn] of ROUTES) {
    const m = path.match(re);
    if (m) {
      try { await fn(m, new URLSearchParams(location.search), gen); }
      catch (e) { page(gen, null, `<div class="alert error">${icon("alert")}<div>${esc(e.message)}</div></div>`); }
      return;
    }
  }
  page(gen, null, `<div class="empty">${icon("alert")}<div>Page not found</div></div>`);
}
document.addEventListener("click", e => {
  const a = e.target.closest("a[data-link]");
  if (a && !e.metaKey && !e.ctrlKey && !e.shiftKey && a.target !== "_blank") {
    e.preventDefault();
    navigate(a.getAttribute("href").slice(BASE.length) || "/");
  }
});
window.addEventListener("popstate", e => {
  const next = e.state?.position ?? 0;
  if (next === position) return; // returning to the current entry after declining a navigation
  if (!canLeave()) return history.go(position - next);
  position = next;
  render();
});
function every(ms, fn) { const t = setInterval(fn, ms); onLeave(() => clearInterval(t)); }

// ------------------------------------------------------------------ library
async function getLibrary(kind, force) {
  if (!S.library[kind] || force) S.library[kind] = await GET("library?kind=" + kind);
  return S.library[kind];
}
function posterUrl(it) { return it.id != null ? `poster/${it.source}/${it.id}` : null; }

// Load posters with the same authenticated headers as the API, keeping keys out of URLs.
function loadPosters(root) {
  const observer = new IntersectionObserver(entries => {
    for (const { target: img, isIntersecting } of entries) {
      if (!isIntersecting) continue;
      observer.unobserve(img);
      GET(img.dataset.poster, { binary: true, quiet: true }).then(r => r.blob()).then(blob => {
        if (!img.isConnected) return;
        const url = URL.createObjectURL(blob);
        img.onload = () => URL.revokeObjectURL(url);
        img.addEventListener("error", () => URL.revokeObjectURL(url), { once: true });
        img.src = url;
      }).catch(() => { if (img.isConnected) img.dispatchEvent(new Event("error")); });
    }
  }, { rootMargin: "300px" });
  $$("img[data-poster]", root).forEach(img => observer.observe(img));
  return () => observer.disconnect();
}

document.addEventListener("click", async e => {
  const button = e.target.closest("[data-download]");
  if (!button || button.disabled) return;
  button.disabled = true;
  try {
    const response = await GET(button.dataset.download, { binary: true });
    const link = document.createElement("a");
    link.download = /filename="([^"]+)"/.exec(response.headers.get("Content-Disposition") || "")?.[1] || "download";
    link.href = URL.createObjectURL(await response.blob());
    link.click();
    setTimeout(() => URL.revokeObjectURL(link.href), 30000);
  } catch (err) {
    if (!err.status) toast(err.message, "err");
  } finally {
    button.disabled = false;
  }
});

function itemUrl(kind, it) { return `/${kind}/item?path=${encodeURIComponent(it.path)}`; }
function prog(it) {
  const pct = it.withSubs ? Math.round(100 * it.complete / it.withSubs) : 0;
  return { pct, done: it.withSubs && it.complete >= it.withSubs };
}

async function libraryPage(kind, gen) {
  await loadSettings();
  const prefs = JSON.parse(localStorage.getItem("dimmarr.lib." + kind) || "{}");
  let view = prefs.view || S.settings.libraryView, sort = prefs.sort || "title", filter = prefs.filter || "all";
  const save = () => localStorage.setItem("dimmarr.lib." + kind, JSON.stringify({ view, sort, filter }));
  const c = page(gen, [
    { label: "Refresh", icon: "refresh", onClick: async () => { await getLibrary(kind, true); draw(); } },
    { label: "Scan Library", icon: "search", title: "Index all files and look for new subtitles", onClick: async () => { await POST("command", { name: "scan" }); toast("Library scan started"); } },
    "|",
    { label: "Mass Apply", icon: "wand", onClick: () => navigate("/massapply") },
    "->",
    { label: "View", icon: view === "posters" ? "grid" : "list", onClick: el => { view = view === "posters" ? "table" : "posters"; save(); el.innerHTML = icon(view === "posters" ? "grid" : "list") + "<span>View</span>"; draw(); } },
    { label: "Sort", icon: "sort", onClick: el => menu(el, [["title", "Title"], ["progress", "Dimmed %"], ["files", "Files"], ["year", "Year"]], sort, v => { sort = v; save(); draw(); }) },
    { label: "Filter", icon: "filter", onClick: el => menu(el, [["all", "All"], ["subs", "Has subtitles"], ["missing", "Not fully dimmed"], ["done", "Fully dimmed"], ["failed", "With failures"]], filter, v => { filter = v; save(); draw(); }) },
  ], loading());
  let items;
  try { items = await getLibrary(kind); } catch (e) { c.innerHTML = ""; return; }
  let stopPosters = () => {};
  onLeave(() => stopPosters());
  function draw() {
    stopPosters();
    items = S.library[kind];
    let list = items.slice();
    if (filter === "subs") list = list.filter(x => x.withSubs);
    if (filter === "missing") list = list.filter(x => x.withSubs && x.complete < x.withSubs);
    if (filter === "done") list = list.filter(x => x.withSubs && x.complete >= x.withSubs);
    if (filter === "failed") list = list.filter(x => x.failed);
    const key = { title: x => x.sortTitle.toLowerCase(), progress: x => -prog(x).pct, files: x => -x.files, year: x => -(x.year || 0) }[sort];
    list.sort((a, b) => { const ka = key(a), kb = key(b); return ka < kb ? -1 : ka > kb ? 1 : a.sortTitle.localeCompare(b.sortTitle); });
    const totals = items.reduce((a, x) => (a.files += x.files, a.subs += x.withSubs, a.dimmed += x.complete, a), { files: 0, subs: 0, dimmed: 0 });
    if (!items.length) {
      c.innerHTML = `<div class="empty">${icon(kind === "series" ? "tv" : "film")}<div>No ${kind} yet.</div>
        <p class="muted">Connect ${kind === "series" ? "Sonarr" : "Radarr"} or add a library folder.</p>
        <div class="btn-row" style="justify-content:center"><a class="btn primary" data-link href="${BASE}/settings/connections">Connections</a><a class="btn" data-link href="${BASE}/settings/media">Library Folders</a></div></div>`;
      return;
    }
    const head = `<div class="muted" style="margin-bottom:14px">${list.length} ${kind} · ${totals.files} files · ${totals.subs} with subtitles to dim · ${totals.dimmed} dimmed</div>`;
    if (view === "posters") {
      c.innerHTML = head + `<div class="poster-grid">${list.map(it => {
        const p = prog(it), url = posterUrl(it);
        return `<a class="poster" data-link href="${BASE}${itemUrl(kind, it)}" title="${esc(it.title)}">
          <div class="img">${url ? `<img data-poster="${esc(url)}" alt="" onerror="this.replaceWith(Object.assign(document.createElement('div'),{className:'ph',textContent:this.closest('a').title}))">` : `<div class="ph">${esc(it.title)}</div>`}${it.failed ? '<div class="flag" title="Has failures"></div>' : ""}</div>
          <div class="progress ${p.done ? "done" : ""}"><div style="width:${p.pct}%"></div></div>
          <div class="meta"><div class="title">${esc(it.title)}</div><div class="sub">${it.year ? it.year + " · " : ""}${it.complete}/${it.withSubs} dimmed</div></div></a>`;
      }).join("")}</div>`;
      stopPosters = loadPosters(c);
    } else {
      c.innerHTML = head + `<div class="table-wrap"><table class="t" data-cols="library"><thead><tr><th>Title</th><th data-col="year">Year</th><th data-col="langs">Languages</th><th data-col="files">Files</th><th data-col="todim" title="Files with subtitles in the languages Dimmarr dims">To Dim</th><th data-col="dimmed" style="width:220px">Dimmed</th></tr></thead><tbody>${list.map(it => {
        const p = prog(it);
        return `<tr><td><a data-link href="${BASE}${itemUrl(kind, it)}">${esc(it.title)}</a>${it.failed ? ` <span class="label err">${it.failed} failed</span>` : ""}</td><td>${it.year || ""}</td>
          <td>${it.languages.map(l => `<span class="lang-chip" title="${esc(langName(l))}">${esc(l)}</span>`).join("")}</td><td>${it.files}</td><td>${it.withSubs}</td>
          <td><div class="progress lg ${p.done ? "done" : ""}"><div style="width:${p.pct}%"></div><span>${it.complete} / ${it.withSubs}</span></div></td></tr>`;
      }).join("")}</tbody></table></div>`;
    }
  }
  draw();
}
function menu(anchor, options, current, onPick) {
  $$(".popmenu").forEach(x => x.remove());
  const r = anchor.getBoundingClientRect();
  const m = h(`<div class="popmenu card" style="position:fixed;z-index:40;padding:6px 0;min-width:180px;top:${r.bottom + 4}px;left:${Math.min(r.left, innerWidth - 200)}px"></div>`);
  for (const [v, l] of options) {
    const a = h(`<a href="#" style="display:flex;gap:8px;padding:7px 14px;color:var(--text)">${v === current ? icon("check") : '<span style="width:18px"></span>'}<span>${esc(l)}</span></a>`);
    a.onclick = e => { e.preventDefault(); m.remove(); onPick(v); };
    m.appendChild(a);
  }
  document.body.appendChild(m);
  setTimeout(() => document.addEventListener("click", function off(e) { if (!m.contains(e.target)) { m.remove(); document.removeEventListener("click", off); } }), 0);
}

route(/^\/$/, (m, qs, gen) => libraryPage("series", gen));
route(/^\/series\/?$/, (m, qs, gen) => libraryPage("series", gen));
route(/^\/movies\/?$/, (m, qs, gen) => libraryPage("movies", gen));

// ------------------------------------------------------------------ item page
const STATUS_TEXT = { done: "Dimmed", failed: "Failed", skipped: "Skipped", missing: "Dimmed output is missing", conflict: "Edited outside Dimmarr", undone: "Undone until the source changes" };
function trackChip(l, t) {
  const cls = !t ? "" : t.status === "done" ? (t.outdated ? "outdated" : "done") : t.status === "conflict" ? "failed" : t.status;
  let tip = langName(l) + ": " + (!t ? "not dimmed yet" : t.outdated ? "dimmed with older settings" : STATUS_TEXT[t.status] || t.status);
  if (t && t.stats) tip += ` · ${t.stats.lines} lines, ${t.stats.darkest} darkest, ${t.stats.bright} bright (${t.stats.source}${t.stats.output ? " → " + (OUTPUTS[t.stats.output] || {}).label : ""})`;
  if (t && t.error) tip += " · " + t.error;
  return `<span class="lang-chip ${cls}" title="${esc(tip)}">${esc(l)}</span>`;
}

route(/^\/(series|movies)\/item$/, async (m, qs, gen) => {
  const kind = m[1], path = qs.get("path");
  await loadSettings();
  let files = [], it = null;
  const c = page(gen, [
    { label: "Back", icon: "back", onClick: () => history.length > 1 ? history.back() : navigate(kind === "series" ? "/" : "/movies") },
    "|",
    { label: "Process All", icon: "play", onClick: () => processDialog(files.filter(f => f.languages.length).map(f => f.path), unionLangs()) },
    { label: "Undo Dimming", icon: "undo", onClick: () => { const d = files.filter(f => doneLangs(f).length); undoDialog(d.map(f => f.path), Array.from(new Set(d.flatMap(doneLangs))).sort()); } },
    { label: "Refresh", icon: "refresh", onClick: () => load() },
    "->",
    { label: "History", icon: "history", onClick: () => navigate("/activity/history?path=" + encodeURIComponent(path)) },
  ], loading());
  const unionLangs = () => Array.from(new Set(files.flatMap(f => f.languages))).sort();
  const doneLangs = f => Object.keys(f.tracks).filter(l => f.tracks[l].status === "done");
  async function load() {
    const [lib, fl] = await Promise.all([getLibrary(kind).catch(() => []), GET("library/files?path=" + encodeURIComponent(path))]);
    it = lib.find(x => x.path === path) || { title: base(path), path, id: null };
    files = fl;
    draw();
  }
  function draw() {
    const url = posterUrl(it);
    const withSubs = files.filter(f => f.languages.length).length;
    const dimmed = files.filter(f => Object.values(f.tracks).some(t => t.status === "done")).length;
    const groups = {};
    for (const f of files) {
      const parts = f.rel.split("/");
      const g = parts.length > 1 ? parts.slice(0, -1).join("/") : (kind === "movies" ? "Files" : "Files");
      (groups[g] = groups[g] || []).push(f);
    }
    const head = `<div class="item-header">${url ? `<img data-poster="${esc(url)}" alt="" onerror="this.remove()">` : ""}
      <div><h1>${esc(it.title)}</h1><div class="muted">${esc(it.year || "")} ${it.network ? "· " + esc(it.network) : ""}</div>
      <div class="facts"><span class="label outline">${esc(path)}</span><span class="label accent">${files.length} files</span>
        <span class="label info">${withSubs} with subtitles</span><span class="label ok">${dimmed} dimmed</span></div>
      <div>${unionLangs().map(l => `<span class="lang-chip" title="${esc(langName(l))}">${esc(l)}</span>`).join("")}</div></div></div>`;
    c.innerHTML = "";
    c.style.padding = "0";
    c.appendChild(h(`<div>${head}</div>`));
    onLeave(loadPosters(c));
    const body = h(`<div class="content"></div>`);
    c.appendChild(body);
    if (!files.length) { body.innerHTML = `<div class="empty">${icon("file")}<div>No video files indexed here yet.</div><p class="muted">Press Scan Library on the Series or Movies page.</p></div>`; return; }
    for (const g of Object.keys(groups).sort(natural)) {
      const list = groups[g].sort((a, b) => natural(a.name, b.name));
      const sec = h(`<div class="season"><div class="season-head">${icon("chevron")}<h3>${esc(g)}</h3><span class="muted">${list.length} files</span></div>
        <div class="table-wrap"><table class="t" data-cols="files"><thead><tr><th>File</th><th data-col="video">Video</th><th data-col="length" data-off>Length</th><th data-col="subs">Subtitles</th><th data-col="output" data-off>Output</th><th data-col="last">Last Processed</th><th style="width:150px"></th></tr></thead><tbody></tbody></table></div></div>`);
      $(".season-head", sec).onclick = () => sec.classList.toggle("collapsed");
      const tb = $("tbody", sec);
      for (const f of list) {
        const tr = h(`<tr><td class="wrap">${esc(f.name)}${f.error ? ` <span class="label err" title="${esc(f.error)}">failed</span>` : ""}${f.queued ? ' <span class="label info">queued</span>' : ""}</td><td class="nowrap muted">${esc(f.info && f.info.video || "")}</td><td class="nowrap muted">${f.info && f.info.duration ? esc(dur(f.info.duration)) : ""}</td>
          <td>${f.languages.length ? f.languages.map(l => trackChip(l, f.tracks[l])).join("") : '<span class="faint">none</span>'}</td>
          <td class="nowrap muted">${esc([...new Set(Object.values(f.tracks).filter(t => t.status === "done" && t.stats && t.stats.output).map(t => (OUTPUTS[t.stats.output] || {}).label || t.stats.output))].join(", "))}</td>
          <td class="nowrap muted">${esc(ago(Math.max(0, ...Object.values(f.tracks).map(t => t.updated || 0))) )}</td>
          <td class="nowrap"><div class="btn-row"></div></td></tr>`);
        const row = $(".btn-row", tr);
        if (f.languages.length) {
          const b1 = h(`<button class="btn small" title="Process now">${icon("play")}</button>`);
          b1.onclick = () => processDialog([f.path], f.languages);
          row.appendChild(b1);
          const done = f.languages.filter(l => f.tracks[l] && f.tracks[l].status === "done");
          const b2 = h(`<button class="btn small" title="Preview colors" ${f.languages.length ? "" : "disabled"}>${icon("eye")}</button>`);
          b2.onclick = () => previewDialog(f.path, done[0] || f.languages[0], f.languages);
          row.appendChild(b2);
          if (done.length) {
            const b3 = h(`<button class="btn small" title="Undo dimming">${icon("undo")}</button>`);
            b3.onclick = () => undoDialog([f.path], done);
            row.appendChild(b3);
          }
        }
        tb.appendChild(tr);
      }
      body.appendChild(sec);
    }
  }
  try { await load(); } catch (e) { c.innerHTML = `<div class="alert error">${icon("alert")}<div>${esc(e.message)}</div></div>`; }
});
const natural = (a, b) => a.localeCompare(b, undefined, { numeric: true, sensitivity: "base" });

const OUTPUTS = {
  external: { label: "External file", short: "A file next to the video, like Movie.en.dimmed.srt. The video isn't touched.",
    warn: "Your player will list two subtitles for the language: the original and the dimmed one. In Plex, Dimmarr selects the dimmed one for you." },
  overwrite: { label: "Overwrite original", short: "The dimmed subtitle replaces the original, so your player shows just one. The original is backed up and comes back with Undo Dimming.",
    warn: "An original that is inside the video gets an external file instead, so the video stays untouched (you can change that in Settings → Subtitles). If Bazarr downloads a new subtitle later, that one is dimmed again." },
  embedded: { label: "Embedded track", short: "A new track inside the MKV, next to the original. The video file is written again (picture and sound are copied, not re-encoded).",
    warn: "Every video file is written again. Plex then analyses each one again (loudness, intro and credits, thumbnails), which takes a long time, and your backups store each video again." },
};
function outputCards(name, cur) {
  return `<div class="radio-cards">${["external", "overwrite", "embedded"].map(v => `<label class="${cur === v ? "sel" : ""}"><input type="radio" name="${name}" value="${v}" ${cur === v ? "checked" : ""}><span><b>${OUTPUTS[v].label}</b><span class="muted">${OUTPUTS[v].short}</span></span></label>`).join("")}</div>
    <div class="alert warning out-warn" style="margin-top:10px">${icon("alert")}<div>${esc(OUTPUTS[cur].warn)}</div></div>
    <p class="help">A subtitle that is already dimmed is updated where it is, whatever you choose here.</p>`;
}
function bindOutputCards(root, name, onPick) {
  $$(`input[name=${name}]`, root).forEach(r => r.addEventListener("change", () => {
    $$(`input[name=${name}]`, root).forEach(x => x.closest("label").classList.toggle("sel", x.checked));
    $(".out-warn div", root).textContent = OUTPUTS[r.value].warn;
    onPick && onPick(r.value);
  }));
}

function undoDialog(paths, langs) {
  if (!paths.length) return toast("Nothing dimmed here", "warn");
  const body = h(`<div>
    <p>${paths.length === 1 ? esc(base(paths[0])) : paths.length + " files"}</p>
    <div class="check-list">${langs.map(l => `<label><input type="checkbox" value="${esc(l)}" checked> ${esc(langName(l))} <span class="faint">${esc(l)}</span></label>`).join("")}</div>
    <p class="help">Dimmarr removes its tracks and files and puts overwritten subtitles back from the backup. Originals that were moved out of the video stay next to it as files. After this, Dimmarr leaves these subtitles alone until a new one arrives, for example from Bazarr.</p></div>`);
  modal({ title: "Undo Dimming", body, buttons: [{ label: "Cancel" }, { label: "Undo Dimming", kind: "danger", icon: "undo", onClick: async () => {
    const sel = $$("input[type=checkbox][value]", body).filter(x => x.checked).map(x => x.value);
    if (!sel.length) { toast("Choose at least one language", "warn"); return true; }
    const r = await POST("command", { name: "undo", paths, languages: sel });
    toast(`${r.queued} queued`, "ok");
  } }] });
}

function processDialog(paths, langs) {
  if (!paths.length) return toast("No files with subtitles here", "warn");
  const pre = new Set(S.settings.languageMode === "all" ? langs : langs.filter(l => S.settings.preferredLanguages.includes(l)));
  const body = h(`<div>
    <p>${paths.length === 1 ? esc(base(paths[0])) : paths.length + " files"}</p>
    <div class="check-list">${langs.map(l => `<label><input type="checkbox" value="${esc(l)}" ${pre.has(l) || pre.size === 0 ? "checked" : ""}> ${esc(langName(l))} <span class="faint">${esc(l)}</span></label>`).join("")}</div>
    <label style="display:flex;gap:8px;align-items:center;margin-top:12px"><input type="checkbox" id="pForce" checked> Do it again even if nothing changed</label>
    <h4 style="margin:16px 0 8px">Output</h4>${outputCards("pOut", S.settings.outputMode)}
    <p class="help">This starts right away, ahead of Mass Apply and scans.</p></div>`);
  let out = S.settings.outputMode;
  bindOutputCards(body, "pOut", v => out = v);
  modal({ title: "Process", body, wide: true, buttons: [{ label: "Cancel" }, { label: "Process", kind: "primary", icon: "play", onClick: async () => {
    const sel = $$("input[type=checkbox][value]", body).filter(x => x.checked).map(x => x.value);
    if (!sel.length) { toast("Choose at least one language", "warn"); return true; }
    const r = await POST("command", { name: "process", paths, languages: sel, force: $("#pForce", body).checked, output: out });
    toast(`${r.queued} queued`, "ok");
  } }] });
}

// ------------------------------------------------------------------ preview
function previewDialog(path, lang, langs) {
  const body = h(`<div><div class="filters"><select id="pvLang">${langs.map(l => `<option value="${esc(l)}" ${l === lang ? "selected" : ""}>${esc(langName(l))}</option>`).join("")}</select><span class="muted" id="pvInfo"></span></div>
    <canvas class="preview-canvas" id="pvCanvas"></canvas>
    <div class="legend"><span><i style="background:#4a5a8a"></i>Scene brightness (nits)</span><span><i style="background:#fff;border:1px solid #888"></i>Subtitle lines (their color)</span><span><i style="border:1px dashed #888"></i>Dark / bright scene levels</span></div>
    <div class="lines" id="pvLines"></div></div>`);
  modal({ title: "Preview · " + base(path), body, wide: true });
  const load = async () => {
    $("#pvLines", body).innerHTML = loading();
    let d;
    try { d = await GET(`preview?path=${encodeURIComponent(path)}&lang=${encodeURIComponent($("#pvLang", body).value)}`, { quiet: true }); }
    catch (e) { $("#pvLines", body).innerHTML = `<div class="muted" style="padding:20px">${esc(e.message)}</div>`; clearCanvas(); return; }
    $("#pvInfo", body).textContent = `${d.kind} · ${d.lines.length} lines`;
    drawPreview($("#pvCanvas", body), d);
    $("#pvLines", body).innerHTML = d.lines.map(([a, b, t, col, nits]) =>
      `<div><span class="t">${fmtT(a)}</span><span style="color:${col}" title="${nits} nits">${esc(t).replace(/\n/g, " / ")}</span></div>`).join("");
  };
  const clearCanvas = () => { const cv = $("#pvCanvas", body); cv.getContext("2d").clearRect(0, 0, cv.width, cv.height); };
  $("#pvLang", body).onchange = load;
  load();
}
const fmtT = s => { s = Math.floor(s); return `${Math.floor(s / 3600)}:${String(Math.floor(s % 3600 / 60)).padStart(2, "0")}:${String(s % 60).padStart(2, "0")}`; };
function drawPreview(cv, d) {
  const dpr = devicePixelRatio || 1, W = cv.clientWidth, H = cv.clientHeight;
  cv.width = W * dpr; cv.height = H * dpr;
  const g = cv.getContext("2d"); g.scale(dpr, dpr);
  const end = Math.max(d.curve.length ? d.curve[d.curve.length - 1][0] : 1, d.lines.length ? d.lines[d.lines.length - 1][1] : 1);
  const L = 44, R = 10, T = 10, B = 46, ph = H - T - B;
  const lo = Math.log10(0.01), hi = Math.log10(1000);
  const x = t => L + (W - L - R) * t / end, y = n => T + ph * (1 - (Math.log10(Math.max(n, 0.01)) - lo) / (hi - lo));
  g.fillStyle = "#0d0c12"; g.fillRect(0, 0, W, H);
  g.font = "11px sans-serif"; g.fillStyle = "#6f6b80"; g.strokeStyle = "#24222b"; g.lineWidth = 1;
  for (const n of [0.01, 0.1, 1, 10, 100, 1000]) { g.beginPath(); g.moveTo(L, y(n)); g.lineTo(W - R, y(n)); g.stroke(); g.fillText(n >= 1 ? n : n.toString(), 4, y(n) + 4); }
  g.beginPath(); g.moveTo(x(0), y(0.01));
  for (const [t, n] of d.curve) g.lineTo(x(t), y(n));
  g.lineTo(x(end), y(0.01)); g.closePath();
  const grad = g.createLinearGradient(0, T, 0, T + ph); grad.addColorStop(0, "rgba(120,140,210,.85)"); grad.addColorStop(1, "rgba(60,70,120,.35)");
  g.fillStyle = grad; g.fill();
  g.setLineDash([5, 4]); g.strokeStyle = "#888";
  for (const n of [d.darkNits, d.brightNits]) { g.beginPath(); g.moveTo(L, y(n)); g.lineTo(W - R, y(n)); g.stroke(); }
  g.setLineDash([]);
  for (const [a, b, , col] of d.lines) { g.fillStyle = col; g.fillRect(x(a), H - B + 8, Math.max(1.5, x(b) - x(a)), 16); }
  g.fillStyle = "#6f6b80";
  const step = end > 7200 ? 1800 : end > 1800 ? 600 : 120;
  for (let t = 0; t <= end; t += step) g.fillText(fmtT(t), x(t) - 14, H - 8);
}

// ------------------------------------------------------------------ mass apply
route(/^\/massapply$/, async (m, qs, gen) => {
  await loadSettings();
  const c = page(gen, [{ label: "Refresh", icon: "refresh", onClick: () => load() }, { label: "Scan Library", icon: "search", onClick: async () => { await POST("command", { name: "scan" }); toast("Library scan started - counts update when it finishes"); } }], loading());
  let stats = [], items = [], revision = 0;
  const st = { langs: new Set(), all: false, mode: "missing", kinds: new Set(["series", "movies"]), scope: "all", picked: new Set(), output: S.settings.massOutputMode || "external" };
  async function load() {
    const [ls, se, mo, status] = await Promise.all([GET("languages"), getLibrary("series", true).catch(() => []), getLibrary("movies", true).catch(() => []), GET("system/status")]);
    stats = ls; items = se.map(x => ({ ...x, kind: "series" })).concat(mo.map(x => ({ ...x, kind: "movies" }))).filter(x => x.withSubs);
    if (!st.langs.size && !st.all) (S.settings.preferredLanguages || []).forEach(l => st.langs.add(l));
    draw(status);
  }
  function draw(status) {
    c.innerHTML = `<h1 class="page-title">Mass Apply</h1>
      <div class="alert info">${icon("info")}<div>Mass Apply is for the subtitles you already had before Dimmarr. New downloads are dimmed by themselves.
      It works through the files quietly in the background, one after the other (Settings → Processing decides how).
      ${status.indexed ? `<br><span class="muted">${status.indexed} files indexed.</span>` : "<br><b>The library has not been indexed yet - run Scan Library first.</b>"}</div></div>
      <div class="card"><h3>1. Languages</h3>
        <label style="display:flex;gap:8px;align-items:center;margin-bottom:10px"><input type="checkbox" id="maAll" ${st.all ? "checked" : ""}> <b>All languages</b></label>
        <div class="table-wrap"><table class="t" data-cols="masslangs"><thead><tr><th style="width:40px"></th><th>Language</th><th data-col="files">Files with it</th><th data-col="dimmed">Dimmed</th><th data-col="older">Older settings</th></tr></thead>
        <tbody>${stats.map(s => `<tr><td><input type="checkbox" class="maLang" value="${esc(s.code)}" ${st.all || st.langs.has(s.code) ? "checked" : ""} ${st.all ? "disabled" : ""}></td>
          <td>${esc(s.name)} <span class="faint">${esc(s.code)}</span></td><td>${s.files}</td><td>${s.dimmed}</td><td>${s.outdated ? `<span class="label warn">${s.outdated}</span>` : "0"}</td></tr>`).join("") || '<tr><td colspan="5" class="muted">No subtitles found yet</td></tr>'}</tbody></table></div></div>
      <div class="card"><h3>2. What</h3><div class="radio-cards">
        ${[["missing", "Not dimmed yet", "Files that don't have a dimmed subtitle in the languages you chose."], ["outdated", "Older settings", "Files that were dimmed before you changed the Dimming settings."], ["all", "Everything again", "Every file, even if nothing changed. You rarely need this."], ["undo", "Undo dimming", "Take Dimmarr's work out again: its tracks and files are removed and overwritten originals come back from the backup."]]
          .map(([v, t, d]) => `<label class="${st.mode === v ? "sel" : ""}"><input type="radio" name="maMode" value="${v}" ${st.mode === v ? "checked" : ""}><span><b>${t}</b><span class="muted">${d}</span></span></label>`).join("")}</div></div>
      <div class="card" id="maOutCard" ${st.mode === "undo" ? "hidden" : ""}><h3>3. Output</h3>${outputCards("maOut", st.output)}</div>
      <div class="card"><h3>${st.mode === "undo" ? 3 : 4}. Where</h3>
        <div class="btn-row" style="margin-bottom:10px"><label style="display:flex;gap:6px;align-items:center"><input type="checkbox" class="maKind" value="series" ${st.kinds.has("series") ? "checked" : ""}> Series</label>
          <label style="display:flex;gap:6px;align-items:center"><input type="checkbox" class="maKind" value="movies" ${st.kinds.has("movies") ? "checked" : ""}> Movies</label></div>
        <div class="btn-row"><label style="display:flex;gap:6px;align-items:center"><input type="radio" name="maScope" value="all" ${st.scope === "all" ? "checked" : ""}> Whole library</label>
          <label style="display:flex;gap:6px;align-items:center"><input type="radio" name="maScope" value="pick" ${st.scope === "pick" ? "checked" : ""}> Only these:</label>
          <input type="search" id="maFind" placeholder="Filter titles" style="max-width:260px" ${st.scope === "pick" ? "" : "disabled"}></div>
        <div class="check-list" id="maPick" style="margin-top:10px;${st.scope === "pick" ? "" : "display:none"}"></div></div>
      <div class="card" style="display:flex;align-items:center;gap:16px;flex-wrap:wrap"><div style="flex:1"><b id="maCount">…</b> <span class="muted">files will be queued</span></div>
        <button class="btn primary" id="maGo">${icon(st.mode === "undo" ? "undo" : "wand")} ${st.mode === "undo" ? "Undo" : "Queue"}</button></div>`;
    bindOutputCards(c, "maOut", v => st.output = v);
    const pick = $("#maPick", c);
    const drawPick = () => {
      const f = ($("#maFind", c).value || "").toLowerCase();
      pick.innerHTML = items.filter(x => st.kinds.has(x.kind) && (!f || x.title.toLowerCase().includes(f))).map(x =>
        `<label><input type="checkbox" value="${esc(x.path)}" ${st.picked.has(x.path) ? "checked" : ""}> ${esc(x.title)} <span class="faint">${x.year || ""}</span></label>`).join("") || '<span class="muted">Nothing matches</span>';
    };
    drawPick();
    let preview = null;
    const refresh = debounce(async (req, version) => {
      if (version !== revision || gen !== GEN) return;
      const result = await POST("command", { name: "masspreview", ...req }, { quiet: true }).catch(() => null);
      if (version !== revision || gen !== GEN) return;
      if (!result?.previewToken) {
        $("#maCount", c).textContent = "Preview failed. Refresh to retry.";
        return;
      }
      preview = { ...result, req, version };
      $("#maCount", c).textContent = result.count;
      $("#maGo", c).disabled = !result.count;
    }, 250);
    function count() {
      const req = body();
      ++revision;
      preview = null;
      $("#maGo", c).disabled = true;
      $("#maCount", c).textContent = req ? "…" : "0";
      if (req) refresh(req, revision);
    }
    const body = () => {
      const langs = st.all ? ["all"] : Array.from(st.langs);
      if (!langs.length || !st.kinds.size) return null;
      if (st.scope === "pick" && !st.picked.size) return null;
      return { languages: langs, mode: st.mode, kinds: Array.from(st.kinds), scope: st.scope === "pick" ? Array.from(st.picked) : null, output: st.mode === "undo" ? null : st.output };
    };
    c.onchange = e => {
      const t = e.target;
      if (t.id === "maAll") { st.all = t.checked; $$(".maLang", c).forEach(x => { x.disabled = st.all; x.checked = st.all || st.langs.has(x.value); }); }
      else if (t.classList.contains("maLang")) t.checked ? st.langs.add(t.value) : st.langs.delete(t.value);
      else if (t.name === "maMode") { st.mode = t.value; return draw(status); }
      else if (t.classList.contains("maKind")) { t.checked ? st.kinds.add(t.value) : st.kinds.delete(t.value); drawPick(); }
      else if (t.name === "maScope") { st.scope = t.value; pick.style.display = st.scope === "pick" ? "" : "none"; $("#maFind", c).disabled = st.scope !== "pick"; }
      else if (t.closest("#maPick")) t.checked ? st.picked.add(t.value) : st.picked.delete(t.value);
      count();
    };
    $("#maFind", c).oninput = drawPick;
    $("#maGo", c).onclick = async () => {
      if (!preview?.count) return;
      const { req, count: n, version, previewToken } = preview;
      const msg = st.mode === "undo" ? `Undo dimming in ${n} files? Dimmarr removes its tracks and files and puts overwritten originals back, one file at a time in the background.`
        : `Queue ${n} files with the output "${OUTPUTS[st.output].label}"? They are worked through in the background. You can pause or clear the queue at any time.` +
          (st.output === "embedded" ? "\n\n⚠ " + OUTPUTS.embedded.warn : "");
      if (!(await confirmBox("Mass Apply", msg, st.mode === "undo" ? "Undo" : "Queue", st.mode === "undo" || st.output === "embedded" ? "danger" : "primary"))) return;
      if (gen !== GEN || version !== revision) return;
      $("#maGo", c).disabled = true;
      const r = await POST("command", { name: "massapply", ...req, previewToken }).catch(() => null);
      if (gen !== GEN || version !== revision) return;
      if (!r) return count();
      toast(`${r.queued} files queued`, "ok");
      navigate("/activity/queue");
    };
    count();
  }
  await load();
});

// ------------------------------------------------------------------ queue
route(/^\/activity\/queue$/, async (m, qs, gen) => {
  let selected = new Set(), data = null;
  const c = page(gen, [
    { label: "Refresh", icon: "refresh", onClick: () => load() },
    { id: "tbPause", label: "Pause Bulk", icon: "pause", onClick: async () => { await POST("queue/" + (data && data.bulkPaused ? "resume" : "pause")); await load(); } },
    "|",
    { label: "Remove Selected", icon: "trash", onClick: async () => { if (!selected.size) return toast("Select items first", "warn"); await DEL("queue?ids=" + Array.from(selected).join(",")); selected.clear(); await load(); } },
    { label: "Clear Bulk", icon: "x", onClick: async () => { if (await confirmBox("Clear queue", "Remove everything Mass Apply and scans put in the queue? New downloads stay.", "Clear")) { await POST("queue/clear", { bulkOnly: true }); await load(); } } },
  ], loading());
  async function load() {
    data = await GET("queue");
    const pb = $("#tbPause");
    if (!pb || !c.isConnected) return;
    pb.innerHTML = icon(data.bulkPaused ? "play" : "pause") + `<span>${data.bulkPaused ? "Resume Bulk" : "Pause Bulk"}</span>`;
    const waits = data.waiting.map(w => `<div>${icon("clock")} <b>${esc(w.worker)}</b>: ${esc(w.reason)}</div>`).join("");
    c.innerHTML = `${data.bulkPaused ? `<div class="alert warning">${icon("pause")}<div>Bulk work is paused. New downloads are still dimmed.</div></div>` : ""}
      ${data.items.some(it => it.state === "review") ? `<div class="alert warning">Older Mass Apply jobs with an unknown filter are on hold. Remove them and run Mass Apply again to confirm the languages.</div>` : ""}
      ${waits ? `<div class="alert info"><div>${waits}</div></div>` : ""}
      ${!data.items.length ? `<div class="empty">${icon("check")}<div>Queue is empty</div></div>` :
      `<div class="muted" style="margin-bottom:10px">${data.total} items${data.total > data.items.length ? `, showing the first ${data.items.length}` : ""}</div>
      <div class="table-wrap"><table class="t" data-cols="queue"><thead><tr><th style="width:36px"><input type="checkbox" id="qAll"></th><th data-col="status">Status</th><th>Title</th><th data-col="file" data-off>File</th><th data-col="folder" data-off>Folder</th><th data-col="source">Source</th><th data-col="output">Output</th><th data-col="langs">Languages</th><th data-col="added">Added</th></tr></thead><tbody>
      ${data.items.map(it => `<tr><td><input type="checkbox" class="qSel" value="${it.id}" ${selected.has(it.id) ? "checked" : ""}></td>
        <td class="nowrap">${it.state === "review" ? '<span class="label warn">Needs review</span>' : it.state === "processing" ? `<span class="label accent">Processing ${esc(dur(Date.now() / 1000 - it.started))}</span>` : it.state === "waiting" ? `<span class="label warn" title="Retry ${esc(ago(it.notbefore))}">Waiting</span>` : '<span class="label">Queued</span>'}</td>
        <td class="wrap" title="${esc(base(it.path))}">${esc(it.title || base(it.path))}</td><td class="wrap muted" style="font-size:12px">${esc(base(it.path))}</td><td class="wrap faint" style="font-size:12px">${esc(it.path.split("/").slice(0, -1).join("/"))}</td>
        <td class="nowrap">${esc(it.source)}${it.prio < 5 ? ' <span class="label info">priority</span>' : ""}</td>
        <td class="nowrap">${it.output ? `<span class="label outline">${esc(it.output === "undo" ? "Undo" : (OUTPUTS[it.output] || {}).label || it.output)}</span>` : ""}</td>
        <td>${(it.langs || ["auto"]).map(l => `<span class="lang-chip">${esc(l)}</span>`).join("")}${it.excluded.length ? " except " + esc(it.excluded.join(", ")) : ""}</td><td class="nowrap muted">${esc(ago(it.added))}</td></tr>`).join("")}
      </tbody></table></div>`}`;
    const all = $("#qAll", c);
    if (all) all.onchange = () => { $$(".qSel", c).forEach(x => { x.checked = all.checked; all.checked ? selected.add(+x.value) : selected.delete(+x.value); }); };
    $$(".qSel", c).forEach(x => x.onchange = () => x.checked ? selected.add(+x.value) : selected.delete(+x.value));
  }
  await load();
  every(5000, () => load().catch(() => {}));
});

// ------------------------------------------------------------------ history
const secs = s => s < 60 ? (s < 10 ? s.toFixed(1) : Math.round(s)) + "s" : dur(s);
function speed(length, took) {         // video length ÷ processing time, e.g. 300x
  if (!length || took == null) return "";
  const x = length / Math.max(took, 0.1);
  const t = x >= 100 ? Math.round(x).toLocaleString() : x >= 10 ? Math.round(x) : x.toFixed(1);
  return `<span class="speed ${x >= 100 ? "fast" : x < 5 ? "slow" : ""}" title="${esc(dur(length))} of video in ${esc(secs(took))}">${t}x</span>`;
}
const EVENTS = { processed: ["ok", "Dimmed"], unchanged: ["outline", "Unchanged"], skipped: ["warn", "Skipped"], failed: ["err", "Failed"], undone: ["outline", "Undone"] };
route(/^\/activity\/history$/, async (m, qs, gen) => {
  let pg = 1, ev = "", path = qs.get("path") || "";
  const c = page(gen, [{ label: "Refresh", icon: "refresh", onClick: () => load() }], loading());
  async function load() {
    const d = await GET(`history?page=${pg}&pageSize=50${ev ? "&event=" + ev : ""}${path ? "&path=" + encodeURIComponent(path) : ""}`);
    const pages = Math.max(1, Math.ceil(d.total / d.pageSize));
    c.innerHTML = `<div class="filters"><select id="hEv"><option value="">All events</option>${Object.entries(EVENTS).map(([k, [, l]]) => `<option value="${k}" ${ev === k ? "selected" : ""}>${l}</option>`).join("")}</select>
      ${path ? `<span class="chip">${esc(path)} <button id="hClr">×</button></span>` : ""}<span class="muted">${d.total} records</span></div>
      ${!d.records.length ? `<div class="empty">${icon("history")}<div>No history yet</div></div>` : `<div class="table-wrap"><table class="t" data-cols="history"><thead><tr>
        <th data-col="event">Event</th><th>Title</th><th data-col="file" data-off>File</th><th data-col="lang">Language</th><th data-col="source" data-off>Source</th><th data-col="output">Output</th>
        <th data-col="lines" data-off>Lines</th><th data-col="darkest" data-off>Darkest</th><th data-col="bright" data-off>Bright</th>
        <th data-col="length">Length</th><th data-col="took" title="Total processing time">Took</th><th data-col="speed" title="Video length ÷ processing time">Speed</th>
        <th data-col="measure" data-off title="Time spent measuring brightness (empty: measured before)">Measuring</th>
        <th data-col="details">Details</th><th data-col="date">Date</th></tr></thead><tbody>
      ${d.records.map(r => { const [cls, lab] = EVENTS[r.event] || ["", r.event]; const dt = r.detail || {};
        const det = r.event === "failed" ? esc(dt.error || "") : r.event === "skipped" ? esc(dt.reason || "") : dt.what ? esc(dt.what) :
          dt.lines != null ? `${dt.lines} lines · ${dt.darkest} darkest · ${dt.bright} bright · from ${esc(dt.source || "")}` : "";
        const took = dt.seconds != null ? Number(dt.seconds) : null;
        return `<tr><td class="nowrap"><span class="label ${cls}">${lab}</span></td><td class="wrap" title="${esc(base(r.path))}">${esc(r.title || base(r.path))}</td><td class="wrap muted" style="font-size:12px">${esc(base(r.path))}</td><td>${r.lang ? `<span class="lang-chip" title="${esc(langName(r.lang))}">${esc(r.lang)}</span>` : ""}</td>
          <td class="nowrap">${esc(r.source)}</td><td class="nowrap">${dt.output ? esc((OUTPUTS[dt.output] || {}).label || dt.output) : ""}</td>
          <td class="num">${dt.lines ?? ""}</td><td class="num">${dt.darkest ?? ""}</td><td class="num">${dt.bright ?? ""}</td>
          <td class="nowrap muted">${dt.duration ? esc(dur(dt.duration)) : ""}</td><td class="nowrap">${took != null ? esc(secs(took)) : ""}</td>
          <td class="nowrap">${speed(dt.duration, took)}</td><td class="nowrap muted">${dt.measureSeconds != null ? esc(secs(dt.measureSeconds)) + " · " + speed(dt.duration, dt.measureSeconds) : ""}</td>
          <td class="wrap muted" style="max-width:420px">${det}</td><td class="nowrap muted" title="${esc(when(r.ts))}">${esc(ago(r.ts))}</td></tr>`; }).join("")}
      </tbody></table></div>
      <div class="pager"><button class="btn small" id="hPrev" ${pg <= 1 ? "disabled" : ""}>‹</button> Page ${pg} of ${pages} <button class="btn small" id="hNext" ${pg >= pages ? "disabled" : ""}>›</button></div>`}`;
    $("#hEv", c).onchange = e => { ev = e.target.value; pg = 1; load(); };
    if ($("#hClr", c)) $("#hClr", c).onclick = () => navigate("/activity/history", true);
    if ($("#hPrev", c)) { $("#hPrev", c).onclick = () => { pg--; load(); }; $("#hNext", c).onclick = () => { pg++; load(); }; }
  }
  await load();
});

// ------------------------------------------------------------------ settings
function visible(f, vals) {
  if (f.advanced && !vals.showAdvanced) return false;
  if (!f.showIf) return true;
  return Object.entries(f.showIf).every(([k, v]) => Array.isArray(v) ? v.includes(vals[k]) : vals[k] === v);
}
function formRow(f, input, cls = "") {
  // label | input | "?" - the help marks line up in their own column on the right
  const row = h(`<div class="form-row ${cls}"><label>${esc(f.label)}${f.experimental ? ' <span class="exp" title="New and not tried on many setups yet. Read the ? before you turn it on.">Experimental</span>' : ""}</label></div>`);
  input.classList.add("fv");
  row.appendChild(input);
  if (f.details) row.appendChild(h(`<div class="qcell"><span class="q" tabindex="0" role="button" aria-label="More about ${esc(f.label)}" data-tip="${esc(f.details)}" data-tip-title="${esc(f.label)}">?</span></div>`));
  return row;
}

// column chooser: any <table data-cols="id"> whose <th data-col="x"> may be hidden (data-off = hidden by default)
const colStore = id => { try { const v = JSON.parse(localStorage.getItem("dimmarr.cols." + id)); return Array.isArray(v) ? new Set(v) : null; } catch { return null; } };
function hiddenCols(table) {
  return colStore(table.dataset.cols) || new Set($$("th[data-col][data-off]", table).map(t => t.dataset.col));
}
function applyCols(table) {
  if (!table.tHead || !table.tHead.rows.length) return;
  const hid = hiddenCols(table), ths = [...table.tHead.rows[0].cells];
  ths.forEach((th, i) => {
    const off = !!th.dataset.col && hid.has(th.dataset.col);
    th.style.display = off ? "none" : "";
    for (const tb of table.tBodies) for (const tr of tb.rows) if (tr.cells.length === ths.length) tr.cells[i].style.display = off ? "none" : "";
  });
  let btn = $(".cols-btn", table.tHead);
  const last = ths.filter(th => th.style.display !== "none").pop();
  if (!btn) {
    btn = h(`<button class="cols-btn" title="Choose columns" aria-label="Choose columns">${icon("sliders")}</button>`);
    btn.onclick = e => { e.stopPropagation(); colsMenu(btn, table); };
  }
  if (last && btn.parentNode !== last) last.appendChild(btn);
}
function colsMenu(anchor, table) {
  $$(".popmenu").forEach(x => x.remove());
  const id = table.dataset.cols, hid = hiddenCols(table);
  const cols = $$("th[data-col]", table).map(th => [th.dataset.col, th.dataset.label || th.textContent.trim()]);
  const r = anchor.getBoundingClientRect();
  const m = h(`<div class="popmenu card cols-menu" style="position:fixed;z-index:40;top:${r.bottom + 6}px;left:${Math.max(8, Math.min(r.right - 220, innerWidth - 228))}px">
    <div class="cols-title">Columns</div>${cols.map(([k, l]) => `<label><input type="checkbox" value="${esc(k)}" ${hid.has(k) ? "" : "checked"}> ${esc(l)}</label>`).join("")}
    <button class="btn small" id="colsReset">Reset</button></div>`);
  m.onclick = e => e.stopPropagation();
  m.onchange = () => {
    const off = $$("input", m).filter(x => !x.checked).map(x => x.value);
    try { localStorage.setItem("dimmarr.cols." + id, JSON.stringify(off)); } catch {}
    $$(`table[data-cols="${id}"]`).forEach(applyCols);
  };
  $("#colsReset", m).onclick = () => {
    try { localStorage.removeItem("dimmarr.cols." + id); } catch {}
    $$(`table[data-cols="${id}"]`).forEach(applyCols);
    const d = hiddenCols(table); $$("input", m).forEach(x => x.checked = !d.has(x.value));
  };
  document.body.appendChild(m);
  setTimeout(() => document.addEventListener("click", () => m.remove(), { once: true }));
}
// tables are re-rendered often: keep their column choice applied
new MutationObserver(() => { if (!applyCols.pending) { applyCols.pending = requestAnimationFrame(() => { applyCols.pending = 0; $$("table[data-cols]").forEach(applyCols); }); } })
  .observe(document.documentElement, { childList: true, subtree: true });

// tooltips: any element with data-tip (hover, keyboard focus, or tap)
(() => {
  const tip = document.createElement("div");
  tip.className = "tooltip"; tip.setAttribute("role", "tooltip");
  let cur = null;
  const show = el => {
    cur = el;
    tip.innerHTML = (el.dataset.tipTitle ? `<b>${esc(el.dataset.tipTitle)}</b>` : "") + `<div>${esc(el.dataset.tip)}</div>`;
    document.body.appendChild(tip);
    const r = el.getBoundingClientRect(), w = Math.min(380, innerWidth - 24);
    tip.style.maxWidth = w + "px";
    const tw = tip.offsetWidth, th = tip.offsetHeight;
    let left = Math.min(Math.max(12, r.left + r.width / 2 - tw / 2), innerWidth - tw - 12);
    let top = r.bottom + 10, below = true;
    if (top + th > innerHeight - 12 && r.top - th - 10 > 12) { top = r.top - th - 10; below = false; }
    tip.style.left = left + "px"; tip.style.top = top + "px";
    tip.style.setProperty("--ax", (r.left + r.width / 2 - left) + "px");
    tip.classList.toggle("above", !below);
    requestAnimationFrame(() => tip.classList.add("on"));
  };
  const hide = () => { cur = null; tip.classList.remove("on"); tip.remove(); };
  document.addEventListener("mouseover", e => { const el = e.target.closest("[data-tip]"); if (el && el !== cur) show(el); else if (!el && cur && !e.target.closest(".tooltip")) hide(); });
  document.addEventListener("focusin", e => { const el = e.target.closest("[data-tip]"); if (el) show(el); });
  document.addEventListener("focusout", e => { if (e.target.closest("[data-tip]")) hide(); });
  document.addEventListener("click", e => { const el = e.target.closest("[data-tip]"); if (el) { e.preventDefault(); cur === el ? hide() : show(el); } else if (cur) hide(); });
  document.addEventListener("keydown", e => { if (e.key === "Escape" && cur) hide(); });
  addEventListener("scroll", () => cur && hide(), true);
})();

function fieldInput(f, value, onChange) {
  const w = h(`<div></div>`);
  const t = f.type;
  if (t === "bool") {
    w.appendChild(h(`<label class="switch"><input type="checkbox" ${value ? "checked" : ""}><span></span></label>`));
    $("input", w).onchange = e => onChange(e.target.checked);
  } else if (t === "select") {
    const s = h(`<select>${f.options.map(([v, l]) => `<option value="${esc(v)}" ${v === value ? "selected" : ""}>${esc(l)}</option>`).join("")}</select>`);
    s.onchange = () => onChange(s.value); w.appendChild(s);
  } else if (t === "number") {
    const g = h(`<div class="input-group"><input type="number" ${f.min != null ? `min="${f.min}"` : ""} ${f.max != null ? `max="${f.max}"` : ""} step="${f.step || 1}" value="${esc(value)}">${f.unit ? `<span class="unit">${esc(f.unit)}</span>` : ""}</div>`);
    $("input", g).oninput = e => onChange(e.target.value === "" ? f.default : Number(e.target.value)); w.appendChild(g);
  } else if (t === "color" && f.mono) {     // a gray: one slider from black to white
    const level = v => Math.max(...[1, 3, 5].map(i => parseInt(v.slice(i, i + 2), 16)));
    const hex = n => "#" + n.toString(16).padStart(2, "0").toUpperCase().repeat(3);
    const g = h(`<div class="color-input"><span class="swatch" style="background:${esc(value)}"></span><input type="range" min="0" max="255" value="${level(value)}" aria-label="${esc(f.label)}"><input type="text" value="${esc(value)}" maxlength="7"></div>`);
    const [sw, sl, tx] = [$(".swatch", g), ...$$("input", g)];
    const set = (v, from) => { sw.style.background = v; if (from !== sl) sl.value = level(v); if (from !== tx) tx.value = v; onChange(v); };
    sl.oninput = () => set(hex(Number(sl.value)), sl);
    tx.oninput = () => { if (/^#[0-9a-f]{6}$/i.test(tx.value)) set(hex(level(tx.value)), null); };
    w.appendChild(g);
  } else if (t === "color") {
    const g = h(`<div class="color-input"><input type="color" value="${esc(value)}"><input type="text" value="${esc(value)}" maxlength="7"></div>`);
    const [cp, tx] = $$("input", g);
    cp.oninput = () => { tx.value = cp.value.toUpperCase(); onChange(tx.value); };
    tx.oninput = () => { if (/^#[0-9a-f]{6}$/i.test(tx.value)) { cp.value = tx.value; onChange(tx.value.toUpperCase()); } };
    w.appendChild(g);
  } else if (t === "tags") {
    const sf = f.key === "subtitleFolders" && S.derived.subtitleFolders;
    const locked = !sf ? [] : [
      ...(sf.bazarrMode === "current" ? [["Next to the video", "Bazarr saves subtitles next to the video (Bazarr → Settings → Subtitles)"]] : []),
      ...sf.bazarr.map(x => [x, "From Bazarr's subtitle folder setting - change it in Bazarr"]),
      ...sf.learned.filter(x => !sf.bazarr.includes(x)).map(x => [x, "Seen in Bazarr's history"])];
    w.appendChild(chipsInput(value || [], onChange, null, locked));
  } else if (t === "languages") {
    w.appendChild(chipsInput(value || [], onChange, S.languages));
  } else if (t === "folders" || t === "mappings") {
    w.appendChild(rowsInput(t, value || [], onChange));
  } else if (t === "apikey") {
    const g = h(`<div class="input-group"><input type="text" readonly value="${esc(value)}" class="mono"><button class="btn" title="Copy">${icon("copy")}</button><button class="btn" title="Regenerate">${icon("refresh")}</button></div>`);
    const [cp, rg] = $$("button", g);
    cp.onclick = () => { navigator.clipboard.writeText($("input", g).value).then(() => toast("API key copied", "ok"), () => { $("input", g).select(); }); };
    rg.onclick = async () => {
      if (!(await confirmBox("Regenerate API key", "The old key stops working. Sonarr and Radarr can't reach Dimmarr until you press Add to Sonarr / Radarr again in Connections.", "Regenerate"))) return;
      const r = await POST("settings/apikey"); D.apiKey = r.apiKey; $("input", g).value = r.apiKey; S.settings.apiKey = r.apiKey; toast("New API key saved", "ok");
    };
    w.appendChild(g);
  } else {
    const i = h(`<input type="${t === "password" ? "password" : t === "time" ? "time" : "text"}" value="${esc(value)}" ${t === "password" ? 'autocomplete="new-password"' : ""}>`);
    if (t === "password") i.onfocus = () => { if (i.value === "********") i.value = ""; };
    i.oninput = () => onChange(i.value); w.appendChild(i);
  }
  if (f.help) w.appendChild(h(`<div class="help">${esc(f.help)}</div>`));
  return w;
}
function chipsInput(list, onChange, options, locked = []) {
  list = list.slice();
  const box = h(`<div class="chips"></div>`);
  const draw = () => {
    box.innerHTML = "";
    for (const [label, tip] of locked)
      box.appendChild(h(`<span class="chip locked" title="${esc(tip)}">${icon("lock")} ${esc(label)} <span class="faint">Bazarr</span></span>`));
    list.forEach((v, i) => {
      const ch = h(`<span class="chip ${options ? "handle" : ""}" draggable="${options ? "true" : "false"}" title="${options ? "Drag to reorder" : ""}">${options ? `<b>${i + 1}.</b> ` : ""}${esc(options ? (S.langName[v] || v) : v)}<button title="Remove">×</button></span>`);
      $("button", ch).onclick = () => { list.splice(i, 1); onChange(list.slice()); draw(); };
      if (options) {
        ch.ondragstart = e => e.dataTransfer.setData("text/plain", String(i));
        ch.ondragover = e => e.preventDefault();
        ch.ondrop = e => { e.preventDefault(); const from = +e.dataTransfer.getData("text/plain"); const [x] = list.splice(from, 1); list.splice(i, 0, x); onChange(list.slice()); draw(); };
      }
      box.appendChild(ch);
    });
    if (options) {
      const s = h(`<select><option value="">Add language…</option>${options.filter(o => !list.includes(o.code)).map(o => `<option value="${o.code}">${esc(o.name)}</option>`).join("")}</select>`);
      s.onchange = () => { if (s.value) { list.push(s.value); onChange(list.slice()); draw(); } };
      box.appendChild(s);
    } else {
      const i = h(`<input type="text" placeholder="Type and press Enter">`);
      const add = () => { const v = i.value.trim().replace(/,$/, ""); if (v && !list.includes(v)) { list.push(v); onChange(list.slice()); draw(); $("input", box).focus(); } else i.value = ""; };
      i.onkeydown = e => { if (e.key === "Enter" || e.key === ",") { e.preventDefault(); add(); } else if (e.key === "Backspace" && !i.value && list.length) { list.pop(); onChange(list.slice()); draw(); $("input", box).focus(); } };
      i.onblur = () => { if (i.value.trim()) add(); };
      box.appendChild(i);
    }
  };
  draw();
  return box;
}
function folderPicker(start, title = "Choose a Folder") {
  return new Promise(resolve => {
    let cur = start || "/";
    const body = h(`<div class="picker"><div class="input-group"><input type="text" class="mono" id="fpPath"><button class="btn" id="fpGo" title="Go">${icon("chevron")}</button></div>
      <div class="picker-list" id="fpList"></div><p class="help">These are the folders as Dimmarr sees them. In Docker, that is the right-hand side of your volume lines.</p></div>`);
    const list = $("#fpList", body), inp = $("#fpPath", body);
    const go = async p => {
      list.innerHTML = loading();
      let d;
      try { d = await GET("filesystem?path=" + encodeURIComponent(p), { quiet: true }); } catch (e) { list.innerHTML = `<div class="muted">${esc(e.message)}</div>`; return; }
      cur = d.path; inp.value = d.path;
      list.innerHTML = (d.parent ? `<div class="picker-item" data-p="${esc(d.parent)}">${icon("back")} ..</div>` : "") +
        d.dirs.map(x => `<div class="picker-item" data-p="${esc(x.path)}">${icon("folder")} ${esc(x.name)}</div>`).join("") +
        (d.error ? `<div class="muted">${esc(d.error)}</div>` : !d.dirs.length ? '<div class="muted" style="padding:8px">No folders here</div>' : "");
    };
    list.onclick = e => { const it = e.target.closest(".picker-item"); if (it) go(it.dataset.p); };
    $("#fpGo", body).onclick = () => go(inp.value);
    inp.onkeydown = e => { if (e.key === "Enter") go(inp.value); };
    modal({ title, body, onClose: () => resolve(null), buttons: [{ label: "Cancel" },
      { label: "Choose", kind: "primary", icon: "check", onClick: c => { resolve(inp.value || cur); c(); } }] });
    go(cur);
  });
}

function rowsInput(kind, rows, onChange) {
  rows = rows.map(r => ({ ...r }));
  const wrap = h(`<div></div>`);
  const draw = () => {
    wrap.innerHTML = "";
    const t = h(`<table class="list-table"><tbody></tbody></table>`);
    rows.forEach((r, i) => {
      const tr = kind === "folders"
        ? h(`<tr><td><div class="input-group"><input type="text" value="${esc(r.path)}" placeholder="/data/tv"><button class="btn browse" title="Browse">${icon("folder")}</button></div></td><td style="width:130px"><select><option value="series" ${r.type === "series" ? "selected" : ""}>Series</option><option value="movies" ${r.type === "movies" ? "selected" : ""}>Movies</option></select></td><td style="width:44px"><button class="btn small" title="Remove">${icon("trash")}</button></td></tr>`)
        : h(`<tr><td><input type="text" value="${esc(r.remote)}" placeholder="Path in the app, e.g. /tv"></td><td style="width:24px;text-align:center" class="muted">→</td><td><div class="input-group"><input type="text" value="${esc(r.local)}" placeholder="Path for Dimmarr, e.g. /data/tv"><button class="btn browse" title="Browse">${icon("folder")}</button></div></td><td style="width:44px"><button class="btn small" title="Remove">${icon("trash")}</button></td></tr>`);
      const ins = $$("input", tr);
      if (kind === "folders") { ins[0].oninput = () => { r.path = ins[0].value; onChange(rows); }; $("select", tr).onchange = e => { r.type = e.target.value; onChange(rows); }; }
      else { ins[0].oninput = () => { r.remote = ins[0].value; onChange(rows); }; ins[1].oninput = () => { r.local = ins[1].value; onChange(rows); }; }
      $("button[title=Remove]", tr).onclick = () => { rows.splice(i, 1); onChange(rows); draw(); };
      $("button.browse", tr).onclick = async () => {
        const inp = ins[ins.length - 1];
        const p = await folderPicker(inp.value || "/");
        if (p) { inp.value = p; inp.dispatchEvent(new Event("input")); }
      };
      $("tbody", t).appendChild(tr);
    });
    wrap.appendChild(t);
    const add = h(`<button class="btn small">${icon("plus")} Add</button>`);
    add.onclick = async () => {
      if (kind !== "folders") { rows.push({ remote: "", local: "" }); onChange(rows); draw(); return; }
      const p = await folderPicker(rows.length ? rows[rows.length - 1].path.replace(/\/[^/]*$/, "") || "/" : "/", "Add a Library Folder");
      if (!p) return;
      if (rows.some(r => r.path === p)) return toast("That folder is already in the list", "warn");
      rows.push({ path: p, type: /movie|film/i.test(p) ? "movies" : "series" }); onChange(rows); draw();
    };
    wrap.appendChild(add);
  };
  draw();
  return wrap;
}

// dimming preview (same math as the server)
function rgb(hx) { return [1, 3, 5].map(i => parseInt(hx.substr(i, 2), 16)); }
function levelFor(n, v) {
  const lo0 = Math.max(...rgb(v.darkColor)), lo = 255 - lo0 < 16 ? 0 : lo0, hi = 255;
  if (n >= v.brightNits) return [hi, lo, hi]; if (n <= v.darkNits) return [lo, lo, hi];
  let f = v.curve === "linear" ? (n - v.darkNits) / (v.brightNits - v.darkNits) : (Math.log(n) - Math.log(v.darkNits)) / (Math.log(v.brightNits) - Math.log(v.darkNits));
  if (v.curve === "gamma") f = Math.pow(f, Math.max(.05, v.gamma));
  return [Math.round(lo + f * (hi - lo)), lo, hi];
}
function colorFor(n, v) {
  const [l, lo, hi] = levelFor(n, v), t = hi === lo ? 1 : (l - lo) / (hi - lo), d = rgb(v.darkColor), b = rgb(v.brightColor);
  return "#" + d.map((x, i) => Math.round(x + t * (b[i] - x)).toString(16).padStart(2, "0")).join("").toUpperCase();
}
// a dark and a bright scene with a line in the chosen color: follows the slider while it is dragged
const SCENES = { darkColor: ["preview-dark.jpg", "A line in a dark scene looks like this."],
                 brightColor: ["preview-bright.jpg", "A line in a bright scene looks like this."] };
function colorWarning(key, v) {
  const lv = hx => Math.max(...rgb(hx)), d = lv(v.darkColor), b = lv(v.brightColor);
  if (key === "darkColor") return d < 48 ? "This is very dark. On many screens the lines will be hard to read, above all when the room isn't completely dark." : "";
  if (b <= d) return "The brightest color is darker than the darkest one: lines would get darker as the scene gets brighter.";
  return b < 128 ? "This is dark for a bright scene. Lines will be hard to read in daylight shots." : "";
}
function sceneRow(key, vals) {
  const [img, text] = SCENES[key];
  return h(`<div class="form-row scene-row" data-scene="${key}"><label></label><div class="fv">
    <div class="scene" style="background-image:url('${BASE}/static/${img}')"><span class="scene-sub">${esc(text)}</span></div>
    <div class="alert warning scene-warn" hidden>${icon("alert")}<div></div></div>
    <div class="help">${key === "darkColor" ? "On a TV in a dark room the line looks brighter than on this page. " : ""}Picture: Sintel, © Blender Foundation, CC BY 3.0.</div></div></div>`);
}
function updateScenes(c, vals) {
  for (const row of $$(".scene-row", c)) {
    const key = row.dataset.scene, sub = $(".scene-sub", row), warn = $(".scene-warn", row), msg = colorWarning(key, vals);
    sub.style.color = vals[key]; sub.style.fontWeight = vals.bold ? 700 : 400;
    warn.hidden = !msg; $("div", warn).textContent = msg;
  }
}
function dimmingDemo(vals) {
  const samples = [[0.05, "Pitch black corridor"], [0.15, "Night, one lamp"], [0.5, "Dim room"], [2, "Evening interior"], [8, "Daylight interior"], [50, "Bright exterior"]];
  return `<div class="card"><h3>Preview</h3><div style="background:#0b0b0f;border-radius:6px;padding:14px 18px">${samples.map(([n, t]) =>
    `<div style="display:flex;gap:16px;align-items:center;padding:4px 0"><span class="mono" style="color:#6f6b80;width:90px">${n} nits</span><span style="color:${colorFor(n, vals)};font-weight:${vals.bold ? 700 : 400};font-size:18px">${esc(t)}</span><span class="mono faint">${colorFor(n, vals)}</span></div>`).join("")}
    <div class="swatch-bar" style="margin-top:10px;background:linear-gradient(90deg, ${[0.01, 0.05, 0.15, 0.3, 0.6, 1.2, 2.5, 5, 8, 20].map(n => colorFor(n, vals)).join(",")})"></div></div>
    <p class="help">This is the color a line gets in a scene of that brightness.</p></div>`;
}

route(/^\/settings\/(media|subtitles|dimming|processing|general|ui)$/, async (m, qs, gen) => {
  await loadSettings(true);
  const sec = S.schema.sections.find(s => s.id === m[1]);
  let vals = JSON.parse(JSON.stringify(S.settings)), dirty = {};
  const c = page(gen, [
    { id: "tbSave", label: "Save", icon: "save", disabled: true, disabledAfter: true, onClick: async () => {
      const r = await PUT("settings", dirty);
      const oldFp = S.fp;
      S.settings = r.values; S.fp = r.styleFingerprint; vals = JSON.parse(JSON.stringify(S.settings)); dirty = {};
      if (sec.id === "ui") { localStorage.setItem("dimmarr.theme", vals.theme); applyTheme(vals.theme); }
      toast("Settings saved", "ok"); draw();
      if (oldFp !== r.styleFingerprint) {     // the look changed: what is already dimmed still has the old one
        const req = { languages: ["all"], mode: "outdated" };
        const { count: n, previewToken } = await POST("command", { name: "masspreview", ...req }).catch(() => ({}));
        if (!n || !previewToken || gen !== GEN) return;
        const later = "They keep their old look until you run Mass Apply → 'Older settings'.";
        if (await confirmBox("Update dimmed subtitles?", `${n} dimmed ${n === 1 ? "video still has" : "videos still have"} the old look. Update ${n === 1 ? "it" : "them"} now?\n\nThis runs in the background. A subtitle file takes a moment; a subtitle inside a video means that video is written again, which takes longer.`, "Update", "primary")) {
          if (gen !== GEN) return;
          const q = await POST("command", { name: "massapply", ...req, previewToken }).catch(() => null);
          if (!q) return;
          toast(`${q.queued} ${q.queued === 1 ? "video" : "videos"} queued`, "ok");
        } else toast(later, "warn", 9000);
      }
    } },
    "->",
    { id: "tbAdv", label: vals.showAdvanced ? "Hide Advanced" : "Show Advanced", icon: "sliders", on: vals.showAdvanced, onClick: async el => {
      const r = await PUT("settings", { showAdvanced: !S.settings.showAdvanced }); S.settings.showAdvanced = r.values.showAdvanced; vals.showAdvanced = r.values.showAdvanced;
      el.innerHTML = icon("sliders") + `<span>${vals.showAdvanced ? "Hide Advanced" : "Show Advanced"}</span>`; el.classList.toggle("on", vals.showAdvanced); draw();
    } },
  ]);
  canLeave = () => !Object.keys(dirty).length || window.confirm("Discard unsaved settings?");
  onLeave(() => { canLeave = () => true; });
  const leave = e => { if (Object.keys(dirty).length) { e.preventDefault(); e.returnValue = ""; } };
  window.addEventListener("beforeunload", leave); onLeave(() => window.removeEventListener("beforeunload", leave));
  function draw() {
    c.innerHTML = "";
    const fs = h(`<fieldset><legend>${esc(sec.title)}</legend></fieldset>`);
    for (const f of sec.fields) {
      if (!visible(f, vals)) continue;
      const row = formRow(f, fieldInput(f, vals[f.key], v => {
        vals[f.key] = v;
        if (JSON.stringify(v) === JSON.stringify(S.settings[f.key])) delete dirty[f.key];
        else dirty[f.key] = v;
        $("#tbSave").disabled = !Object.keys(dirty).length;
        if (sec.fields.some(x => x.showIf && Object.keys(x.showIf).includes(f.key)) || ["outputFormat"].includes(f.key)) draw();
        if (sec.id === "dimming") { const d = $("#dimDemo", c); if (d) d.innerHTML = dimmingDemo(vals); updateScenes(c, vals); }
      }), f.advanced ? "adv" : "");
      fs.appendChild(row);
      if (SCENES[f.key]) fs.appendChild(sceneRow(f.key, vals));
    }
    c.appendChild(fs);
    updateScenes(c, vals);
    if (sec.id === "dimming") c.appendChild(h(`<div id="dimDemo">${dimmingDemo(vals)}</div>`));
    if (sec.id === "subtitles") c.appendChild(h(`<div class="alert info">${icon("info")}<div>Text subtitles are dimmed line by line: SRT, ASS, WebVTT and MP4 text, as a file or inside the video. The picture subtitles of Blu-ray discs (PGS) can be darkened too (experimental), see Dim Picture Subtitles below. DVD subtitles (VobSub) can't.</div></div>`));
    if (sec.id === "general") c.appendChild(h(`<div class="alert info">${icon("info")}<div>Bind Address, Port and URL Base take effect after a restart (System → Status → Restart).</div></div>`));
  }
  draw();
});

// ------------------------------------------------------------------ connections
const CONN_INFO = {
  sonarr: "Your series with their posters. New episodes are dimmed as soon as Sonarr imports them.",
  radarr: "Your movies with their posters. New movies are dimmed as soon as Radarr imports them.",
  bazarr: "Every subtitle Bazarr downloads is dimmed, wherever Bazarr saves it.",
  plex: "Plex shows the dimmed subtitle right away and switches to it for you. Subtitles you download in Plex are dimmed too. Dimmarr also waits while Plex is busy and never touches a file that is being played.",
  jellyfin: "Jellyfin shows the dimmed subtitle within a minute. Dimmarr also waits while Jellyfin is busy and never touches a file that is being played.",
  emby: "Emby shows the dimmed subtitle right away. Dimmarr also waits while Emby is busy and never touches a file that is being played.",
  notify: "A message on Discord, ntfy or your own webhook when a file fails, a connection breaks or a new version is out.",
};
route(/^\/settings\/connections$/, async (m, qs, gen) => {
  await loadSettings(true);
  const c = page(gen, [{ label: "Test All", icon: "refresh", onClick: async () => { for (const k of Object.keys(CONN_INFO)) if (k !== "notify" && S.settings.connections[k].enabled) { const r = await POST("connections/test", { kind: k }); toast(`${k}: ${r.message}`, r.ok ? "ok" : "err"); } draw(); } }]);
  async function draw() {
    const state = await GET("connections/state").catch(() => ({}));
    c.innerHTML = `<fieldset><legend>Connections</legend></fieldset>
      <div class="alert info">${icon("info")}<div>You don't need any of these. Without them, Dimmarr looks through your library folders on a schedule.
      With them, a new download is dimmed within seconds and Plex shows the dimmed subtitle right away.</div></div><div class="conn-grid"></div>`;
    const grid = $(".conn-grid", c);
    for (const [k, info] of Object.entries(CONN_INFO)) {
      const conf = S.settings.connections[k], st = k === "notify" ? { ok: true, message: "" } : state[k];
      const dot = !conf.enabled ? "" : st ? (st.ok ? "ok" : "err") : "warn";
      const card = h(`<div class="conn"><div class="name"><span class="dot ${dot}"></span>${esc(S.schema.connections[k].title)}</div>
        <div class="desc">${esc(info)}</div><div>${conf.enabled ? `<span class="label ${st && st.ok ? "ok" : st ? "err" : "warn"}">${esc(st ? (st.ok ? (k === "notify" ? "On" : "Connected") : "Error") : "Not tested")}</span> <span class="muted" style="font-size:12px">${esc(st ? st.message : "")}</span>` : '<span class="label outline">Disabled</span>'}</div></div>`);
      card.onclick = () => connDialog(k, draw);
      grid.appendChild(card);
    }
  }
  draw();
});
function connDialog(kind, after) {
  const sch = S.schema.connections[kind];
  const vals = JSON.parse(JSON.stringify(S.settings.connections[kind]));
  const body = h(`<div></div>`);
  const draw = () => {
    body.innerHTML = `<p class="muted">${esc(CONN_INFO[kind])}</p>`;
    for (const f of sch.fields) {
      const row = formRow(f, fieldInput(f, vals[f.key], v => { vals[f.key] = v; }));
      body.appendChild(row);
    }
    if (kind === "sonarr" || kind === "radarr") {
      const app = sch.title;
      const row = h(`<div class="card" style="margin-top:14px"><h3>Tell Dimmarr right away</h3><p class="muted" style="margin-top:0">This adds a webhook to ${app}, so ${app} tells Dimmarr the moment it imports, upgrades, renames or deletes a file. Enter the address ${app} can reach Dimmarr at.</p>
        <div class="input-group"><input type="text" id="whUrl" value="${esc(location.origin + BASE)}"><button class="btn" id="whBtn">${icon("link")} Add to ${app}</button></div></div>`);
      $("#whBtn", row).onclick = async () => {
        const r = await POST(`connections/${kind}/webhook`, { url: $("#whUrl", row).value, values: vals });
        toast(`Webhook ${r.message}`, "ok");
      };
      body.appendChild(row);
    }
    if (kind === "bazarr") {
      body.appendChild(h(`<div class="card" style="margin-top:14px"><h3>Optional: no waiting at all</h3><p class="muted" style="margin-top:0">You don't need this; Dimmarr already checks what Bazarr downloaded every minute. If you want a new subtitle dimmed the second it arrives, add this command in Bazarr under Settings → Subtitles → Custom Post-Processing:</p>
        <code style="display:block;padding:10px;background:var(--input);border-radius:5px;word-break:break-all">curl -s -X POST "${esc(location.origin + BASE)}/api/v1/webhook/bazarr?apikey=${esc(D.apiKey)}" --data-urlencode "video={{episode}}"</code></div>`));
    }
    if (kind === "plex") {
      body.appendChild(h(`<div class="help" style="margin-top:10px">Finding your token: open any item in Plex Web → ⋯ → Get Info → View XML; the address ends with <code>X-Plex-Token=…</code>.</div>`));
    }
  };
  draw();
  modal({ title: sch.title, body, buttons: [
    { label: "Test", left: true, onClick: async () => { const r = await POST("connections/test", { kind, values: vals }); toast(r.message, r.ok ? "ok" : "err", 7000); return true; } },
    { label: "Cancel" },
    { label: "Save", kind: "primary", icon: "save", onClick: async () => {
      const r = await PUT("settings", { connections: { [kind]: vals } });
      S.settings = r.values; toast(`${sch.title} saved`, "ok"); S.library = {};
      await sleep(600); after && after();
    } },
  ] });
}

// ------------------------------------------------------------------ system
route(/^\/system\/status$/, async (m, qs, gen) => {
  const c = page(gen, [
    { label: "Refresh", icon: "refresh", onClick: () => load() },
    "->",
    { label: "Restart", icon: "power", onClick: async () => { if (await confirmBox("Restart", "Restart Dimmarr? The file it is working on is started again afterwards. Docker brings Dimmarr back up if the container has a restart policy.", "Restart")) { await POST("system/restart"); toast("Restarting…"); await sleep(4000); location.reload(); } } },
  ], loading());
  async function load() {
    const [st, hl, tk] = await Promise.all([GET("system/status"), GET("system/health"), GET("system/tasks")]);
    c.innerHTML = `<fieldset><legend>Health</legend>${hl.length ? `<div class="table-wrap"><table class="t"><tbody>${hl.map(x => `<tr><td style="width:36px" class="lv-${x.type === "info" ? "info" : x.type}">${icon(x.type === "error" ? "alert" : x.type === "warning" ? "alert" : "info")}</td><td><b>${esc(x.source)}</b></td><td class="wrap">${esc(x.message)}</td><td style="width:60px">${x.link ? `<a data-link href="${BASE}${x.link}">${icon("link")}</a>` : ""}</td></tr>`).join("")}</tbody></table></div>` : `<div class="alert success">${icon("check")}<div>No issues detected</div></div>`}</fieldset>
      <div class="tiles">${[["Indexed files", st.indexed], ["Dimmed subtitles", st.dimmed], ["Queue", st.queued], ["Dimmed last hour", st.lastHour], ["Failed", st.failed], ["Skipped", st.skipped]].map(([k, v]) => `<div class="tile"><div class="v">${v}</div><div class="k">${k}</div></div>`).join("")}</div>
      <fieldset><legend>About</legend><div class="kv">
        <div>Version</div><div>${esc(st.version)}${st.update && st.update.available ? ` <a data-link href="${BASE}/system/updates" class="label warn">${esc(st.update.latest)} available</a>` : ""}</div>
        <div>ffmpeg</div><div>${esc(st.ffmpeg)}</div><div>Hardware decoding</div><div>${esc(st.gpu)}${st.gpuMode ? ` · last used: ${esc(st.gpuMode)}` : ""}${st.gpuFallbacks ? ` · <span class="lv-warning">${st.gpuFallbacks} fallbacks</span>` : ""}</div>
        <div>Python</div><div>${esc(st.python)}</div><div>OS</div><div>${esc(st.os)}</div>
        <div>Config folder</div><div class="mono">${esc(st.configDir)}</div><div>Database</div><div>${bytes(st.dbSize)}</div><div>Brightness cache</div><div>${bytes(st.lumaCache)}</div>
        <div>Free space (config)</div><div>${bytes(st.configFree)}</div><div>Uptime</div><div>${esc(dur(Date.now() / 1000 - st.startTime))}</div>
      </div></fieldset>
      <fieldset><legend>More Info</legend><div class="kv"><div>Source</div><div><a href="https://github.com/${esc(S.settings ? S.settings.githubRepo : "")}" target="_blank" rel="noopener">GitHub</a></div><div>Tasks</div><div>${tk.filter(t => t.running).map(t => esc(t.name)).join(", ") || "idle"}</div></div></fieldset>`;
  }
  await loadSettings(); await load();
});
route(/^\/system\/tasks$/, async (m, qs, gen) => {
  const c = page(gen, [{ label: "Refresh", icon: "refresh", onClick: () => load() }], loading());
  async function load() {
    const tk = await GET("system/tasks");
    c.innerHTML = `<fieldset><legend>Scheduled</legend></fieldset><div class="table-wrap"><table class="t" data-cols="tasks"><thead><tr><th>Name</th><th data-col="interval">Interval</th><th data-col="last">Last Execution</th><th data-col="duration">Last Duration</th><th data-col="next">Next Execution</th><th style="width:60px"></th></tr></thead><tbody>
      ${tk.map(t => `<tr><td>${esc(t.name)}</td><td>${t.enabled ? esc(dur(t.interval)) : '<span class="faint">disabled</span>'}</td><td title="${esc(when(t.last))}">${esc(ago(t.last))}</td><td>${t.duration != null ? esc(dur(t.duration)) : "-"}</td><td>${t.next ? esc(ago(t.next)) : "-"}</td>
        <td><button class="icon-btn ${t.running ? "spin" : ""}" data-task="${esc(t.name)}" title="Run now" style="color:var(--accent)">${icon("refresh", t.running ? "spinning" : "")}</button></td></tr>`).join("")}</tbody></table></div>`;
    $$("[data-task]", c).forEach(b => b.onclick = async () => { await POST("system/tasks/" + encodeURIComponent(b.dataset.task)); toast(b.dataset.task + " started"); setTimeout(load, 1000); });
    $$(".spinning", c).forEach(s => s.style.animation = "spin 1s linear infinite");
  }
  await load();
  every(5000, () => load().catch(() => {}));
});
route(/^\/system\/logs$/, async (m, qs, gen) => {
  const pref = JSON.parse(localStorage.getItem("dimmarr.logs") || "{}");
  let level = pref.level || "info", comp = "", search = "", auto = pref.auto !== false;
  const c = page(gen, [
    { label: "Refresh", icon: "refresh", onClick: () => load() },
    { id: "tbAuto", label: auto ? "Auto: On" : "Auto: Off", icon: "clock", on: auto, onClick: el => { auto = !auto; el.classList.toggle("on", auto); $("span", el).textContent = auto ? "Auto: On" : "Auto: Off"; localStorage.setItem("dimmarr.logs", JSON.stringify({ level, auto })); } },
    { label: "Clear", icon: "trash", onClick: async () => { await POST("system/logs/clear"); load(); } },
    "->",
    { label: "Log Files", icon: "download", onClick: () => files() },
  ]);
  c.innerHTML = `<div class="filters">
    <label class="muted">Minimum level</label><select id="lgLevel">${[["debug", "Debug"], ["info", "Info"], ["warning", "Warning"], ["error", "Error"]].map(([v, l]) => `<option value="${v}" ${v === level ? "selected" : ""}>${l}</option>`).join("")}</select>
    <select id="lgComp"><option value="">All components</option></select><input type="search" id="lgSearch" placeholder="Search messages"></div>
    <div class="help" style="margin:-6px 0 12px">You see this level and everything more serious, so Warning also shows errors. How much Dimmarr records in the first place is set under Settings → General → Log Level.</div>
    <div class="table-wrap"><table class="t" data-cols="logs"><thead><tr><th data-col="level" style="width:90px">Level</th><th data-col="component" style="width:120px">Component</th><th>Message</th><th data-col="time" style="width:160px">Time</th></tr></thead><tbody id="lgBody"><tr><td colspan="4">${loading()}</td></tr></tbody></table></div>`;
  async function load() {
    const d = await GET(`system/logs?level=${level}${comp ? "&component=" + encodeURIComponent(comp) : ""}${search ? "&search=" + encodeURIComponent(search) : ""}&limit=1000`);
    const sel = $("#lgComp", c), cur = sel.value;
    sel.innerHTML = `<option value="">All components</option>` + d.components.map(x => `<option ${x === cur ? "selected" : ""}>${esc(x)}</option>`).join("");
    $("#lgBody", c).innerHTML = d.records.length ? d.records.map(r => `<tr><td class="nowrap lv-${r.level}">${icon(r.level === "error" || r.level === "warning" ? "alert" : "info")} ${r.level[0].toUpperCase() + r.level.slice(1)}</td>
      <td class="nowrap muted">${esc(r.component)}</td><td><div class="log-msg">${esc(r.message)}</div></td><td class="nowrap muted" title="${esc(when(r.ts))}">${esc(new Date(r.ts * 1000).toLocaleTimeString())} <span class="faint">${esc(new Date(r.ts * 1000).toLocaleDateString())}</span></td></tr>`).join("")
      : `<tr><td colspan="4"><div class="empty" style="padding:30px">${icon("check")}<div>No log entries at this level</div></div></td></tr>`;
  }
  $("#lgLevel", c).onchange = e => { level = e.target.value; localStorage.setItem("dimmarr.logs", JSON.stringify({ level, auto })); load(); };
  $("#lgComp", c).onchange = e => { comp = e.target.value; load(); };
  $("#lgSearch", c).oninput = debounce(e => { search = e.target.value; load(); }, 300);
  async function files() {
    const fl = await GET("system/logfiles");
    modal({ title: "Log Files", body: fl.length ? `<div class="table-wrap"><table class="t"><tbody>${fl.map(f => `<tr><td><button class="btn" data-download="system/logfiles/${encodeURIComponent(f.name)}">${esc(f.name)}</button></td><td class="muted">${bytes(f.size)}</td><td class="muted">${esc(when(f.modified))}</td></tr>`).join("")}</tbody></table></div>` : '<p class="muted">No log files yet.</p>' });
  }
  await load();
  every(4000, () => { if (auto) load().catch(() => {}); });
});
route(/^\/system\/updates$/, async (m, qs, gen) => {
  const c = page(gen, [{ label: "Check Now", icon: "refresh", onClick: async () => { await POST("system/updates"); load(); } }], loading());
  async function load() {
    const [u, st] = await Promise.all([GET("system/updates"), GET("system/status")]);
    c.innerHTML = `<fieldset><legend>Updates</legend></fieldset>
      <div class="alert ${u.available ? "warning" : "success"}">${icon(u.available ? "download" : "check")}<div>${u.available ? `Dimmarr <b>${esc(u.latest)}</b> is available. Update by pulling the new image (docker compose pull && docker compose up -d).` : `You are running the latest version (${esc(st.version)}).`}${u.checked ? ` <span class="muted">Checked ${esc(ago(u.checked))}.</span>` : ""}</div></div>
      ${(u.releases || []).map(r => `<div class="card"><h3>${esc(r.version)} <span class="muted" style="font-weight:400;font-size:13px">${esc(r.date ? new Date(r.date).toLocaleDateString() : "")}</span>${r.version === st.version ? ' <span class="label ok">Installed</span>' : ""}</h3><div class="log-msg" style="font-family:inherit;font-size:13.5px">${esc(r.notes)}</div>${r.url ? `<p><a href="${esc(r.url)}" target="_blank" rel="noopener">Release page</a></p>` : ""}</div>`).join("")}`;
  }
  await load();
});
route(/^\/system\/backup$/, async (m, qs, gen) => {
  page(gen, null, `<fieldset><legend>Backup</legend></fieldset>
    <div class="card"><p>The backup holds your settings, Dimmarr's database (history, the queue, what is dimmed) and the originals of subtitles it overwrote. The brightness measurements aren't included; Dimmarr measures a video again when it needs to.</p>
    <button class="btn primary" data-download="system/backup">${icon("download")} Download Backup</button>
    <p class="help" style="margin-top:14px">To restore it: stop Dimmarr, unzip everything into the config folder and start Dimmarr again.</p></div>`);
});

// ------------------------------------------------------------------ search
(function () {
  const input = $("#search"); let box = null, idx = -1, results = [];
  const close = () => { if (box) box.remove(); box = null; idx = -1; };
  input.addEventListener("input", debounce(async () => {
    const q = input.value.trim().toLowerCase();
    if (!q) return close();
    const all = [...(await getLibrary("series").catch(() => [])).map(x => ({ ...x, kind: "series" })), ...(await getLibrary("movies").catch(() => [])).map(x => ({ ...x, kind: "movies" }))];
    results = all.filter(x => x.title.toLowerCase().includes(q)).slice(0, 12);
    close();
    box = h(`<div class="search-results">${results.map((r, i) => `<a href="${BASE}${itemUrl(r.kind, r)}" data-link data-i="${i}">${icon(r.kind === "series" ? "tv" : "film")}<span>${esc(r.title)} <span class="faint">${r.year || ""}</span></span></a>`).join("") || '<div style="padding:10px 12px" class="muted">No results</div>'}</div>`);
    input.parentElement.appendChild(box);
  }, 150));
  input.addEventListener("keydown", e => {
    if (!box) return;
    const links = $$("a", box);
    if (e.key === "ArrowDown" || e.key === "ArrowUp") { e.preventDefault(); idx = (idx + (e.key === "ArrowDown" ? 1 : -1) + links.length) % links.length; links.forEach((l, i) => l.classList.toggle("sel", i === idx)); }
    else if (e.key === "Enter" && links.length) { e.preventDefault(); (links[idx] || links[0]).click(); input.value = ""; close(); }
    else if (e.key === "Escape") { close(); input.blur(); }
  });
  document.addEventListener("click", e => { if (box && !input.parentElement.contains(e.target)) close(); else if (e.target.closest(".search-results a")) { input.value = ""; setTimeout(close, 0); } });
})();

// ------------------------------------------------------------------ boot
$("#menuToggle").innerHTML = icon("menu");
$("#menuToggle").onclick = () => $("#sidebar").classList.toggle("open");
$(".search-icon").innerHTML = icon("search");
$("#logoutBtn").innerHTML = icon("logout");
$("#logoutBtn").hidden = D.auth !== "forms";
$("#themeToggle").onclick = () => {
  const order = ["auto", "dark", "light"], cur = localStorage.getItem("dimmarr.theme") || (S.settings && S.settings.theme) || "auto";
  const next = order[(order.indexOf(cur) + 1) % 3]; localStorage.setItem("dimmarr.theme", next); applyTheme(next);
};
matchMedia("(prefers-color-scheme: light)").addEventListener("change", () => applyTheme());
applyTheme();
loadSettings().catch(() => {});
render();
poll(); setInterval(poll, 15000);
})();
