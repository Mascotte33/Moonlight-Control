"use strict";

const STALE_AFTER_S = 10;
const CARD_KINDS = {
  starting: "busy",
  running: "running",
  paused: "paused",
  stopping: "busy",
  stopped: "stopped",
  error: "error",
};

function seconds(value) {
  return typeof value === "number" ? `${Math.max(0, Math.round(value))} s` : "unknown";
}

function workerView(row, view, nowMs) {
  const waited = (nowMs - view.receivedAt) / 1000;
  const age = typeof row.state_age_s === "number" ? row.state_age_s + waited : null;
  const stale = (reason) => ({ kind: "stale", label: "STALE", reason, live: null });
  if (waited > STALE_AFTER_S || waited < 0) return stale(`no answer from the hub for ${seconds(waited)}`);
  if (row.status === "unreachable") {
    return { kind: "unreachable", label: "UNREACHABLE", reason: row.error || "agent unreachable", live: null };
  }
  if (row.status !== "ok") return stale(row.error || "the agent does not answer");
  if (row.bot_status !== "ok") return stale(`agent says the bot is ${row.bot_status || "unknown"}`);
  if (age === null || Math.abs(age) > STALE_AFTER_S) return stale(`last state is ${seconds(age)} old`);
  if (!Object.hasOwn(CARD_KINDS, row.bot_state)) return stale("unknown bot state");
  return {
    kind: CARD_KINDS[row.bot_state],
    label: row.bot_state.toUpperCase(),
    reason: `state ${seconds(age)} old`,
    live: row.live_mode,
  };
}

function fillCard(card, row, view, nowMs) {
  const shown = workerView(row, view, nowMs);
  const text = (name, value) => { card.querySelector(`[data-field="${name}"]`).textContent = value; };
  card.dataset.kind = shown.kind;
  card.dataset.live = String(shown.live);
  text("name", row.name);
  text("state", shown.label);
  text("reason", shown.reason);
  text("live", shown.live === true ? "LIVE MODE ON" : shown.live === false ? "live_mode off" : "live_mode unknown");
  return shown;
}
