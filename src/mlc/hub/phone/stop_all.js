"use strict";

(() => {
  if (typeof agentRequest !== "function") return;
  const TIMEOUT_MS = 5000;
  // A browser allows six connections to one host and the fleet poll uses one, so a long list waits in line.
  const AT_ONCE = 5;
  const ACTIVE = ["starting", "running"];
  const KEY = "mlc.stop-all";
  const UNANSWERED = { state: "failed", text: "NOT CONFIRMED, the page was left before the answer" };
  const node = (id) => document.getElementById(id);
  let names = null;
  let problem = null;
  let waiting = false;
  let lost = false;
  let restored = false;
  let unsaved = false;
  let leaving = false;
  let tappedAt = null;
  let results = new Map();

  const named = (state) => [...results.keys()].filter((name) => results.get(name).state === state);
  const clockGap = () => Date.now() - performance.now();
  const since = () => (restored ? `. Tapped ${new Date(tappedAt).toLocaleString()}, before this page was opened` : "");

  function remember() {
    const open = waiting || lost || named("stopped").length < results.size;
    const rows = [...results].map(([name, { state, text, at }]) => ({ name, state, text, at: at + clockGap() }));
    try {
      if (open) localStorage.setItem(KEY, JSON.stringify({ tappedAt, unsent: waiting || lost, rows }));
      else localStorage.removeItem(KEY);
      unsaved = false;
    } catch {
      unsaved = true;
    }
  }

  function remembered() {
    try {
      const { tappedAt: at, unsent, rows } = JSON.parse(localStorage.getItem(KEY));
      const usable = Number.isFinite(at) && Array.isArray(rows) && rows.every((row) => typeof row?.name === "string");
      return usable ? { at, unsent: unsent === true, rows } : null;
    } catch {
      return null;
    }
  }

  function resultFrom({ state, text, at }) {
    if (state === "stopped" && Number.isFinite(at)) return { state, text: "stopped", at: at - clockGap() };
    if (["failed", "active", "unsent"].includes(state) && typeof text === "string") return { state, text };
    return UNANSWERED;
  }

  function restore() {
    const record = remembered();
    waiting = false;
    lost = Boolean(record?.unsent);
    restored = Boolean(record);
    tappedAt = record ? record.at : null;
    results = new Map((record?.rows ?? []).map((row) => [row.name, resultFrom(row)]));
    holdPictures(false);
    if (lost || results.size) paint();
    else report("idle", "");
  }

  function report(outcome, text) {
    const failed = named("failed");
    node("stop-note").hidden = outcome === "idle";
    node("stop-note").dataset.outcome = outcome;
    node("stop-status").textContent = text;
    node("stop-retry").hidden = !failed.length;
    node("stop-retry").textContent = `Retry failed (${failed.length})`;
    node("stop-results").replaceChildren(...[...failed, ...["active", "unsent", "sending", "stopped"].flatMap(named)].map((name) => {
      const line = document.createElement("li");
      line.dataset.state = results.get(name).state;
      line.textContent = `${name}: ${results.get(name).text}`;
      return line;
    }));
    remember();
  }

  function paint() {
    if (waiting) {
      reportWaiting();
      return;
    }
    if (lost) {
      report("failed", `STOP ALL FAILED: it was not sent, the page was left too early. Tap Stop all again${since()}`);
      return;
    }
    const failed = named("failed").length;
    const sending = named("sending").length;
    const stopped = `${named("stopped").length} of ${results.size} stopped`;
    if (failed) report("failed", `STOP ALL FAILED for ${failed}: ${stopped}${sending ? `, waiting for ${sending}` : ""}${since()}`);
    else if (sending) report("sending", `Stop all sent: ${stopped}, waiting for ${sending}`);
    else if (named("stopped").length < results.size) report("failed", `NOT ALL STOPPED: ${stopped}. Tap Stop all to stop every worker${since()}`);
    else report("confirmed", `All stopped at ${new Date().toLocaleTimeString()}`);
  }

  function outcomeOf({ status, body, error }) {
    if (status === 200 && body && body.ok === true) return { state: "stopped", text: "stopped", at: performance.now() };
    if (status === 200) {
      const why = body && typeof body.error === "string" ? `: ${body.error}` : "";
      return { state: "failed", text: `FAILED, refused by the bot${why}` };
    }
    if (status !== null) return { state: "failed", text: `FAILED (${status})${replyDetail(body)}` };
    return { state: "failed", text: error === "timeout" ? "FAILED, no answer in time" : "FAILED, the hub is unreachable" };
  }

  async function stop(name, timeoutMs, mine) {
    const reply = await agentRequest(`/api/worker/command?worker=${encodeURIComponent(name)}`, {
      method: "POST",
      json: { cmd: "estop" },
      timeoutMs,
      read: (r) => r.json().catch(() => null),
    });
    if (mine !== results) return;
    results.set(name, leaving && reply.error ? UNANSWERED : outcomeOf(reply));
    if (!named("sending").length) holdPictures(false);
    paint();
  }

  function holdPictures(held) {
    if (typeof cardPictures !== "undefined") cardPictures.hold(held);
  }

  function send(wanted) {
    const idle = wanted.filter((name) => results.get(name)?.state !== "sending");
    idle.forEach((name) => results.set(name, { state: "sending", text: "waiting" }));
    const timeoutMs = TIMEOUT_MS * Math.ceil(named("sending").length / AT_ONCE);
    idle.forEach((name) => stop(name, timeoutMs, results));
    holdPictures(true);
    restored = false;
    tappedAt = Date.now();
    paint();
  }

  function sendToAll() {
    waiting = false;
    lost = false;
    for (const name of results.keys()) if (!names.includes(name) && results.get(name).state !== "sending") results.delete(name);
    if (names.length) send(names);
    else report("failed", "STOP ALL FAILED: the hub has no workers, nothing was sent");
  }

  function reportWaiting() {
    if (problem) report("failed", `STOP ALL FAILED: not sent yet, ${problem}. Keep this page open: it is sent when the hub answers`);
    else report("sending", "Stop all tapped, not sent yet: the worker list is still loading");
  }

  function tap() {
    if (names) {
      sendToAll();
      return;
    }
    waiting = true;
    lost = false;
    restored = false;
    tappedAt = Date.now();
    reportWaiting();
  }

  function recheck(view) {
    if (!results.size || view.askedAt === null) return;
    let changed = false;
    const mark = (name, result) => {
      results.set(name, result);
      changed = true;
    };
    for (const row of view.rows) {
      const result = results.get(row.name);
      if (!result) mark(row.name, { state: "unsent", text: "no stop was sent" });
      else if (result.state === "stopped" && ACTIVE.includes(row.bot_state) && typeof row.state_age_s === "number") {
        const sampledAt = view.askedAt - Math.max(0, row.state_age_s) * 1000;
        if (sampledAt > result.at) mark(row.name, { state: "active", text: `${row.bot_state} again, seen at ${new Date().toLocaleTimeString()}` });
      }
    }
    if (changed) paint();
  }

  function update(view) {
    problem = view.problem;
    if (view.receivedAt !== null) {
      const answers = (row) => row.status === "ok";
      names = [...view.rows.filter(answers), ...view.rows.filter((row) => !answers(row))].map((row) => row.name);
    }
    if (!waiting) {
      recheck(view);
      return;
    }
    if (names) sendToAll();
    else reportWaiting();
  }

  function close() {
    const open = ["failed", "active", "unsent", "sending"].flatMap(named);
    const unsent = waiting || lost ? "STOP ALL FAILED: it was not sent." : "";
    const unsure = open.length ? `STOP ALL not confirmed for: ${open.join(", ")}.` : "";
    names = null;
    problem = null;
    waiting = false;
    lost = false;
    results = new Map();
    holdPictures(false);
    report("idle", "");
    return [unsent, unsure].filter(Boolean).join(" ");
  }

  node("stop-all").addEventListener("click", tap);
  node("stop-retry").addEventListener("click", () => send(named("failed")));
  node("stop-all").disabled = false;
  restore();
  window.addEventListener("pagehide", () => {
    leaving = true;
  });
  window.addEventListener("pageshow", (event) => {
    leaving = false;
    if (event.persisted && !waiting && !unsaved) restore();
  });
  window.stopAll = { update, close };
})();
