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

self.addEventListener("fetch", (event) => {
  const url = new URL(event.request.url);
  if (url.hostname !== TILE_HOST || event.request.method !== "GET") return;   // everything else: untouched
  event.respondWith(tile(event.request));
});

async function tile(request) {
  const cache = await caches.open(CACHE);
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
