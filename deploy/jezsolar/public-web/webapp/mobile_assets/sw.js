// Private pages, API responses and camera images always come directly from the station.
const offlinePage = `<!doctype html><html lang="ru"><head><meta charset="utf-8">
<meta name="viewport" content="width=device-width,initial-scale=1">
<meta name="theme-color" content="#385f9a"><title>Нет связи · JezSolar</title>
<style>*{box-sizing:border-box}body{margin:0;min-height:100vh;display:grid;place-items:center;background:#f4f7fb;color:#203247;font:16px/1.5 system-ui}main{width:min(90%,25rem)}h1{font-size:1.5rem}a{display:inline-block;padding:.65rem 1rem;background:#385f9a;color:white;border-radius:.5rem}</style>
</head><body><main><h1>Нет связи с JezSolar</h1><p>Для просмотра текущих показаний подключитесь к сети и повторите попытку.</p>
<a href="">Повторить</a></main></body></html>`;

self.addEventListener("install", event => event.waitUntil(self.skipWaiting()));
self.addEventListener("activate", event => event.waitUntil(self.clients.claim()));
self.addEventListener("fetch", event => {
  const req = event.request;
  if (req.method !== "GET" || req.mode !== "navigate") return;
  const url = new URL(req.url);
  if (url.origin !== self.location.origin || url.searchParams.has("download")) return;
  if (!["/", "/login/", "/meteo/", "/forecast/", "/alarms/"].includes(url.pathname)) return;
  event.respondWith(fetch(req).catch(() => new Response(offlinePage, {
    status: 503, headers: {"Content-Type": "text/html; charset=utf-8", "Cache-Control": "no-store"}
  })));
});
