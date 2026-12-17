// Pearl Academy PWA Service Worker (Role-Isolated Offline Caches + Fast Static Cache + Web Push)
const STATIC_CACHE_NAME = "pearl-static-v2";
const PARENT_CACHE_NAME = "pearl-parent-v2";
const TEACHER_CACHE_NAME = "pearl-teacher-v2";
const ADMIN_CACHE_NAME = "pearl-admin-v2";
const ALL_ACTIVE_CACHES = new Set([
  STATIC_CACHE_NAME,
  PARENT_CACHE_NAME,
  TEACHER_CACHE_NAME,
  ADMIN_CACHE_NAME,
]);

const REQUIRED_PRECACHE_URLS = [
  "/static/pearl-theme.css",
  "/static/icon-192.png",
  "/static/icon-512.png",
  "/static/apple-touch-icon.png",
  "/static/favicon.png",
  "/static/manifest.json",
  "/static/manifest-teacher.json",
  "/static/manifest-admin.json"
];

function roleCacheForPath(pathname) {
  if (pathname === "/parent" || pathname === "/portal") return PARENT_CACHE_NAME;
  if (pathname === "/teacher") return TEACHER_CACHE_NAME;
  if (pathname === "/") return ADMIN_CACHE_NAME;
  return null;
}

function buildOfflineFallbackResponse(pathname) {
  const roleLabel = pathname === "/teacher"
    ? "Teacher Portal"
    : pathname === "/"
      ? "Admin Dashboard"
      : "Parent Portal";
  const html = `<!DOCTYPE html>
<html lang="en">
<head>
  <meta charset="UTF-8">
  <meta name="viewport" content="width=device-width, initial-scale=1.0">
  <title>Offline — Pearl Academy</title>
  <style>
    body { margin: 0; min-height: 100vh; display: flex; align-items: center; justify-content: center; background: #f6f8fa; color: #16232e; font-family: system-ui, -apple-system, sans-serif; padding: 24px; }
    .card { max-width: 360px; width: 100%; background: #ffffff; border: 1px solid #dce4ec; border-radius: 20px; padding: 28px 22px; text-align: center; box-shadow: 0 10px 25px rgba(15,76,92,.08); }
    img { width: 64px; height: 64px; border-radius: 16px; border: 2px solid #dce4ec; margin-bottom: 12px; }
    h1 { font-size: 18px; margin: 0 0 8px; }
    p { font-size: 13px; color: #526475; line-height: 1.5; margin: 0 0 18px; }
    button { background: #0f4c5c; color: #fff; border: 0; border-radius: 12px; padding: 11px 20px; font-weight: 700; font-size: 13px; cursor: pointer; width: 100%; }
  </style>
</head>
<body>
  <div class="card">
    <img src="/static/icon-192.png" alt="Pearl Academy">
    <h1>You're Offline</h1>
    <p>Pearl Academy ${roleLabel} needs an internet connection to load right now. Reconnect to Wi-Fi or mobile data and tap Retry.</p>
    <button onclick="window.location.reload()">Retry</button>
  </div>
</body>
</html>`;
  return new Response(html, {
    status: 503,
    statusText: "Offline",
    headers: { "Content-Type": "text/html; charset=utf-8" }
  });
}

self.addEventListener("install", (event) => {
  event.waitUntil(
    Promise.all([
      caches.open(STATIC_CACHE_NAME).then((cache) => cache.addAll(REQUIRED_PRECACHE_URLS)),
      caches.open(PARENT_CACHE_NAME).then((cache) => cache.add("/parent")).catch(() => {}),
    ]).then(() => self.skipWaiting())
  );
});

self.addEventListener("activate", (event) => {
  event.waitUntil(
    caches.keys()
      .then((keys) => Promise.all(
        keys
          .filter((k) => k.startsWith("pearl-") && !ALL_ACTIVE_CACHES.has(k))
          .map((k) => caches.delete(k))
      ))
      .then(() => self.clients.claim())
  );
});

self.addEventListener("message", (event) => {
  if (!event.data || event.data.type !== "CLEAR_PRIVATE_CACHE") return;
  const role = event.data.role || "parent";
  const targets = role === "teacher"
    ? [TEACHER_CACHE_NAME]
    : role === "admin"
      ? [ADMIN_CACHE_NAME]
      : role === "all"
        ? [PARENT_CACHE_NAME, TEACHER_CACHE_NAME, ADMIN_CACHE_NAME]
        : [PARENT_CACHE_NAME];
  const done = Promise.all(targets.map((name) => caches.delete(name))).catch(() => {});
  if (event.waitUntil) event.waitUntil(done);
  done.finally(() => {
    if (event.ports && event.ports[0]) {
      try { event.ports[0].postMessage({ cleared: true }); } catch (_) {}
    }
  });
});

