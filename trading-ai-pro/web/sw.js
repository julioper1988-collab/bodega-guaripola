/* Service worker: solo notificaciones push (sin caché offline para no mostrar datos viejos). */
self.addEventListener("install", () => self.skipWaiting());
self.addEventListener("activate", (e) => e.waitUntil(self.clients.claim()));
self.addEventListener("push", (e) => {
  let d = {};
  try { d = e.data ? e.data.json() : {}; } catch { d = { title: "Trading AI Pro", body: e.data && e.data.text() }; }
  e.waitUntil(self.registration.showNotification(d.title || "Trading AI Pro",
    { body: d.body || "", tag: d.tag, data: d.data || {}, icon: "icon-192.png", badge: "icon-192.png" }));
});
self.addEventListener("notificationclick", (e) => {
  e.notification.close();
  e.waitUntil(self.clients.matchAll({ type: "window", includeUncontrolled: true }).then((cs) => {
    for (const c of cs) if ("focus" in c) return c.focus();
    return self.clients.openWindow("/");
  }));
});
