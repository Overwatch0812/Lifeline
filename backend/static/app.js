// LifeLine command-post dashboard. Plain JS, no libraries (the laptop has no internet).
// Field text is ALWAYS inserted with textContent (via el()), never innerHTML.

const LEVEL = ["Low", "Medium", "High", "Critical"];   // the model's scale (LOW..CRITICAL = 0..3)
const COLOUR = ["#8a979d", "#2f6fb0", "#b25e00", "#c42b1c"];
const $ = (id) => document.getElementById(id);

function el(tag, props = {}, ...kids) {
  const n = document.createElement(tag);
  for (const [k, v] of Object.entries(props)) {
    if (v == null || v === false) continue;
    if (k === "class") n.className = v;
    else if (k.startsWith("on")) n.addEventListener(k.slice(2), v);
    else n.setAttribute(k, v);
  }
  for (const k of kids.flat()) if (k != null && k !== false) n.append(k instanceof Node ? k : String(k));
  return n;
}

const time = (s) => new Date(s * 1000).toLocaleTimeString([], { hour: "2-digit", minute: "2-digit", second: "2-digit" });
const ago = (s, now) => {
  const d = Math.max(0, now - s);
  return d < 60 ? `${d} s ago` : d < 3600 ? `${Math.floor(d / 60)} min ago` : `${Math.floor(d / 3600)} h ago`;
};
const relays = (i) => (i.hops_left >= 5 ? "direct" : `${5 - i.hops_left} relay${5 - i.hops_left === 1 ? "" : "s"}`);

async function api(path, opts = {}) {
  const r = await fetch(path, { headers: { "Content-Type": "application/json" }, ...opts });
  if (!r.ok) throw new Error(`${r.status} ${await r.text()}`);
  return r.json();
}

// ---------------------------------------------------------------- views (sidebar)

const VIEWS = {
  overview: ["Dashboard", "The live picture of the phone mesh, updated every 2 seconds."],
  reports: ["Reports", "Every report from the field, the most urgent first."],
  warnings: ["Warnings", "Warnings travel from this laptop to the gateway phone, then across the mesh."],
  map: ["Map", "Where open reports came from, placed against each other. Not to scale."],
  briefing: ["Briefing", "A short summary of open reports, phones and warnings."],
};

function showView() {
  const name = VIEWS[location.hash.slice(1)] ? location.hash.slice(1) : "overview";
  document.querySelectorAll("[data-view]").forEach((v) => (v.hidden = v.dataset.view !== name));
  document.querySelectorAll("[data-view-link]").forEach((a) => {
    if (a.dataset.viewLink === name) a.setAttribute("aria-current", "page");
    else a.removeAttribute("aria-current");
  });
  const [title, sub] = VIEWS[name];
  $("view-title").textContent = title;
  $("view-sub").textContent = sub;
  if (last) render(last);
}
window.addEventListener("hashchange", () => { showView(); $("main").focus({ preventScroll: true }); window.scrollTo(0, 0); });

// ---------------------------------------------------------------- live state (every 2 s)

let last = null;
let listFilter = "open", mapFilter = "open";
const query = () => $("search").value.trim().toLowerCase();
const matches = (i) => !query() || `${i.text} ${i.phone} ${i.id} ${i.ai_category ?? ""}`.toLowerCase().includes(query());

async function refresh() {
  try {
    last = await api("/api/state");
    render(last);
  } catch {
    dot("gw", "bad", "Backend unreachable");
  }
}

function render(s) {
  renderSide(s);
  renderOverview(s);
  renderPhones(s);
  renderTriage(s);
  renderWarnings(s);
  drawMap("map-overview", s, mapFilter);
  drawMap("map-full", s, "open");
}

function dot(id, state, text, title) {
  const c = $(id);
  c.dataset.state = state;
  c.textContent = text;
  if (title != null) c.title = title;
}

