const CACHE_NAME = 'cbf-inventory-static-v1';

// Static asset file extensions eligible for cache-first strategy
const STATIC_EXTENSIONS = [
  '.js',
  '.css',
  '.png',
  '.jpg',
  '.jpeg',
  '.svg',
  '.gif',
  '.webp',
  '.ico',
  '.woff',
  '.woff2',
  '.ttf',
  '.eot',
  '.json'
];

self.addEventListener('install', (event) => {
  self.skipWaiting();
});

self.addEventListener('activate', (event) => {
  event.waitUntil(
    caches.keys().then((keys) => {
      return Promise.all(
        keys.map((key) => {
          if (key !== CACHE_NAME) {
            return caches.delete(key);
          }
        })
      );
    }).then(() => self.clients.claim())
  );
});

self.addEventListener('fetch', (event) => {
  const request = event.request;

  // Only handle GET requests
  if (request.method !== 'GET') {
    return;
  }

  const url = new URL(request.url);

  /**
   * CRITICAL CACHING EXCLUSION:
   * DO NOT cache any API responses or transactional backend calls.
   * All Render cloud backend calls, local Offline HUB calls, and API routes
   * must always hit the network live to preserve real-time data integrity.
   */
  const isApiRequest =
    url.pathname.startsWith('/api') ||
    url.pathname.includes('/hub/') ||
    url.hostname.includes('onrender.com') ||
    url.port === '8000' ||
    (request.headers.get('accept')?.includes('application/json') && !url.pathname.endsWith('.json'));

  if (isApiRequest) {
    // Always fetch directly from network; do not cache or serve from cache
    return;
  }

  // Check if the request is for static web assets (JS/CSS/images/fonts)
  const isStaticAsset =
    STATIC_EXTENSIONS.some((ext) => url.pathname.endsWith(ext)) ||
    request.destination === 'script' ||
    request.destination === 'style' ||
    request.destination === 'image' ||
    request.destination === 'font';

  if (isStaticAsset) {
    // Cache-first strategy for static assets
    event.respondWith(
      caches.match(request).then((cachedResponse) => {
        if (cachedResponse) {
          return cachedResponse;
        }
        return fetch(request).then((networkResponse) => {
          if (!networkResponse || networkResponse.status !== 200 || networkResponse.type !== 'basic') {
            return networkResponse;
          }
          const responseToCache = networkResponse.clone();
          caches.open(CACHE_NAME).then((cache) => {
            cache.put(request, responseToCache);
          });
          return networkResponse;
        });
      })
    );
  }
});
