const CACHE_NAME = 'xigai-v__SW_CACHE_VERSION__';
const PRECACHE_STATIC_URLS = [
  './favicon.png',
  './logo.png',
  './icon-512.png',
  './manifest.webmanifest',
];

self.addEventListener('install', (event) => {
  event.waitUntil(
    caches
      .open(CACHE_NAME)
      .then(async (cache) => {
        await cache.addAll(PRECACHE_STATIC_URLS);
        const indexRes = await fetch('./index.html', { cache: 'reload' });
        if (indexRes.ok) {
          await cache.put('./index.html', indexRes.clone());
          await cache.put('./', indexRes);
        }
      })
      .then(() => self.skipWaiting()),
  );
});

self.addEventListener('activate', (event) => {
  event.waitUntil(
    caches
      .keys()
      .then((keys) =>
        Promise.all(keys.filter((k) => k !== CACHE_NAME).map((k) => caches.delete(k))),
      )
      .then(() => self.clients.claim()),
  );
});

async function fetchAndCache(request, isNavigate, cacheControlReload = false) {
  try {
    const response = await fetch(request, cacheControlReload ? { cache: 'no-cache' } : undefined);
    if (response && response.ok) {
      const cache = await caches.open(CACHE_NAME);
      await cache.put(request, response.clone());
      if (isNavigate) {
        const path = new URL(request.url).pathname;
        if (path === '/' || path.endsWith('/index.html')) {
          await cache.put('./index.html', response.clone());
          await cache.put('./', response.clone());
        }
      }
    }
    return response;
  } catch {
    return null;
  }
}

self.addEventListener('fetch', (event) => {
  const { request } = event;
  if (request.method !== 'GET') return;

  const url = new URL(request.url);
  if (url.origin !== self.location.origin) return;
  if (url.pathname === '/healthz' || url.pathname.startsWith('/api/')) return;

  const isNavigate = request.mode === 'navigate';
  const isDynamicJson = url.pathname.startsWith('/data/');

  // Network-first with ETag revalidation for HTML shell & /data/*.json so updates
  // take effect on the very first reload while keeping full offline fallback.
  if (isNavigate || isDynamicJson) {
    event.respondWith(
      caches.open(CACHE_NAME).then(async (cache) => {
        const networkResponse = await fetchAndCache(request, isNavigate, true);
        if (networkResponse && networkResponse.ok) return networkResponse;

        const cached =
          (await cache.match(request)) || (isNavigate ? await cache.match('./index.html') : null);
        if (cached) return cached;

        return networkResponse || Response.error();
      }),
    );
    return;
  }

  // Static assets (icons, manifest, images, hashed chunks): instant cache + background refresh
  event.respondWith(
    caches.open(CACHE_NAME).then(async (cache) => {
      const cached = await cache.match(request);
      if (cached) {
        event.waitUntil(fetchAndCache(request, false, false));
        return cached;
      }
      const networkResponse = await fetchAndCache(request, false, false);
      return networkResponse || Response.error();
    }),
  );
});