function renderSide(s) {
  dot("gw", s.gateway.online ? "ok" : "bad", s.gateway.online ? "Gateway online" : "Gateway offline",
    s.gateway.last_poll ? `Last contact ${ago(s.gateway.last_poll, s.now)}` : "No contact yet");
  const aiOn = !s.ai.startsWith("not");
  dot("ai", aiOn ? "ok" : "warn", aiOn ? "AI model connected" : "AI not connected", s.ai);
  $("clock").textContent = time(s.now);
  const open = s.incidents.filter((i) => i.status !== "resolved").length;
  $("nav-open").textContent = open || "";
}

// ---------------------------------------------------------------- dashboard: KPIs, table, doughnut

const STATUS_LABEL = { new: "New", acknowledged: "Seen", dispatched: "Dispatched", resolved: "Resolved" };
const NS = "http://www.w3.org/2000/svg";
const svgEl = (tag, attrs = {}) => { const n = document.createElementNS(NS, tag); for (const [k, v] of Object.entries(attrs)) n.setAttribute(k, v); return n; };

// Phones and confirmations have no history on the server, so the page keeps one sample a minute (last hour).
const SAMPLE_KEY = "lifeline.samples";
function sample(s, heardPct) {
  let list = [];
  try { list = JSON.parse(localStorage.getItem(SAMPLE_KEY)) || []; } catch {}
  const lastT = list.length ? list[list.length - 1].t : 0;
  if (s.now - lastT >= 60) list.push({ t: s.now, phones: s.phones_active, heard: heardPct });
  else list[list.length - 1] = { t: lastT, phones: s.phones_active, heard: heardPct };
  list = list.filter((x) => s.now - x.t <= 3600);
  localStorage.setItem(SAMPLE_KEY, JSON.stringify(list));
  return list;
}

// Reports over the last hour, in 12 steps of 5 minutes, from when each report arrived.
function arrivalsSeries(list, now) {
  return Array.from({ length: 13 }, (_, k) => {
    const t = now - (12 - k) * 300;
    return list.filter((i) => i.received_at <= t).length;
  });
}

function spark(id, values, colour) {
  const svg = $(id);
  const W = svg.getBoundingClientRect().width, H = 44;
  svg.replaceChildren();
  if (!W) return;
  svg.setAttribute("viewBox", `0 0 ${W} ${H}`);
  const v = values.length > 1 ? values : [values[0] ?? 0, values[0] ?? 0];
  const max = Math.max(...v), min = Math.min(...v), span = max - min || 1;
  const pts = v.map((y, k) => [(k / (v.length - 1)) * W, max === min ? H * 0.6 : 4 + (H - 8) * (1 - (y - min) / span)]);
  let d = `M${pts[0][0]},${pts[0][1]}`;
  for (let k = 1; k < pts.length; k++) {           // smooth curve through the points
    const [x0, y0] = pts[k - 1], [x1, y1] = pts[k], cx = (x0 + x1) / 2;
    d += ` C${cx},${y0} ${cx},${y1} ${x1},${y1}`;
  }
  const gid = `${id}-g`;
  const grad = svgEl("linearGradient", { id: gid, x1: 0, y1: 0, x2: 0, y2: 1 });
  grad.append(svgEl("stop", { offset: "0", "stop-color": colour, "stop-opacity": ".18" }), svgEl("stop", { offset: "1", "stop-color": colour, "stop-opacity": "0" }));
  const defs = svgEl("defs"); defs.append(grad);
  svg.append(defs,
    svgEl("path", { d: `${d} L${W},${H} L0,${H} Z`, fill: `url(#${gid})` }),
    svgEl("path", { d, fill: "none", stroke: colour, "stroke-width": 2, "stroke-linecap": "round" }));
}

function delta(id, change, unit = "", goodWhen = "down", suffix = "in 1 h") {
  const d = $(id);
  if (!change) { d.textContent = ""; return; }
  d.dataset.dir = change > 0 ? "up" : "down";
  d.dataset.good = goodWhen;
  d.textContent = `${change > 0 ? "+" : ""}${change}${unit} ${suffix}`;
}

