// LifeLine dashboard: keeps the street-map tiles this browser has shown, so the map still works
// offline. The browser loads tiles from OpenStreetMap itself (the normal way, within OSM's tile
// policy); every tile it shows is kept here. Offline, kept tiles come from here; tiles never viewed
// stay blank, and reports, phones and warning areas still show on the map's grid.
//
// To prepare for a field day: open the map while online and pan/zoom over the area once.
"use strict";

const CACHE = "lifeline-tiles-v1";
const TILE_HOST = "tile.openstreetmap.org";
const MAX_TILES = 6000;               // about 100 MB; the oldest go first
const REFRESH_AFTER_MS = 14 * 24 * 3600 * 1000;

self.addEventListener("install", () => self.skipWaiting());
self.addEventListener("activate", (e) => e.waitUntil(self.clients.claim()));

// Only exact tile addresses are handled: https://tile.openstreetmap.org/<z>/<x>/<y>.png with numbers
// in range. The address fetched is REBUILT from those numbers on the fixed host, so nothing a page
// puts in a URL can make this worker request any other address (no SSRF).
const TILE_PATH = /^\/(\d{1,2})\/(\d{1,7})\/(\d{1,7})\.png$/;

function tileUrl(raw) {
  let u;
  try { u = new URL(raw); } catch { return null; }
  if (u.protocol !== "https:" || u.hostname !== TILE_HOST || u.port || u.search || u.username) return null;
  const m = TILE_PATH.exec(u.pathname);
  if (!m) return null;
  const [z, x, y] = m.slice(1).map(Number);
  if (z > 19 || x >= 2 ** z || y >= 2 ** z) return null;
  return `https://${TILE_HOST}/${z}/${x}/${y}.png`;
}

self.addEventListener("fetch", (event) => {
  if (event.request.method !== "GET") return;
  const url = tileUrl(event.request.url);
  if (!url) return;                                   // not a map tile: the browser handles it as usual
  event.respondWith(tile(url));
});

async function tile(url) {
  const cache = await caches.open(CACHE);
  const request = new Request(url, { mode: "cors", credentials: "omit" });
  const kept = await cache.match(request);
  const keptAt = kept ? Number(kept.headers.get("x-kept-at") || 0) : 0;
  if (kept && Date.now() - keptAt < REFRESH_AFTER_MS) return kept;
  try {
    const fresh = await fetch(request);
    if (fresh.ok) {                                   // never keep an error or "blocked" answer
      const body = await fresh.clone().blob();
      const headers = new Headers(fresh.headers);
      headers.set("x-kept-at", String(Date.now()));
      await cache.put(request, new Response(body, { status: 200, headers }));
      trim(cache);
    }
    return fresh;
  } catch {
    return kept || new Response("", { status: 504, statusText: "offline, tile not kept" });
  }
}

async function trim(cache) {
  const keys = await cache.keys();
  for (let i = 0; i < keys.length - MAX_TILES; i++) await cache.delete(keys[i]);
}
