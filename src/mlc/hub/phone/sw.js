"use strict";

const CACHE = "mlc-phone-shell";
const NETWORK_MS = 3000;
const SHELL = [
  "/app/",
  "/app/index.html",
  "/app/worker.html",
  "/app/phone.css",
  "/app/token.js",
  "/app/relay.js",
  "/app/bar_space.js",
  "/app/fleet_feed.js",
  "/app/worker_card.js",
  "/app/push.js",
  "/app/card_picture.js",
  "/app/fleet.js",
  "/app/worker.js",
  "/app/register.js",
  "/app/manifest.webmanifest",
  "/app/icon-192.png",
  "/app/icon-512.png",
  "/app/shared/style.css",
  "/app/shared/agent_request.js",
  "/app/shared/command.js",
  "/app/shared/early_estop.js",
  "/app/shared/estop.js",
  "/app/shared/controls.js",
  "/app/shared/screenshot.js",
  "/app/shared/logs.js",
];

async function fromNetwork(path) {
  const reply = await fetch(path, { cache: "no-cache" });
  if (reply.ok) await (await caches.open(CACHE)).put(path, reply.clone());
  return reply;
}

async function shell(path) {
  const network = fromNetwork(path);
  const late = new Promise((resolve) => { setTimeout(resolve, NETWORK_MS); });
  const first = await Promise.race([network, late]).catch(() => null);
  if (first && first.ok) return first;
  return (await caches.match(path)) || network;
}

self.addEventListener("install", (event) => {
  self.skipWaiting();
  event.waitUntil(caches.open(CACHE).then((cache) => cache.addAll(SHELL)));
});

self.addEventListener("activate", (event) => event.waitUntil(self.clients.claim()));

self.addEventListener("fetch", (event) => {
  const url = new URL(event.request.url);
  if (event.request.method !== "GET" || url.origin !== self.location.origin) return;
  if (SHELL.includes(url.pathname)) event.respondWith(shell(url.pathname));
});

function alertFrom(data) {
  try {
    const { status, alert, worker, summary, tag } = data.json();
    if (alert && worker) {
      return {
        title: `${status === "resolved" ? "Resolved" : "Firing"}: ${alert}`,
        options: { body: summary ? `${worker}: ${summary}` : worker, tag, renotify: Boolean(tag) },
      };
    }
  } catch {
    // The browser revokes a subscription whose push shows no notification.
  }
  return { title: "Moonlight Control alert", options: { body: "Open the app to see the fleet." } };
}

self.addEventListener("push", (event) => {
  const { title, options } = alertFrom(event.data);
  event.waitUntil(self.registration.showNotification(title, { icon: "/app/icon-192.png", ...options }));
});

async function openApp() {
  const open = await self.clients.matchAll({ type: "window", includeUncontrolled: true });
  const app = open.find((client) => new URL(client.url).pathname.startsWith("/app/"));
  return app ? app.focus() : self.clients.openWindow("/app/");
}

self.addEventListener("notificationclick", (event) => {
  event.notification.close();
  event.waitUntil(openApp());
});