function renderOverview(s) {
  const open = s.incidents.filter((i) => i.status !== "resolved");
  const crit = open.filter((i) => i.urgency >= 3);
  const hourAgo = s.now - 3600;
  const active = Math.max(s.phones_active, 1);
  const heard = s.warnings.length ? Math.round((100 * s.warnings.reduce((n, w) => n + Math.min(w.confirmed, active), 0)) / (s.warnings.length * active)) : 0;
  const hist = sample(s, heard);
  const since = `since ${time(hist[0]?.t ?? s.now).slice(0, 5)}`;

  $("kpi-open").textContent = open.length;
  $("kpi-crit").textContent = crit.length;
  $("kpi-phones").textContent = s.phones_active;
  $("kpi-heard").textContent = s.warnings.length ? `${heard}%` : "None sent";
  delta("kpi-open-d", open.filter((i) => i.received_at > hourAgo).length);
  delta("kpi-crit-d", crit.filter((i) => i.received_at > hourAgo).length);
  delta("kpi-phones-d", s.phones_active - (hist[0]?.phones ?? s.phones_active), "", "up", since);
  delta("kpi-heard-d", heard - (hist[0]?.heard ?? heard), "%", "up", since);
  spark("spark-open", arrivalsSeries(open, s.now), "#0d7480");
  spark("spark-crit", arrivalsSeries(crit, s.now), COLOUR[3]);
  spark("spark-phones", hist.map((x) => x.phones), "#0d7480");
  spark("spark-heard", hist.map((x) => x.heard), "#0d7480");

  // recent reports table
  const pick = { open: (i) => i.status !== "resolved", critical: (i) => i.status !== "resolved" && i.urgency >= 3, new: (i) => i.status === "new" }[listFilter];
  const rows = s.incidents.filter(pick).filter(matches).slice(0, 6);
  $("latest").replaceChildren(...(rows.length ? rows.map((i) => {
    const u = i.urgency || 0;
    return el("tr", { "data-u": u },
      el("td", { class: "t-report" }, el("b", { title: i.text }, i.text || "(empty message)"), el("span", {}, `${ago(i.received_at, s.now)} · ${relays(i)}`)),
      el("td", { class: "mono" }, i.phone),
      el("td", {}, el("span", { class: "status", "data-s": i.status }, STATUS_LABEL[i.status] ?? i.status)),
      el("td", {}, el("div", { class: "ubar" },
        el("div", { class: "ubar__track" }, el("span", { style: `width:${[8, 35, 68, 100][u]}%` })),
        el("span", { class: "ubar__label" }, LEVEL[u]))));
  }) : [el("tr", {}, el("td", { colspan: 4, class: "empty" }, query() ? "No reports match the search." : "Nothing here yet."))]));

  // urgency doughnut of open reports
  const counts = [3, 2, 1, 0].map((u) => [u, open.filter((i) => (i.urgency || 0) === u).length]);
  const total = open.length, R = 46, C = 2 * Math.PI * R;
  const parts = counts.filter(([, n]) => n).length;
  const svg = $("donut");
  svg.replaceChildren(svgEl("circle", { cx: 60, cy: 60, r: R, fill: "none", stroke: "#ecf0f2", "stroke-width": 16 }));
  let at = 0;
  for (const [u, n] of counts) {
    if (!n) continue;
    const len = (n / total) * C, gap = parts > 1 ? 2 : 0;
    svg.append(svgEl("circle", { cx: 60, cy: 60, r: R, fill: "none", stroke: COLOUR[u], "stroke-width": 16,
      "stroke-dasharray": `${Math.max(len - gap, 0)} ${C}`, "stroke-dashoffset": -at }));
    at += len;
  }
  $("donut-n").textContent = total;
  $("mix-total").textContent = `${s.incidents.length} in total`;
  $("mix-legend").replaceChildren(...counts.map(([u, n]) => el("li", { "data-u": u }, `${LEVEL[u]} `, el("b", {}, n))));
}

