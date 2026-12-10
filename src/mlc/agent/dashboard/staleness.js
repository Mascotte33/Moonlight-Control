"use strict";

const FRESHNESS_LIMITS = Object.freeze({ staleMs: 5000, downMs: 15000 });

function freshness(view, nowMs, limits) {
  const ageMs = view.ts === null || view.seenAtMs === null
    ? null
    : Math.max(nowMs - view.ts * 1000, nowMs - view.seenAtMs, 0);
  const ageS = ageMs === null ? null : Math.floor(ageMs / 1000);
  if (!view.open) return { level: "DISCONNECTED", reason: "agent", ageS };
  if (ageMs === null || !["ok", "stale"].includes(view.status) || ageMs > limits.downMs) {
    return { level: "DISCONNECTED", reason: "bot", ageS };
  }
  if (view.status !== "ok" || ageMs > limits.staleMs) return { level: "STALE", reason: "age", ageS };
  return { level: "LIVE", reason: "", ageS };
}
