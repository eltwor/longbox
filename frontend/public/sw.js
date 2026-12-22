/// R8: Web Push, phone side — the service worker.
///
/// Served from the site root (`public/sw.js` -> `/sw.js`), so its scope is the
/// whole app. Dependency-free, and with no `fetch` handler: it never intercepts
/// or caches a request, it only receives push events and notification clicks.
///
/// The payload is R7's: `event.data.json()` answers
/// `{title, body, data: {..., url}}`, where `data.url` is RELATIVE on purpose
/// (`/#/volumes/<id>`), so the click handler resolves it against the app's own
/// origin before opening it — the phone opens the app, never the push service.
/// R10 adds an optional `data.cover_url`: an absolute URL to the allowlisted
/// cover proxy, shown as the notification's large image when present.
/// R10b also uses that cover as the notification's `icon` (the right-hand
/// image Android Chrome shows), falling back to the app icon when absent.

self.addEventListener("push", (event) => {
  let payload = null;
  try {
    payload = event.data.json();
  } catch {
    // A push with no JSON payload shows nothing rather than breaking the worker.
    payload = null;
  }
  if (!payload) return;
  const data = payload.data;
  const coverUrl =
    data && typeof data.cover_url === "string" && data.cover_url !== ""
      ? data.cover_url
      : null;
  const options = {
    body: payload.body,
    data,
    icon: coverUrl || "/pwa-192.png",
  };
  if (coverUrl) {
    options.image = coverUrl;
  }
  event.waitUntil(self.registration.showNotification(payload.title, options));
});

self.addEventListener("notificationclick", (event) => {
  event.notification.close();
  const data = event.notification.data || {};
  const url = typeof data.url === "string" && data.url !== "" ? data.url : "/";
  // Relative on purpose: resolve against the registration's scope (the app
  // origin). An absolute url passes through untouched.
  const target = new URL(url, self.registration.scope).href;
  event.waitUntil(self.clients.openWindow(target));
});