function renderPhones(s) {
  $("stat-phones").textContent = `${s.phones_active} active`;
  const phones = [...s.phones].sort((a, b) => b.last_seen - a.last_seen);
  const shown = phones.slice(0, phones.length > 4 ? 3 : 4);
  $("phone-tiles").replaceChildren(...(phones.length ? [
    ...shown.map((p) => {
      const bat = p.battery ?? null, stale = s.now - p.last_seen > 120;
      return el("li", { class: "tile", "data-stale": String(stale), "data-low": String(bat != null && bat < 20) },
        el("div", { class: "tile__top" },
          el("span", { class: "tile__name" }, p.phone),
          el("span", { class: "tile__state", title: stale ? "Not heard recently" : "Active", role: "img", "aria-label": stale ? "Not heard recently" : "Active" })),
        el("div", { class: "battery", role: "img", "aria-label": `Battery ${bat ?? "unknown"}%` }, el("span", { style: `width:${bat ?? 0}%` })),
        el("div", { class: "tile__meta" },
          el("span", {}, bat == null ? "Battery unknown" : `${bat}% battery`),
          p.peers == null ? null : el("span", {}, `${p.peers} peer${p.peers === 1 ? "" : "s"}`)),
        el("div", { class: "tile__meta" }, el("span", {}, `Heard ${ago(p.last_seen, s.now)}`)));
    }),
    phones.length > 4 ? el("li", { class: "tile tile--more" }, `+${phones.length - 3} more phones`) : null,
  ].filter(Boolean) : [el("li", { class: "empty" }, "No phones heard yet. They appear when the gateway passes on their heartbeat.")]));
}

function wireTabs(attr, set) {
  document.querySelectorAll(`[${attr}]`).forEach((b) => b.addEventListener("click", () => {
    document.querySelectorAll(`[${attr}]`).forEach((x) => x.setAttribute("aria-pressed", String(x === b)));
    set(b.getAttribute(attr));
    if (last) render(last);
  }));
}
wireTabs("data-filter", (v) => (listFilter = v));
wireTabs("data-map", (v) => (mapFilter = v));
$("search").addEventListener("input", () => last && render(last));

// ---------------------------------------------------------------- reports view

function renderTriage(s) {
  const hide = $("hide-resolved").checked;
  const list = s.incidents.filter((i) => !(hide && i.status === "resolved")).filter(matches);
  const open = s.incidents.filter((i) => i.status !== "resolved").length;
  const critical = s.incidents.filter((i) => i.status !== "resolved" && i.urgency >= 3).length;
  $("triage-count").textContent = `${open} open, ${critical} critical.${query() ? ` Showing reports that match “${$("search").value.trim()}”.` : ""}`;
  $("triage-list").replaceChildren(...(list.length ? list.map((i) => report(i, s.now))
    : [el("p", { class: "empty" }, query() ? "No reports match the search." : "No reports yet. They appear here as phones send them.")]));
}

function report(i, now) {
  const u = i.urgency || 0;
  const source = { ai: "AI reading", keywords: "Keyword guess, not AI", none: "Waiting for a reading" }[i.urgency_src];
  const seg = el("div", { class: "seg", role: "group", "aria-label": `Status of report ${i.id}` },
    [["new", "New"], ["acknowledged", "Seen"], ["dispatched", "Dispatched"], ["resolved", "Resolved"]].map(([v, label]) =>
      el("button", { type: "button", "aria-pressed": String(i.status === v), onclick: () => setStatus(i.id, v) }, label)));
  const reading = [i.ai_category && i.ai_category !== "other" ? `Category: ${i.ai_category}.` : null, i.ai_summary].filter(Boolean).join(" ");
  return el("article", { class: "report", "data-u": u, "data-status": i.status, "aria-label": `Report ${i.id}` },
    el("div", { class: "report__top" }, el("span", { class: "level" }, LEVEL[u]), el("span", { class: "source" }, source)),
    el("p", { class: "report__text" }, i.text || "(empty message)"),
    reading ? el("p", { class: "reading" }, reading) : null,
    el("div", { class: "report__meta" },
      el("span", { class: "mono" }, i.id),
      el("span", {}, `Phone ${i.phone}`),
      el("span", {}, `Sent ${time(i.sent_at)}`),
      el("span", {}, `arrived ${ago(i.received_at, now)}`),
      el("span", {}, relays(i)),
      el("span", { class: "mono" }, i.lat != null ? `${i.lat.toFixed(4)}, ${i.lon.toFixed(4)}` : "no position")),
    el("div", { class: "report__actions" },
      seg,
      i.lat != null ? el("button", { class: "link", type: "button", onclick: () => useLocation(i) }, "Warn this area") : null,
      el("button", { class: "link", type: "button", onclick: () => showTrace(i.id) }, "Trace report")));
}

