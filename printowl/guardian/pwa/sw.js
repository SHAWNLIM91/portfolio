// The server injects the exact static allowlist and a digest of its contents.
const shell = __SHELL__;
const cacheName = 'printowl-shell-__REVISION__';
self.addEventListener('install', event => {
  event.waitUntil((async () => {
    const cache = await caches.open(cacheName);
    await cache.addAll(shell);
    await self.skipWaiting();
  })());
});
self.addEventListener('activate', event => {
  event.waitUntil((async () => {
    for (const key of await caches.keys()) {
      if (key.startsWith('printowl-shell-') && key !== cacheName) await caches.delete(key);
    }
    await self.clients.claim();
  })());
});
self.addEventListener('fetch', event => {
  const req = event.request;
  const url = new URL(req.url);
  if (req.method !== 'GET' || url.origin !== self.location.origin || url.search || !shell.includes(url.pathname)) return;
  // A denied request must stay denied. Only transport failures use the empty shell.
  event.respondWith(fetch(req).catch(async error => {
    const cached = await (await caches.open(cacheName)).match(url.pathname);
    if (cached) return cached;
    throw error;
  }));
});

self.addEventListener('push', event => {
  event.waitUntil((async () => {
    let data = {};
    try { data = event.data?.json() || {}; } catch { /* Show a generic visible notification. */ }
    await self.registration.showNotification(data.title || 'printowl', {
      body: data.body || '출력 상태를 확인하세요.',
      icon: '/app/icon-192.png',
      data: {printer: data.printer_id, section: data.section}
    });
    if (/^[a-f0-9]{64}$/.test(data.receipt)) {
      // Display and server-side receipt are independent when the VPN is asleep.
      await fetch('/api/v1/webpush/receipt', {
        method: 'POST', headers: {'Content-Type': 'application/json'},
        body: JSON.stringify({receipt: data.receipt}), redirect: 'error', cache: 'no-store'
      }).catch(() => {});
    }
  })());
});

self.addEventListener('notificationclick', event => {
  event.notification.close();
  const {printer, section} = event.notification.data || {};
  const tab = section === 'maintenance' ? 'maintenance' : 'print';
  const hash = '#' + tab + (/^(main|p1s-[a-f0-9]{16})$/.test(printer) ? '/' + printer : '');
  event.waitUntil((async () => {
    const windows = await self.clients.matchAll({type: 'window', includeUncontrolled: true});
    const active = windows.find(client => new URL(client.url).pathname === '/app/');
    if (active) {
      active.postMessage({hash});
      if (!active.focused) await active.focus().catch(() => {});
      return;
    }
    return self.clients.openWindow('/app/' + hash);
  })());
});
