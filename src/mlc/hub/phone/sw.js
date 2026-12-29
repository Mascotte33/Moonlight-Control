"use strict";

const CACHE = "mlc-phone-shell";
const NETWORK_MS = 3000;
const LOADS_KEPT = 8;
const SHELL = [
  "/app/",
  "/app/index.html",
  "/app/worker.html",
  "/app/phone.css",
  "/app/token.js",
  "/app/relay.js",
  "/app/estop_guard.js",
  "/app/bar_space.js",
  "/app/fleet_feed.js",
  "/app/worker_card.js",
  "/app/push_leave.js",
  "/app/push.js",
  "/app/card_picture.js",
  "/app/stop_all.js",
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

const loads = new Map();

async function refresh() {
  const cache = await caches.open(CACHE);
  await cache.addAll(SHELL.map((path) => new Request(path, { cache: "no-cache" })));
}

async function snapshot() {
  const replies = await (await caches.open(CACHE)).matchAll();
  return new Map(replies.map((reply) => [new URL(reply.url).pathname, reply]));
}

async function newestSnapshot(refreshed) {
  const late = new Promise((resolve) => { setTimeout(resolve, NETWORK_MS); });
  await Promise.race([refreshed, late]);
  return snapshot();
}

function startLoad(event) {
  const refreshed = refresh().catch(() => {});
  event.waitUntil(refreshed);
  const files = newestSnapshot(refreshed);
  loads.set(event.resultingClientId, files);
  if (loads.size > LOADS_KEPT) loads.delete(loads.keys().next().value);
  return files;
}

async function shell(path, files) {
  const reply = (await files).get(path);
  return reply ? reply.clone() : fetch(path, { cache: "no-cache" });
}

self.addEventListener("install", (event) => event.waitUntil(refresh()));

self.addEventListener("message", (event) => {
  if (event.data === "take-over") self.skipWaiting();
});

self.addEventListener("activate", (event) => event.waitUntil(self.clients.claim()));

self.addEventListener("fetch", (event) => {
  const url = new URL(event.request.url);
  if (event.request.method !== "GET" || url.origin !== self.location.origin) return;
  if (!SHELL.includes(url.pathname)) return;
  const files = event.request.mode === "navigate" ? startLoad(event) : loads.get(event.clientId) || snapshot();
  event.respondWith(shell(url.pathname, files));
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