async function setStatus(id, status) {
  await api(`/api/incidents/${encodeURIComponent(id)}`, { method: "PATCH", body: JSON.stringify({ status }) });
  refresh();
}

function useLocation(i) {
  $("w-lat").value = i.lat.toFixed(5);
  $("w-lon").value = i.lon.toFixed(5);
  location.hash = "#warnings";
  setTimeout(() => $("w-action").focus(), 0);
}

// ---------------------------------------------------------------- warnings view

const RULES = {
  action: (v) => v.trim() ? "" : "Write what people must do, for example: Move to high ground.",
  lat: (v) => isFinite(+v) && v.trim() !== "" && Math.abs(+v) <= 90 ? "" : "Write a latitude between -90 and 90.",
  lon: (v) => isFinite(+v) && v.trim() !== "" && Math.abs(+v) <= 180 ? "" : "Write a longitude between -180 and 180.",
  radius_m: (v) => /^\d+$/.test(v.trim()) && +v >= 50 && +v <= 100000 ? "" : "Write a radius from 50 to 100000 metres.",
};
const FIELD_ID = { action: "w-action", lat: "w-lat", lon: "w-lon", radius_m: "w-radius" };

$("warn-form").addEventListener("submit", async (e) => {
  e.preventDefault();
  const f = e.target, status = $("warn-result");
  let firstBad = null, bad = 0;
  for (const [name, rule] of Object.entries(RULES)) {
    const input = $(FIELD_ID[name]), msg = rule(input.value);
    input.setAttribute("aria-invalid", msg ? "true" : "false");
    $(`${FIELD_ID[name]}-err`).textContent = msg;
    if (msg) { bad++; firstBad ??= input; }
  }
  if (bad) {
    status.dataset.kind = "error";
    status.textContent = `${bad} field${bad === 1 ? " needs" : "s need"} fixing.`;
    firstBad.focus();
    return;
  }
  const body = {
    hazard: f.hazard.value, severity: f.severity.value, action: f.action.value.trim(),
    lat: parseFloat(f.lat.value), lon: parseFloat(f.lon.value), radius_m: parseInt(f.radius_m.value, 10),
  };
  status.dataset.kind = "";
  const slow = setTimeout(() => (status.textContent = "Sending"), 300);
  try {
    const r = await api("/api/warnings", { method: "POST", body: JSON.stringify(body) });
    clearTimeout(slow);
    status.textContent = `Warning ${r.id} is queued. The gateway sends it within 3 seconds.`;
    f.action.value = "";
    refresh();
  } catch (err) {
    clearTimeout(slow);
    status.dataset.kind = "error";
    status.textContent = `Not sent: ${err.message}`;
  }
});

function renderWarnings(s) {
  const active = Math.max(s.phones_active, 1);
  $("warn-list").replaceChildren(...(s.warnings.length ? s.warnings.map((w) => {
    const pct = Math.min(100, Math.round((100 * w.confirmed) / active));
    const state = w.picked_up_at ? `In the mesh since ${time(w.picked_up_at)}`
      : s.gateway.online ? "Waiting for the gateway" : "Gateway offline, not sent yet";
    return el("div", { class: "warn-row" },
      el("div", { class: "warn-row__top" },
        el("span", { class: "warn-row__title" }, `${w.hazard} · ${w.severity}`),
        el("span", { class: "mono warn-row__state" }, `${w.id} · ${time(w.created_at)}`)),
      el("div", {}, w.action),
      el("div", { class: "warn-row__state" }, `${state}. Heard by ${w.confirmed} of ${s.phones_active} active phone${s.phones_active === 1 ? "" : "s"}.`),
      el("div", { class: "meter", role: "img", "aria-label": `${pct}% of active phones confirmed` }, el("span", { style: `width:${pct}%` })));
  }) : [el("p", { class: "muted-line" }, "No warnings sent yet.")]));
}

