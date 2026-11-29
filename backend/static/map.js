// LifeLine dashboard: the live street map. Loaded after app.js (uses its $, el, COLOUR, LEVEL, ago,
// matches, showTrace); app.js calls drawMap() on every refresh.
//
// Leaflet (static/vendor, works offline) + OpenStreetMap tiles, loaded by the browser the standard way
// and kept by the service worker (static/sw.js): an area viewed once while online still shows offline.
// Without tiles the points still show on the grid. Markers are UPDATED in place (not redrawn every
// 2 s), so a hover is never interrupted.
// All field text goes into tooltips through el() / textContent, never as HTML.
"use strict";

const PHONE_STALE_S = 180;
const PHONE_COLOUR = "#0d7480";
const SEV_COLOUR = { critical: COLOUR[3], high: COLOUR[2], medium: COLOUR[1], low: COLOUR[0] };
const maps = {};

function liveMap(id) {
  if (maps[id]) return maps[id];
  const host = $(id);
  const map = L.map(host, { minZoom: 2, maxZoom: 19, worldCopyJump: true, zoomSnap: 0.5 }).setView([20, 0], 2);
  L.tileLayer("https://tile.openstreetmap.org/{z}/{x}/{y}.png", {
    maxZoom: 19,
    crossOrigin: true,             // lets the service worker see failed answers and never keep them
    attribution: '&copy; <a href="https://www.openstreetmap.org/copyright">OpenStreetMap</a> contributors',
  }).addTo(map);
  const m = {
    map, host, box: host.parentElement, fitted: new Set(), userMoved: false, auto: false, pendingFit: false,
    groups: { warnings: L.layerGroup().addTo(map), phones: L.layerGroup().addTo(map), reports: L.layerGroup().addTo(map) },
    items: { warnings: new Map(), phones: new Map(), reports: new Map() },
  };
  map.on("movestart", () => { if (!m.auto) m.userMoved = true; });
  map.on("zoomend", () => spreadPhones(m));      // what overlaps depends on the zoom
  const FitAll = L.Control.extend({
    onAdd() {
      const b = el("button", { type: "button", class: "map__fit", title: "Zoom to all reports, phones and warnings" }, "Show all");
      L.DomEvent.disableClickPropagation(b);
      b.addEventListener("click", () => { m.userMoved = false; fit(m, true); });
      return b;
    },
  });
  new FitAll({ position: "topright" }).addTo(map);
  maps[id] = m;
  return m;
}

/** Hover effect shared by every kind of point: grow / highlight, come to the front, show the tooltip. */
function hoverable(layer, on, off) {
  layer.on("mouseover", () => { on(); if (layer.bringToFront) layer.bringToFront(); });
  layer.on("mouseout", off);
}

function tipBox(title, ...lines) {
  return el("div", { class: "map-tip__body" }, el("strong", {}, title),
    ...lines.filter(Boolean).map((l) => (typeof l === "string" ? el("div", {}, l) : l)));
}

/** Set a tooltip; skipped when nothing changed, so an open tooltip does not flicker. */
function setTip(layer, key, content) {
  if (layer._tipKey === key) return;
  layer._tipKey = key;
  if (layer.getTooltip()) layer.setTooltipContent(content);
  else layer.bindTooltip(content, { direction: "top", offset: [0, -12], className: "map-tip", opacity: 1 });
}

/** Keep one layer group per item: create new ones, update existing ones, remove gone ones. */
function sync(m, kind, list, make, update) {
  const store = m.items[kind], seen = new Set();
  for (const it of list) {
    seen.add(it.key);
    let x = store.get(it.key);
    if (!x) { x = make(it); store.set(it.key, x); m.groups[kind].addLayer(x.group); }
    update(x, it);
  }
  for (const [k, x] of store) if (!seen.has(k)) { m.groups[kind].removeLayer(x.group); store.delete(k); }
}

