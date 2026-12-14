// RealCryptoCap Market Brief. Anna App UI bundle.
// Free core (no AI, zero Energy): watchlist table, since-last-visit, instant
// summary, Top 50, movers, news, CSV export. Optional extra: AI brief via the
// bundled Executa's get_ai_summary (host sampling), run only on a button press.
import { AnnaAppRuntime } from "/static/anna-apps/_sdk/latest/index.js";

const TOOL_ID = "tool-jasonparser-realcryptocap-market-brief-srwkkp4n";
const WATCH_KEY = "rcc:watchlist";
const PREFS_KEY = "rcc:prefs";
const HIST_KEY = "rcc:history";
const VISIT_KEY = "rcc:visit";
const VIEW_KEY = "rcc:view";
const HIST_MAX = 20;
const DEFAULT_WATCH = ["bitcoin", "ethereum", "solana", "dogecoin", "chainlink"];
// Rough per-brief Energy estimates (Tier 1 AI task). Shown before running.
const ENERGY = { short: "about 1 to 3 Energy", detailed: "about 2 to 5 Energy" };

let anna = null;
let watchlist = DEFAULT_WATCH.slice();
let prefs = { style: "short", focus: "balanced", wPeriod: "change_24h_pct", wSort: "mine", tPeriod: "change_24h_pct", tSort: "rank" };
let history = [];
let visit = null;
let selected = new Set();
let market = null; // last get_market_overview payload
let byId = {}; // id -> coin row
let openRow = null;
let aiFails = [];

const $ = (id) => document.getElementById(id);

// ------------------------------------------------------------------ format
function fmtUsd(n) {
  if (n === null || n === undefined || Number.isNaN(Number(n))) return "n/a";
  const v = Number(n);
  if (v >= 1e12) return "$" + (v / 1e12).toFixed(2) + "T";
  if (v >= 1e9) return "$" + (v / 1e9).toFixed(2) + "B";
  if (v >= 1e6) return "$" + (v / 1e6).toFixed(2) + "M";
  if (v >= 1) return "$" + v.toLocaleString(undefined, { maximumFractionDigits: 2 });
  return "$" + v.toPrecision(4);
}
function fmtNum(n) {
  if (n === null || n === undefined || Number.isNaN(Number(n))) return "n/a";
  const v = Number(n);
  if (v >= 1e9) return (v / 1e9).toFixed(2) + "B";
  if (v >= 1e6) return (v / 1e6).toFixed(2) + "M";
  return v.toLocaleString(undefined, { maximumFractionDigits: 0 });
}
function fmtTime(iso) {
  const d = new Date(iso);
  if (Number.isNaN(d.getTime())) return iso || "n/a";
  return d.toLocaleString(undefined, { day: "numeric", month: "short", year: "numeric", hour: "2-digit", minute: "2-digit", timeZone: "UTC", hour12: false }) + " UTC";
}
function fmtPct(n) {
  if (n === null || n === undefined || Number.isNaN(Number(n))) return { text: "n/a", cls: "flat" };
  const v = Number(n);
  return { text: (v > 0 ? "+" : "") + v.toFixed(2) + "%", cls: v > 0 ? "up" : v < 0 ? "down" : "flat" };
}
const PERIOD_LABEL = { change_1h_pct: "1h", change_24h_pct: "24h", change_7d_pct: "7d", change_30d_pct: "30d" };
function el(tag, cls, text) {
  const e = document.createElement(tag);
  if (cls) e.className = cls;
  if (text !== undefined) e.textContent = text;
  return e;
}
function symOf(id) {
  const c = byId[id];
  return c ? c.symbol : String(id).toUpperCase().slice(0, 6);
}

// ------------------------------------------------------------------ storage
let saveChain = Promise.resolve();
function save(key, value) {
  if (!anna) return Promise.resolve();
  const snapshot = JSON.parse(JSON.stringify(value));
  saveChain = saveChain.then(() => anna.storage.set({ key, value: snapshot })).catch(() => {});
  return saveChain;
}
async function load(key) {
  if (!anna) return undefined;
  try {
    const r = await anna.storage.get({ key });
    return r && r.value !== undefined ? r.value : r;
  } catch (_) { return undefined; }
}