// ---------------------------------------------------------------- map (placeholder until the street map)

function drawMap(svgId, s, filter) {
  const svg = $(svgId), box = svg.parentElement;
  const tip = box.querySelector(".map__tip"), empty = box.querySelector(".map__empty");
  svg.replaceChildren();
  const keep = { open: (i) => i.status !== "resolved", critical: (i) => i.status !== "resolved" && i.urgency >= 3, all: () => true }[filter];
  const pts = s.incidents.filter((i) => i.lat != null && keep(i) && matches(i));
  const { width: W, height: H } = svg.getBoundingClientRect();
  empty.hidden = pts.length > 0;
  if (!pts.length || !W || !H) { tip.hidden = true; return; }
  svg.setAttribute("viewBox", `0 0 ${W} ${H}`);
  const pad = 40;
  const lats = pts.map((p) => p.lat), lons = pts.map((p) => p.lon);
  const [la0, la1, lo0, lo1] = [Math.min(...lats), Math.max(...lats), Math.min(...lons), Math.max(...lons)];
  const sx = (lo) => (lo1 === lo0 ? W / 2 : pad + ((W - 2 * pad) * (lo - lo0)) / (lo1 - lo0));
  const sy = (la) => (la1 === la0 ? H / 2 : H - pad - ((H - 2 * pad) * (la - la0)) / (la1 - la0));
  const show = (p, x, y) => {
    tip.replaceChildren(el("strong", {}, `${LEVEL[p.urgency || 0]} · phone ${p.phone}`), p.text, el("br"), el("span", {}, `${p.id} · ${ago(p.received_at, s.now)}`));
    tip.style.left = `${x}px`; tip.style.top = `${y}px`;
    tip.hidden = false;
  };
  for (const p of [...pts].sort((a, b) => a.urgency - b.urgency)) {   // critical drawn last, on top
    const x = sx(p.lon), y = sy(p.lat), u = p.urgency || 0;
    if (u >= 3) {
      const halo = document.createElementNS(NS, "circle");
      halo.setAttribute("cx", x); halo.setAttribute("cy", y); halo.setAttribute("r", 18);
      halo.setAttribute("fill", COLOUR[3]); halo.setAttribute("fill-opacity", ".14"); halo.setAttribute("pointer-events", "none");
      svg.append(halo);
    }
    const c = document.createElementNS(NS, "circle");
    c.setAttribute("cx", x); c.setAttribute("cy", y); c.setAttribute("r", 8);
    c.setAttribute("fill", COLOUR[u]); c.setAttribute("stroke", "#ffffff"); c.setAttribute("stroke-width", "2.5");
    c.setAttribute("tabindex", "0");
    c.setAttribute("aria-label", `${LEVEL[u]}: ${p.text}`);
    c.addEventListener("mouseenter", () => show(p, x, y));
    c.addEventListener("focus", () => show(p, x, y));
    c.addEventListener("mouseleave", () => (tip.hidden = true));
    c.addEventListener("blur", () => (tip.hidden = true));
    c.addEventListener("click", () => showTrace(p.id));
    svg.append(c);
    // a small label above each point, like the values on a chart: phone and urgency
    const label = `${p.phone} · ${LEVEL[u]}`, w = label.length * 7.4 + 14;
    const lx = Math.min(Math.max(x - w / 2, 4), W - w - 4), ly = Math.max(y - 40, 4);
    svg.append(svgEl("rect", { class: "map__label-bg", x: lx, y: ly, width: w, height: 22, rx: 6 }),
      Object.assign(svgEl("text", { class: "map__label", x: lx + w / 2, y: ly + 15, "text-anchor": "middle" }), { textContent: label }));
  }
}
window.addEventListener("resize", () => last && render(last));

