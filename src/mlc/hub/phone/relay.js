"use strict";

const workerName = new URLSearchParams(location.search).get("worker") || "";

window.mlcPath = (path) => {
  if (path.startsWith("/api/")) return path;
  const [route, query] = path.split("?");
  return `/api/worker${route}?worker=${encodeURIComponent(workerName)}${query ? `&${query}` : ""}`;
};