function isStaticAsset(url) {
  if (url.origin === self.location.origin) {
    return url.pathname.startsWith("/static/");
  }
  return (
    url.hostname === "cdn.tailwindcss.com" ||
    url.hostname === "cdnjs.cloudflare.com"
  );
}

self.addEventListener("fetch", (event) => {
  const request = event.request;
  if (request.method !== "GET") return;
  const url = new URL(request.url);

  // 1. Static assets & CDN libraries: Stale-While-Revalidate
  if (isStaticAsset(url)) {
    event.respondWith(
      caches.open(STATIC_CACHE_NAME).then(async (cache) => {
        const cached = await cache.match(request);
        const networkPromise = fetch(request)
          .then((response) => {
            if (response && (response.ok || response.type === "opaque")) {
              cache.put(request, response.clone()).catch(() => {});
            }
            return response;
          })
          .catch(() => null);
        return cached || (await networkPromise) || new Response("Offline", { status: 503 });
      })
    );
    return;
  }

  // 2. Role-isolated HTML page navigations (/parent, /teacher, /): Network-First with own-role offline fallback
  if (url.origin === self.location.origin && request.mode === "navigate") {
    const roleCache = roleCacheForPath(url.pathname);
    const navKey = url.pathname === "/portal" ? "/parent" : url.pathname;
    event.respondWith(
      fetch(request, { cache: "no-store" })
        .then((response) => {
          if (roleCache && response && response.ok && !response.redirected) {
            const clone = response.clone();
            caches.open(roleCache).then((cache) => cache.put(navKey, clone)).catch(() => {});
          }
          return response;
        })
        .catch(async () => {
          if (roleCache) {
            const cache = await caches.open(roleCache);
            const cached = await cache.match(navKey) || await cache.match(request);
            if (cached) return cached;
          }
          return buildOfflineFallbackResponse(navKey);
        })
    );
  }
});

self.addEventListener("push", (event) => {
  let payload = {
    title: "Pearls Science & Quran Academy",
    body: "You have a new update from Pearls Science & Quran Academy.",
    url: "/parent",
    tag: "pearl-update"
  };
  try {
    if (event.data) {
      payload = Object.assign(payload, event.data.json());
    }
  } catch (e) {
    if (event.data) {
      payload.body = event.data.text();
    }
  }

  // Always show the phone (tray) notification first. Then tell any open
  // parent portal tab so its in-app bell refreshes without a reload.
  const showInTray = self.registration.showNotification(payload.title, {
    body: payload.body,
    icon: "/static/icon-192.png",
    badge: "/static/favicon.png",
    tag: payload.tag || "pearl-update",
    renotify: true,
    data: { url: payload.url || "/parent" }
  });
  const tellOpenParentTabs = self.clients.matchAll({ type: "window", includeUncontrolled: true })
    .then((clients) => {
      for (const client of clients) {
        try {
          const path = new URL(client.url).pathname;
          if (path === "/parent" || path === "/portal" || path === "/") {
            client.postMessage({ type: "PUSH_RECEIVED", tag: payload.tag || "" });
          }
        } catch (_) {}
      }
    })
    .catch(() => {});
  event.waitUntil(Promise.all([showInTray, tellOpenParentTabs]));
});

self.addEventListener("notificationclick", (event) => {
  event.notification.close();
  let targetUrl = new URL("/parent", self.location.origin);
  try {
    const requested = new URL(event.notification.data?.url || "/parent", self.location.origin);
    if (requested.origin === self.location.origin) targetUrl = requested;
  } catch (_) {}
  if (targetUrl.pathname === "/parent" || targetUrl.pathname === "/portal") {
    // An already-open browser can receive the message; a cold launch uses the query flag.
    targetUrl.searchParams.set("alerts", "1");
  }
  event.waitUntil(
    self.clients.matchAll({ type: "window", includeUncontrolled: true }).then((clients) => {
      for (const client of clients) {
        try {
          const clientUrl = new URL(client.url);
          const sameParentPortal = ["/parent", "/portal"].includes(clientUrl.pathname)
            && ["/parent", "/portal"].includes(targetUrl.pathname);
          if (clientUrl.origin === targetUrl.origin && (clientUrl.pathname === targetUrl.pathname || sameParentPortal)
            && "focus" in client) {
            try {
              client.postMessage({ type: "PUSH_NOTIFICATION_CLICK", url: targetUrl.href });
            } catch (_) {}
            return client.focus();
          }
        } catch (_) {}
      }
      if (self.clients.openWindow) {
        return self.clients.openWindow(targetUrl.href);
      }
    })
  );
});