// ---------------------------------------------------------------- briefing + recordings

// Gemma's words are shown as they are written (streamed), so reading starts after a few seconds.
$("briefing-btn").addEventListener("click", async () => {
  const btn = $("briefing-btn"), out = $("briefing-text"), src = $("briefing-src");
  btn.disabled = true;
  btn.textContent = "Writing…";
  out.textContent = "";
  src.textContent = "Reading the reports (the first words take a few seconds on this laptop)…";
  const t0 = performance.now();
  try {
    const r = await fetch("/api/briefing/stream");
    if (!r.ok || !r.body) throw new Error(`${r.status} ${await r.text()}`);
    const source = r.headers.get("X-Briefing-Source") || "unknown";
    const cachedHit = r.headers.get("X-Briefing-Cached") === "1";
    const reader = r.body.getReader(), dec = new TextDecoder();
    let first = true;
    for (;;) {
      const { value, done } = await reader.read();
      if (done) break;
      if (first) { src.textContent = `Written by ${source}. Writing…`; first = false; }
      out.textContent += dec.decode(value, { stream: true });
    }
    const secs = ((performance.now() - t0) / 1000).toFixed(0);
    src.textContent = cachedHit
      ? `Written by ${source}. Nothing changed since the last briefing.`
      : `Written by ${source} in ${secs} s.`;
  } catch (err) {
    out.textContent = `No briefing: ${err.message}`;
    src.textContent = "";
  } finally {
    btn.disabled = false;
    btn.textContent = "Write briefing";
  }
});

async function loadRecordings() {
  const { files } = await api("/api/recordings");
  if (!files.length) return;
  $("recordings").replaceChildren(...files.map((f) =>
    el("div", { class: "rec" }, el("span", { class: "rec__name" }, f),
      el("audio", { controls: "", preload: "none", src: `/recordings/${encodeURIComponent(f)}`, "aria-label": `Play ${f}` }))));
}

// ---------------------------------------------------------------- trace

async function showTrace(id) {
  const { events } = await api(`/api/trace/${encodeURIComponent(id)}`);
  $("trace-id").textContent = id;
  $("trace-body").replaceChildren(events.length
    ? el("table", {},
        el("thead", {}, el("tr", {}, el("th", {}, "Time"), el("th", {}, "Event"), el("th", {}, "Details"))),
        el("tbody", {}, events.map((e) => {
          const { t_ms, event, ...rest } = e;
          return el("tr", {}, el("td", { class: "mono" }, new Date(t_ms).toLocaleTimeString()), el("td", {}, event.replace(/_/g, " ")),
            el("td", {}, Object.entries(rest).map(([k, v]) => `${k.replace(/_/g, " ")}: ${v}`).join(" · ")));
        })))
    : el("p", { class: "empty" }, "No events recorded for this report."));
  $("trace").showModal();
}

$("hide-resolved").addEventListener("change", () => last && renderTriage(last));

// ---------------------------------------------------------------- clear test data

$("clear-data").addEventListener("click", async () => {
  const btn = $("clear-data");
  const n = last ? `${last.incidents.length} report(s) and ${last.warnings.length} warning(s)` : "all reports and warnings";
  if (!confirm(`Delete ${n} and their confirmations?\n\n` +
               "Connected phones stay. The event log is archived, not deleted.")) return;
  btn.disabled = true;
  try {
    const r = await api("/api/clear-data", { method: "POST", body: JSON.stringify({ confirm: "CLEAR" }) });
    localStorage.removeItem(SAMPLE_KEY);   // the trend lines start fresh too
    btn.textContent = `Cleared ${r.cleared.incidents} report(s)`;
    await refresh();
  } catch (e) {
    btn.textContent = "Could not clear";
    console.error(e);
  } finally {
    setTimeout(() => { btn.textContent = "Clear test data"; btn.disabled = false; }, 2500);
  }
});
showView();
refresh();
loadRecordings().catch(() => {});
setInterval(refresh, 2000);