function drawMap(id, s, filter) {
  const m = liveMap(id), now = s.now;
  const keep = {
    open: (i) => i.status !== "resolved",
    critical: (i) => i.status !== "resolved" && i.urgency >= 3,
    all: () => true,
  }[filter];

  // ---- reports: coloured by urgency, open critical ones pulse
  const reports = s.incidents.filter((i) => i.lat != null && keep(i) && matches(i)).map((i) => ({ ...i, key: i.id }));
  sync(m, "reports", reports, (i) => {
    const halo = L.circleMarker([i.lat, i.lon], { radius: 19, stroke: false, fillOpacity: 0, interactive: false, className: "pin-halo" });
    const pin = L.circleMarker([i.lat, i.lon], { radius: 8, color: "#ffffff", weight: 2.5, fillOpacity: 1, className: "pin" });
    hoverable(pin, () => { pin.setRadius(12); pin.setStyle({ weight: 3.5 }); }, () => { pin.setRadius(8); pin.setStyle({ weight: 2.5 }); });
    pin.on("click", () => showTrace(i.id));
    return { group: L.featureGroup([halo, pin]), halo, pin };
  }, (x, i) => {
    const u = i.urgency || 0;
    x.pin.setLatLng([i.lat, i.lon]).setStyle({ fillColor: COLOUR[u] });
    x.halo.setLatLng([i.lat, i.lon]).setStyle({ fillColor: COLOUR[u], fillOpacity: u >= 3 && i.status !== "resolved" ? 0.18 : 0 });
    if (u >= 3) x.pin.bringToFront();
    const reading = i.ai_summary ? `Reading: ${i.ai_summary}` : "";
    setTip(x.pin, [u, i.status, i.text, reading, Math.floor((now - i.received_at) / 60)].join("|"),
      tipBox(`${LEVEL[u]} · ${i.status} · phone ${i.phone}`, i.text, reading,
        el("span", { class: "map-tip__meta" }, `${i.id} · ${ago(i.received_at, now)} · click for its path`)));
  });

  // ---- phones: live GPS position, accuracy ring, grey when not heard from recently
  const phones = s.phones.filter((p) => p.lat != null).map((p) => ({ ...p, key: p.phone }));
  sync(m, "phones", phones, (p) => {
    const label = el("span", { class: "phone-pin__label" });
    const chip = el("div", { class: "phone-pin" }, el("span", { class: "phone-pin__dot" }), label);
    const ring = L.circle([p.lat, p.lon], { radius: 10, weight: 1, fillOpacity: 0.08, interactive: false, className: "phone-ring" });
    const pin = L.marker([p.lat, p.lon], {
      icon: L.divIcon({ html: chip, className: "phone-icon", iconSize: null }), keyboard: true, alt: `Phone ${p.phone}`,
    });
    hoverable(pin, () => { pin.setZIndexOffset(1000); ring.setStyle({ fillOpacity: 0.22, weight: 2 }); },
      () => { pin.setZIndexOffset(0); ring.setStyle({ fillOpacity: 0.08, weight: 1 }); });
    return { group: L.featureGroup([ring, pin]), ring, pin, chip, label };
  }, (x, p) => {
    const stale = now - p.last_seen > PHONE_STALE_S, c = stale ? COLOUR[0] : PHONE_COLOUR;
    x.pin.setLatLng([p.lat, p.lon]);
    x.ring.setLatLng([p.lat, p.lon]).setRadius(Math.min(p.accuracy_m || 10, 2000)).setStyle({ color: c, fillColor: c });
    x.label.textContent = p.battery != null ? `${p.phone} · ${p.battery}%` : p.phone;
    x.chip.dataset.stale = stale ? "1" : "0";
    setTip(x.pin, [p.battery, p.peers, stale, p.accuracy_m, Math.floor((now - p.located_at) / 60), Math.floor((now - p.last_seen) / 60)].join("|"),
      tipBox(`Phone ${p.phone} · ${stale ? "not heard from recently" : "active"}`,
        `Battery ${p.battery ?? "?"}% · ${p.peers ?? 0} neighbour${p.peers === 1 ? "" : "s"} in the mesh`,
        `Position ±${p.accuracy_m ?? "?"} m, ${ago(p.located_at, now)}`,
        el("span", { class: "map-tip__meta" }, `last heard ${ago(p.last_seen, now)}`)));
  });

  // ---- warnings: the area each live warning covers
  const warns = s.warnings.filter((w) => w.expires_at > now && w.lat != null).map((w) => ({ ...w, key: w.id }));
  sync(m, "warnings", warns, (w) => {
    const area = L.circle([w.lat, w.lon], { radius: w.radius_m, weight: 2, dashArray: "7 6", fillOpacity: 0.07, className: "warn-area" });
    hoverable(area, () => area.setStyle({ fillOpacity: 0.2, weight: 3.5 }), () => area.setStyle({ fillOpacity: 0.07, weight: 2 }));
    return { group: L.featureGroup([area]), area };
  }, (x, w) => {
    const c = SEV_COLOUR[String(w.severity).toLowerCase()] || COLOUR[2];
    x.area.setLatLng([w.lat, w.lon]).setRadius(w.radius_m).setStyle({ color: c, fillColor: c });
    setTip(x.area, [w.confirmed, s.phones_active, Math.floor((w.expires_at - now) / 60)].join("|"),
      tipBox(`Warning ${w.id} · ${w.hazard} · ${w.severity}`, w.action,
        `Heard by ${w.confirmed} of ${s.phones_active} active phone${s.phones_active === 1 ? "" : "s"} · ${w.radius_m} m around`,
        el("span", { class: "map-tip__meta" }, `ends in ${Math.max(0, Math.round((w.expires_at - now) / 60))} min`)));
  });

  spreadPhones(m);

  // ---- empty state and active phones without a fix
  m.box.querySelector(".map__empty").hidden = reports.length + phones.length + warns.length > 0;
  const noFix = s.phones.filter((p) => p.lat == null && now - p.last_seen <= PHONE_STALE_S).map((p) => p.phone);
  const note = m.box.querySelector(".map__note");
  note.hidden = !noFix.length;
  note.textContent = noFix.length ? `No GPS fix yet: phone ${noFix.join(", ")}` : "";
  fit(m, false);
}

