const CACHE_NAME = 'eduforge-pwa-f794dd33';
const PRECACHE_ASSETS = ["./", "./index.html", "./player.html", "./manifest.webmanifest", "./icons/icon-192.png", "./icons/icon-512.png", "./courses/chn-g8-u1.html", "./courses/chn-g8-u2.html", "./courses/chn-g8-u3.html", "./courses/chn-g8-u4.html", "./courses/chn-g8-u5.html", "./courses/chn-g8-u6.html", "./courses/eng-g8-u1.html", "./courses/eng-g8-u2.html", "./courses/eng-g8-u3.html", "./courses/eng-g8-u4.html", "./courses/eng-g8-u5.html", "./courses/eng-g8-u6.html", "./courses/eng-g8-u7.html", "./courses/eng-g8-u8.html", "./courses/his-g8-u1.html", "./courses/his-g8-u2.html", "./courses/his-g8-u3.html", "./courses/his-g8-u4.html", "./courses/his-g8-u5.html", "./courses/his-g8-u6.html", "./courses/his-g8-u7.html", "./courses/pol-g8-u1.html", "./courses/pol-g8-u2.html", "./courses/pol-g8-u3.html", "./courses/pol-g8-u4.html"];

self.addEventListener('install', (event) => {
  self.skipWaiting();
  event.waitUntil(
    caches.open(CACHE_NAME).then((cache) => cache.addAll(PRECACHE_ASSETS).catch(() => null))
  );
});

self.addEventListener('activate', (event) => {
  event.waitUntil(
    caches.keys().then((keys) => Promise.all(
      keys.filter((k) => k !== CACHE_NAME).map((k) => caches.delete(k))
    )).then(() => self.clients.claim())
  );
});

self.addEventListener('fetch', (event) => {
  if (event.request.method !== 'GET') return;
  event.respondWith(
    caches.match(event.request).then((cached) => {
      const networkFetch = fetch(event.request).then((res) => {
        if (res && res.status === 200 && res.type === 'basic') {
          const copy = res.clone();
          caches.open(CACHE_NAME).then((cache) => cache.put(event.request, copy));
        }
        return res;
      }).catch(() => cached);
      return cached || networkFetch;
    })
  );
});
