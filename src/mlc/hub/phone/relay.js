"use strict";

const workerName = new URLSearchParams(location.search).get("worker") || "";
const directFetch = window.fetch.bind(window);

function relayPath(path) {
  if (path.startsWith("/api/")) return path;
  const [route, query] = path.split("?");
  return `/api/worker${route}?worker=${encodeURIComponent(workerName)}${query ? `&${query}` : ""}`;
}

window.fetch = (path, options) => directFetch(relayPath(path), options);