/**
 * Phones closer together than their markers (two phones on one desk, a team in one room) would hide
 * each other. Fan each such group out into a small vertical stack: every phone stays visible and
 * hoverable; the accuracy rings still mark the true positions.
 */
const SPREAD_PX = 26;
function spreadPhones(m) {
  const items = [...m.items.phones.entries()].sort(([a], [b]) => a.localeCompare(b)).map(([, x]) => x);
  const pts = items.map((x) => m.map.latLngToContainerPoint(x.pin.getLatLng()));
  const done = new Set();
  items.forEach((_, i) => {
    if (done.has(i)) return;
    const group = items.map((__, j) => j).filter((j) => !done.has(j) && pts[i].distanceTo(pts[j]) < SPREAD_PX);
    group.forEach((j, k) => {
      done.add(j);
      const off = (k - (group.length - 1) / 2) * SPREAD_PX;
      items[j].chip.style.setProperty("--off-y", `${off}px`);
      items[j].chip.dataset.stacked = group.length > 1 ? "1" : "0";
    });
  });
}

/** Zoom to everything when something NEW appears, unless the user is looking around on their own. */
function fit(m, force) {
  if (!m.host.clientWidth) { m.pendingFit = true; return; }    // hidden view: fit once it is shown
  const keys = [...m.items.reports.keys(), ...m.items.phones.keys(), ...m.items.warnings.keys()];
  const isNew = keys.some((k) => !m.fitted.has(k));
  keys.forEach((k) => m.fitted.add(k));
  if (!force && (m.userMoved || (!isNew && !m.pendingFit))) return;
  m.pendingFit = false;
  const b = L.latLngBounds([]);
  for (const kind of ["reports", "phones", "warnings"]) for (const x of m.items[kind].values()) b.extend(x.group.getBounds());
  if (!b.isValid()) return;
  m.auto = true;
  m.map.fitBounds(b.pad(0.25), { maxZoom: 17, animate: false });
  m.auto = false;
}

/** A map in a view that was hidden has no size yet: fix that when the view is shown. */
function resizeMaps() {
  for (const m of Object.values(maps)) { m.map.invalidateSize(false); if (m.pendingFit) fit(m, false); }
}
window.addEventListener("hashchange", () => requestAnimationFrame(resizeMaps));

// Keep viewed map tiles for offline use (works on 127.0.0.1 / localhost without https).
if ("serviceWorker" in navigator) navigator.serviceWorker.register("/sw.js", { scope: "/" }).catch(() => {});