async function call(method, args) {
  const out = await anna.tools.invoke({ tool_id: TOOL_ID, method, args });
  const p = (out && out.data) || out || {};
  const d = p.data && p.success !== undefined ? p.data : p;
  if (p.success === false || (d && d.success === false)) throw new Error((d && d.error) || p.error || "Request failed");
  return d;
}

// ------------------------------------------------------------------ copy / export
async function copyText(text, btn) {
  let ok = false;
  try { await navigator.clipboard.writeText(text); ok = true; } catch (_) {}
  if (!ok) {
    const box = $("copybox");
    box.value = text;
    box.select();
    try { ok = document.execCommand("copy"); } catch (_) {}
  }
  if (btn) {
    const t = btn.textContent;
    btn.textContent = ok ? "Copied" : "Select and copy";
    setTimeout(() => (btn.textContent = t), 1600);
  }
}
function toCsv(rows) {
  const cols = ["rank", "name", "symbol", "price", "change_1h_pct", "change_24h_pct", "change_7d_pct", "change_30d_pct", "market_cap", "volume_24h", "low_24h", "high_24h", "ath", "ath_change_pct", "circulating_supply"];
  const esc = (v) => (v === null || v === undefined ? "" : /[",\n]/.test(String(v)) ? '"' + String(v).replace(/"/g, '""') + '"' : String(v));
  const asof = market && market.meta ? market.meta.data_as_of_utc : "";
  return ["# RealCryptoCap (prices: HTX), data as of " + asof + " UTC", cols.join(",")].concat(rows.map((r) => cols.map((c) => esc(r[c])).join(","))).join("\n");
}
function setDownload(a, rows) {
  try {
    if (a._url) URL.revokeObjectURL(a._url);
    a._url = URL.createObjectURL(new Blob([toCsv(rows)], { type: "text/csv" }));
    a.href = a._url;
  } catch (_) { a.hidden = true; }
}

// ------------------------------------------------------------------ sparkline / range
function sparkSvg(points, up) {
  const ns = "http://www.w3.org/2000/svg";
  const svg = document.createElementNS(ns, "svg");
  svg.setAttribute("viewBox", "0 0 80 24");
  svg.setAttribute("class", "spark");
  svg.setAttribute("aria-hidden", "true");
  if (!points || points.length < 2) return svg;
  const lo = Math.min(...points), hi = Math.max(...points), span = hi - lo || 1;
  const d = points.map((p, i) => (i ? "L" : "M") + ((i / (points.length - 1)) * 80).toFixed(1) + " " + (22 - ((p - lo) / span) * 20).toFixed(1)).join(" ");
  const path = document.createElementNS(ns, "path");
  path.setAttribute("d", d);
  path.setAttribute("class", up ? "sp-up" : "sp-down");
  svg.appendChild(path);
  return svg;
}
function rangeBar(c) {
  const wrap = el("div", "range");
  const lo = c.low_24h, hi = c.high_24h, p = c.price;
  if ([lo, hi, p].every((x) => typeof x === "number") && hi > lo) {
    const pos = Math.max(0, Math.min(100, ((p - lo) / (hi - lo)) * 100));
    const bar = el("div", "rbar");
    const dot = el("span", "rdot");
    dot.style.left = pos.toFixed(1) + "%";
    bar.appendChild(dot);
    wrap.appendChild(el("span", "rl", fmtUsd(lo)));
    wrap.appendChild(bar);
    wrap.appendChild(el("span", "rl", fmtUsd(hi)));
  }
  return wrap;
}

// ------------------------------------------------------------------ table
function sortRows(rows, mode, period, order) {
  const r = rows.slice();
  const ch = (x) => (typeof x[period] === "number" ? x[period] : -Infinity);
  if (mode === "rank") r.sort((a, b) => (a.rank || 1e9) - (b.rank || 1e9));
  else if (mode === "chg_desc") r.sort((a, b) => ch(b) - ch(a));
  else if (mode === "chg_asc") r.sort((a, b) => ch(a) - ch(b));
  else if (mode === "volume") r.sort((a, b) => (b.volume_24h || 0) - (a.volume_24h || 0));
  else if (mode === "ath") r.sort((a, b) => (a.ath_change_pct || 0) - (b.ath_change_pct || 0));
  else if (mode === "mine" && order) r.sort((a, b) => order.indexOf(a.id) - order.indexOf(b.id));
  return r;
}

function detail(c) {
  const box = el("div", "detail");
  const kv = [
    ["Market cap", fmtUsd(c.market_cap)],
    ["Volume 24h", fmtUsd(c.volume_24h)],
    ["24h low / high", fmtUsd(c.low_24h) + " / " + fmtUsd(c.high_24h)],
    ["1h / 7d / 30d", [c.change_1h_pct, c.change_7d_pct, c.change_30d_pct].map((v) => fmtPct(v).text).join(" / ")],
    ["All-time high", fmtUsd(c.ath) + " (" + fmtPct(c.ath_change_pct).text + ")"],
    ["Circulating supply", fmtNum(c.circulating_supply) + (c.max_supply ? " of " + fmtNum(c.max_supply) : "")],
  ];
  kv.forEach(([k, v]) => {
    const row = el("div", "kv");
    row.appendChild(el("span", "k", k));
    row.appendChild(el("span", "v", v));
    box.appendChild(row);
  });
  box.appendChild(el("div", "k small", "Key levels: support = 24h low, resistance = 24h high. Updated " + fmtTime(c.last_updated)));
  return box;
}

function coinRow(c, period, opts) {
  const wrap = el("div", "trow-wrap");
  const row = el("div", "trow");
  row.setAttribute("role", "button");
  row.tabIndex = 0;
  const left = el("div", "tc-name");
  const top = el("div");
  top.appendChild(el("span", "rank", c.rank != null ? "#" + c.rank : ""));
  top.appendChild(el("span", "name", c.name || c.id));
  left.appendChild(top);
  left.appendChild(el("span", "sym", c.symbol || ""));
  const pct = fmtPct(c[period]);
  const mid = el("div", "tc-spark");
  mid.appendChild(sparkSvg(c.spark_7d, (c.change_7d_pct || 0) >= 0));
  const right = el("div", "tc-px");
  right.appendChild(el("div", "price", fmtUsd(c.price)));
  right.appendChild(el("div", "chg " + pct.cls, pct.text));
  row.appendChild(left);
  row.appendChild(mid);
  row.appendChild(right);
  const act = el("button", opts.watch ? "rowbtn x" : "rowbtn star" + (watchlist.includes(c.id) ? " on" : ""), opts.watch ? "×" : watchlist.includes(c.id) ? "★" : "☆");
  act.type = "button";
  act.setAttribute("aria-label", (opts.watch ? "Remove " : "Add to watchlist ") + (c.name || c.id));
  act.addEventListener("click", (e) => {
    e.stopPropagation();
    if (opts.watch || watchlist.includes(c.id)) removeCoin(c.id);
    else addIds([c.id]);
  });
  row.appendChild(act);
  wrap.appendChild(row);
  wrap.appendChild(rangeBar(c));
  const key = (opts.watch ? "w:" : "t:") + c.id;
  if (openRow === key) wrap.appendChild(detail(c));
  const toggle = () => { openRow = openRow === key ? null : key; renderAll(); };
  row.addEventListener("click", toggle);
  row.addEventListener("keydown", (e) => { if (e.key === "Enter" || e.key === " ") { e.preventDefault(); toggle(); } });
  return wrap;
}

function watchRows() {
  return watchlist.map((id) => byId[id]).filter(Boolean);
}

function renderWatchTable() {
  const box = $("w-table");
  box.innerHTML = "";
  if (!market) { box.appendChild(el("p", "hint", "Loading prices...")); return; }
  const missing = watchlist.filter((id) => !byId[id]);
  const rows = sortRows(watchRows(), prefs.wSort, prefs.wPeriod, watchlist);
  if (!rows.length && !missing.length) box.appendChild(el("p", "hint", "Your watchlist is empty. Add a coin below or star one in Top 50."));
  rows.forEach((c) => box.appendChild(coinRow(c, prefs.wPeriod, { watch: true })));
  missing.forEach((id) => {
    const bad = el("div", "upd-card bad");
    bad.appendChild(el("span", "", '"' + id + '" is not in the RealCryptoCap Top 50 native list. '));
    const b = el("button", "ghost small", "Remove");
    b.type = "button";
    b.addEventListener("click", () => removeCoin(id));
    bad.appendChild(b);
    box.appendChild(bad);
  });
  setDownload($("dl-csv"), rows);
}

function renderTop() {
  const box = $("t-table");
  box.innerHTML = "";
  if (!market) { box.appendChild(el("p", "hint", "Loading Top 50...")); return; }
  const q = ($("t-search").value || "").trim().toLowerCase();
  let rows = market.coins.filter((c) => !q || (c.name || "").toLowerCase().includes(q) || (c.symbol || "").toLowerCase().includes(q));
  rows = sortRows(rows, prefs.tSort, prefs.tPeriod);
  if (!rows.length) box.appendChild(el("p", "hint", "No coin matches that search in the Top 50."));
  rows.forEach((c) => box.appendChild(coinRow(c, prefs.tPeriod, { watch: false })));
  setDownload($("dl-top"), rows);

  const m = market;
  $("m-asof").textContent = "Prices as of " + fmtTime(m.meta && m.meta.data_as_of_utc) + " · RealCryptoCap (prices: HTX)";
  const st = $("m-stats");
  st.innerHTML = "";
  [["Real market cap (Top 50)", fmtUsd(m.total_real_market_cap)], ["Up 24h", String(m.breadth.up)], ["Down 24h", String(m.breadth.down)]].forEach(([k, v]) => {
    const s = el("div", "stat");
    s.appendChild(el("div", "sv", v));
    s.appendChild(el("div", "sk", k));
    st.appendChild(s);
  });
  const bar = el("div", "breadth");
  const up = el("span", "bu");
  up.style.width = ((m.breadth.up / Math.max(1, m.breadth.up + m.breadth.down)) * 100).toFixed(1) + "%";
  bar.appendChild(up);
  st.appendChild(bar);
  const mv = (ul, list) => {
    ul.innerHTML = "";
    list.forEach((c) => {
      const li = el("li");
      li.appendChild(el("span", "", (c.symbol || "") + " " + fmtUsd(c.price)));
      const p = fmtPct(c.change_24h_pct);
      li.appendChild(el("span", "chg " + p.cls, p.text));
      ul.appendChild(li);
    });
  };
  mv($("m-gain"), m.gainers || []);
  mv($("m-lose"), m.losers || []);
}

function renderDatalist() {
  const dl = $("coin-list");
  dl.innerHTML = "";
  (market ? market.coins : []).forEach((c) => {
    const o = document.createElement("option");
    o.value = c.name;
    o.label = c.symbol;
    dl.appendChild(o);
  });
}

function renderChips() {
  const box = $("chips");
  box.innerHTML = "";
  watchlist.filter((id) => !market || byId[id]).forEach((id) => {
    const chip = el("button", "chip" + (selected.has(id) ? " on" : ""), symOf(id));
    chip.type = "button";
    chip.setAttribute("aria-pressed", selected.has(id) ? "true" : "false");
    chip.addEventListener("click", () => {
      if (selected.has(id)) selected.delete(id);
      else if (selected.size < 8) selected.add(id);
      renderChips();
    });
    box.appendChild(chip);
  });
  if (!watchlist.length) box.appendChild(el("span", "hint", "Add coins on the Watchlist tab first."));
}

function renderCost() {
  $("cost").textContent = "Uses Anna AI credits: " + ENERGY[prefs.style] + " per brief (estimate). Nothing is charged until you press the button.";
  $("generate").textContent = "Generate AI brief · " + ENERGY[prefs.style].replace("about ", "≈ ");
}

function renderAll() {
  renderWatchTable();
  renderTop();
  renderChips();
}

// ------------------------------------------------------------------ watchlist edits
function resolveInput(s) {
  const q = s.trim().toLowerCase();
  if (!q || !market) return q.replace(/\s+/g, "-");
  const hit = market.coins.find((c) => c.id === q || (c.symbol || "").toLowerCase() === q || (c.name || "").toLowerCase() === q);
  return hit ? hit.id : q.replace(/\s+/g, "-");
}
function addIds(ids) {
  ids.forEach((id) => {
    if (id && !watchlist.includes(id) && watchlist.length < 20) watchlist.push(id);
  });
  save(WATCH_KEY, watchlist);
  renderAll();
  loadUpdates(false);
}
function addCoins() {
  const ids = ($("coin-input").value || "").split(",").map(resolveInput).filter(Boolean);
  $("coin-input").value = "";
  addIds(ids);
}
function removeCoin(id) {
  watchlist = watchlist.filter((w) => w !== id);
  selected.delete(id);
  save(WATCH_KEY, watchlist);
  renderAll();
}
function canonicalize(aliases) {
  let changed = false;
  Object.entries(aliases || {}).forEach(([r, i]) => {
    const req = String(r).toLowerCase(), id = String(i).toLowerCase();
    if (req === id || !watchlist.includes(req)) return;
    watchlist = watchlist.map((w) => (w === req ? id : w));
    if (selected.delete(req)) selected.add(id);
    changed = true;
  });
  const dedup = [...new Set(watchlist)];
  if (dedup.length !== watchlist.length) changed = true;
  watchlist = dedup;
  if (changed) save(WATCH_KEY, watchlist);
}

// ------------------------------------------------------------------ data loads (free)
async function loadMarket() {
  try {
    const d = await call("get_market_overview", { coin_ids: watchlist.slice(0, 20).join(","), spark: "1" });
    market = d;
    byId = {};
    d.coins.forEach((c) => { byId[c.id] = c; });
    canonicalize(d.aliases);
    $("summary").textContent = d.instant_summary || "";
    renderDatalist();
    renderAll();
    $("banner").hidden = true;
  } catch (e) {
    $("summary").textContent = "Could not load market data. Tap Refresh to try again.";
    showBanner("Could not load market data: " + (e && e.message ? e.message : String(e)));
  }
}

function newsItem(n) {
  const li = el("li");
  if (n.url) {
    const a = el("a", "", n.title || "");
    a.href = n.url; a.target = "_blank"; a.rel = "noopener";
    li.appendChild(a);
  } else li.appendChild(document.createTextNode(n.title || ""));
  li.appendChild(document.createTextNode(" "));
  const tags = (n.coins || []).length ? " · " + n.coins.join(", ") : "";
  li.appendChild(el("span", "src", [n.source, n.published_utc ? fmtTime(n.published_utc) : null].filter(Boolean).join(" · ") + tags));
  return li;
}

function renderUpdates(u) {
  canonicalize(u.aliases);
  const since = u.since_utc;
  $("upd-title").textContent = since ? "Since your last visit" : "What's new for your watchlist";
  $("upd-asof").textContent = (since ? "Changes since " + fmtTime(since) + " · " : "First visit: showing the last 48h of news · ") +
    "prices as of " + (u.meta && u.meta.data_as_of_utc ? fmtTime(u.meta.data_as_of_utc) : "n/a");
  const box = $("upd-coins");
  box.innerHTML = "";
  (u.coins || []).filter((c) => !c.not_found).forEach((c) => {
    const card = el("div", "upd-card" + ((c.highlights || []).length ? " hot" : ""));
    const head = el("div", "upd-head");
    const nm = el("span", "name", (c.rank != null ? "#" + c.rank + " " : "") + (c.name || c.id) + " ");
    nm.appendChild(el("span", "sym", c.symbol || ""));
    let txt = fmtUsd(c.price), cls;
    if (c.change_since_last_visit_pct != null) {
      txt += "  " + (c.change_since_last_visit_pct >= 0 ? "+" : "") + c.change_since_last_visit_pct.toFixed(2) + "% since last visit";
      cls = c.change_since_last_visit_pct >= 0 ? "up" : "down";
    } else {
      const p = fmtPct(c.change_24h_pct);
      txt += "  " + p.text + " 24h";
      cls = p.cls;
    }
    head.appendChild(nm);
    head.appendChild(el("span", "upd-px " + cls, txt));
    card.appendChild(head);
    if ((c.highlights || []).length) card.appendChild(el("div", "upd-hl", c.highlights.join(" · ")));
    const ul = el("ul", "news");
    (c.news || []).forEach((n) => ul.appendChild(newsItem(n)));
    if (!(c.news || []).length) ul.appendChild(el("li", "", "No new headlines mentioning " + (c.symbol || c.name) + (since ? " since your last visit." : " in the last 48h.")));
    card.appendChild(ul);
    box.appendChild(card);
  });
  const mk = $("upd-market");
  mk.innerHTML = "";
  (u.market_news_since || []).forEach((n) => mk.appendChild(newsItem(n)));
  $("upd-market-h").hidden = !(u.market_news_since || []).length;
}

async function loadUpdates(markVisit) {
  if (!anna) return;
  if (!watchlist.length) { $("upd-asof").textContent = "Add coins to your watchlist to see updates here."; $("upd-coins").innerHTML = ""; return; }
  try {
    const u = await call("get_watchlist_updates", {
      coin_ids: watchlist.slice(0, 20).join(","),
      since: visit && visit.at ? new Date(visit.at).toISOString() : "",
      prev_prices: JSON.stringify((visit && visit.prices) || {}),
    });
    renderUpdates(u);
    if (markVisit) {
      const prices = {};
      (u.coins || []).forEach((c) => { if (c.id && c.price) prices[c.id] = c.price; });
      visit = { at: Date.now(), prices };
      save(VISIT_KEY, visit);
    }
  } catch (e) {
    $("upd-asof").textContent = "Could not load updates: " + (e && e.message ? e.message : String(e));
  }
}

let newsLoadedFor = null;
async function loadNews(force) {
  const mode = $("n-filter").value;
  const key = mode + ":" + (mode === "mine" ? watchlist.join(",") : "");
  if (!force && newsLoadedFor === key) return;
  const ul = $("n-list");
  $("n-asof").innerHTML = '<span class="spinner inline"></span>Loading headlines...';
  try {
    const d = await call("get_news", { coin_ids: mode === "mine" ? watchlist.slice(0, 20).join(",") : "", limit: "30" });
    ul.innerHTML = "";
    (d.items || []).forEach((n) => ul.appendChild(newsItem(n)));
    if (!(d.items || []).length) ul.appendChild(el("li", "", mode === "mine" ? "No recent headlines mention your watchlist coins." : "No headlines right now."));
    $("n-asof").textContent = "Updated " + fmtTime(d.fetched_at_utc) + " · each headline links to the original article";
    newsLoadedFor = key;
  } catch (e) {
    $("n-asof").textContent = "Could not load headlines: " + (e && e.message ? e.message : String(e));
  }
}

let refreshing = false;
async function refreshAll(markVisit) {
  if (refreshing) return;
  refreshing = true;
  const b = $("refresh");
  b.disabled = true;
  b.textContent = "Refreshing...";
  await Promise.all([loadMarket(), loadUpdates(markVisit)]);
  if (currentView === "news") loadNews(true);
  else newsLoadedFor = null;
  b.disabled = false;
  b.textContent = "Refresh";
  refreshing = false;
}

function showBanner(msg) {
  const b = $("banner");
  b.textContent = msg;
  b.hidden = false;
}

// ------------------------------------------------------------------ tabs
let currentView = "watch";
function showView(name) {
  currentView = name;
  document.querySelectorAll(".tab").forEach((t) => {
    const on = t.dataset.tab === name;
    t.classList.toggle("on", on);
    t.setAttribute("aria-selected", on ? "true" : "false");
  });
  ["watch", "top", "news", "ai"].forEach((v) => { $("view-" + v).hidden = v !== name; });
  if (name === "news" && anna) loadNews(false);
  if (name === "ai") { renderChips(); renderCost(); }
  save(VIEW_KEY, name);
}

// ------------------------------------------------------------------ AI brief (optional)
function setState(kind, msg) {
  const box = $("state");
  if (kind === "hidden") { box.hidden = true; return; }
  box.hidden = false;
  box.classList.toggle("error", kind === "error");
  $("spinner").hidden = kind !== "loading";
  $("state-msg").textContent = msg || "";
}

function renderBrief(data) {
  if (!data) { $("brief").hidden = true; return; }
  $("brief").hidden = false;
  const badge = $("badge");
  badge.textContent = data.ai_composed ? "AI composed" : "AI unavailable";
  badge.classList.toggle("fallback", !data.ai_composed);
  const meta = data.meta || {};
  $("brief-text").textContent = (data.brief || "No brief produced.").split("\n\nData: ")[0];
  $("asof").textContent = meta.data_as_of_utc ? "Prices as of " + fmtTime(meta.data_as_of_utc) + " · RealCryptoCap (prices: HTX)" : "";
  const rows = $("price-rows");
  rows.innerHTML = "";
  (data.coins || []).forEach((c) => {
    const pct = fmtPct(c.change_24h_pct);
    const r = el("div", "row");
    const l = el("div");
    const t = el("div");
    t.appendChild(el("span", "rank", c.rank != null ? "#" + c.rank : ""));
    t.appendChild(el("span", "name", c.name || c.id || ""));
    t.appendChild(el("span", "sym", c.symbol || ""));
    l.appendChild(t);
    const lv = c.levels;
    l.appendChild(el("div", "lv", lv ? "Support " + fmtUsd(lv.support) + " · Resistance " + fmtUsd(lv.resistance) + " (" + lv.basis + ")" : ""));
    const pc = el("div", "pc");
    pc.appendChild(el("div", "price", fmtUsd(c.price)));
    pc.appendChild(el("div", "cap", c.market_cap != null ? "MCap " + fmtUsd(c.market_cap) : ""));
    r.appendChild(l);
    r.appendChild(pc);
    r.appendChild(el("div", "chg " + pct.cls, pct.text));
    rows.appendChild(r);
  });
  const news = $("news");
  news.innerHTML = "";
  (data.news || []).forEach((n) => news.appendChild(newsItem(n)));
  if (!(data.news || []).length) news.appendChild(el("li", "", "No headlines right now."));
}

function renderHistory() {
  const ul = $("history");
  ul.innerHTML = "";
  if (!history.length) { ul.appendChild(el("li", "hint", "No briefs yet.")); return; }
  history.forEach((h) => {
    const li = el("li");
    const btn = el("button", "hist-item", fmtTime(new Date(h.at).toISOString()) + " · " + (h.ids || []).map(symOf).join(", ") + " · " + (h.prefs ? h.prefs.style + "/" + h.prefs.focus : ""));
    btn.type = "button";
    btn.addEventListener("click", () => { if (h.data) { renderBrief(h.data); $("brief").scrollIntoView({ behavior: "smooth" }); } });
    li.appendChild(btn);
    ul.appendChild(li);
  });
}

async function recordHistory(ids, data) {
  const entry = { at: Date.now(), fetched: data.meta && data.meta.fetched_at_utc, ids, prefs: { style: prefs.style, focus: prefs.focus }, data };
  history = [entry, ...history].slice(0, HIST_MAX);
  await save(HIST_KEY, history);
  renderHistory();
}

let generating = false;
async function generate() {
  if (generating) return;
  const ids = watchlist.filter((id) => selected.has(id) && (!market || byId[id])).slice(0, 8);
  if (!ids.length) { setState("error", "Select at least one coin above."); return; }
  // Circuit breaker: after 2 failures within 2 minutes, pause for a minute. Never auto-retries.
  const now = Date.now();
  aiFails = aiFails.filter((t) => now - t < 120000);
  if (aiFails.length >= 2) { setState("error", "The AI brief failed twice. Please wait a minute before trying again."); return; }
  generating = true;
  const btn = $("generate");
  btn.disabled = true;
  setState("loading", "Composing your AI brief. This usually takes 5 to 20 seconds...");
  $("brief").hidden = true;
  try {
    const data = await call("get_ai_summary", { coin_ids: ids.join(","), style: prefs.style, focus: prefs.focus });
    if (!data || !data.brief) throw new Error((data && data.error) || "No brief produced.");
    canonicalize(data.aliases);
    renderBrief(data);
    if (!data.ai_composed) aiFails.push(Date.now());
    if ((data.unknown || []).length) setState("error", "Not recognized and left out: " + data.unknown.join(", ") + ".");
    else setState("hidden");
    await recordHistory((data.coins || []).filter((c) => !c.not_found).map((c) => c.id), data);
  } catch (e) {
    aiFails.push(Date.now());
    setState("error", "Could not generate the brief: " + (e && e.message ? e.message : String(e)));
  } finally {
    btn.disabled = false;
    generating = false;
  }
}

// ------------------------------------------------------------------ boot
function wire() {
  document.querySelectorAll(".tab").forEach((t) => t.addEventListener("click", () => showView(t.dataset.tab)));
  $("refresh").addEventListener("click", () => refreshAll(false));
  $("add-coin").addEventListener("click", addCoins);
  $("coin-input").addEventListener("keydown", (e) => { if (e.key === "Enter") addCoins(); });
  $("copy-summary").addEventListener("click", (e) => copyText($("summary").textContent + "\nData: RealCryptoCap (prices: HTX). " + (market && market.meta ? "As of " + fmtTime(market.meta.data_as_of_utc) : ""), e.currentTarget));
  $("copy-csv").addEventListener("click", (e) => copyText(toCsv(sortRows(watchRows(), prefs.wSort, prefs.wPeriod, watchlist)), e.currentTarget));
  $("copy-top").addEventListener("click", (e) => copyText(toCsv(market ? market.coins : []), e.currentTarget));
  $("copy-brief").addEventListener("click", (e) => copyText($("brief-text").textContent + "\n" + $("asof").textContent, e.currentTarget));
  const sel = (id, key) => { $(id).value = prefs[key]; $(id).addEventListener("change", (e) => { prefs[key] = e.target.value; save(PREFS_KEY, prefs); renderAll(); renderCost(); }); };
  sel("w-period", "wPeriod"); sel("w-sort", "wSort"); sel("t-period", "tPeriod"); sel("t-sort", "tSort");
  sel("pref-style", "style"); sel("pref-focus", "focus");
  $("t-search").addEventListener("input", renderTop);
  $("n-filter").addEventListener("change", () => loadNews(true));
  $("generate").addEventListener("click", generate);
  $("clear-history").addEventListener("click", async () => { history = []; await save(HIST_KEY, history); renderHistory(); });
}

async function main() {
  try {
    anna = await AnnaAppRuntime.connect();
    await anna.window.set_title({ title: "RealCryptoCap Market Brief" });
    await anna.window.ready();
  } catch (_) {
    anna = null;
  }
  if (anna) {
    const w = await load(WATCH_KEY);
    if (Array.isArray(w)) watchlist = w;
    const p = await load(PREFS_KEY);
    if (p && typeof p === "object") prefs = { ...prefs, ...p };
    const v = await load(VISIT_KEY);
    if (v && typeof v === "object") visit = v;
    const hist = await load(HIST_KEY);
    if (Array.isArray(hist)) history = hist;
  }
  selected = new Set(history[0] && history[0].ids ? history[0].ids.filter((i) => watchlist.includes(i)) : watchlist.slice(0, 3));
  if (!selected.size) selected = new Set(watchlist.slice(0, 3));
  wire();
  renderAll();
  renderHistory();
  renderCost();
  if (!anna) {
    showBanner("Preview mode: open this app inside Anna to load live data.");
    $("generate").disabled = true;
    $("upd-asof").textContent = "Open inside Anna to load your watchlist.";
    $("summary").textContent = "Open inside Anna to load the market summary.";
    return;
  }
  const lastView = await load(VIEW_KEY);
  if (["watch", "top", "news", "ai"].includes(lastView)) showView(lastView);
  refreshAll(true);
}

main();
