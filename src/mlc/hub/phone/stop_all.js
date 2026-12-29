"use strict";

(() => {
  if (typeof agentRequest !== "function") return;
  const TIMEOUT_MS = 5000;
  // A browser allows six connections to one host and the fleet poll uses one, so a long list waits in line.
  const AT_ONCE = 5;
  const node = (id) => document.getElementById(id);
  let names = null;
  let problem = null;
  let waiting = false;
  let results = new Map();

  const named = (state) => [...results.keys()].filter((name) => results.get(name).state === state);

  function report(outcome, text) {
    const failed = named("failed");
    node("stop-note").hidden = outcome === "idle";
    node("stop-note").dataset.outcome = outcome;
    node("stop-status").textContent = text;
    node("stop-retry").hidden = !failed.length;
    node("stop-retry").textContent = `Retry failed (${failed.length})`;
    node("stop-results").replaceChildren(...[...failed, ...named("sending"), ...named("stopped")].map((name) => {
      const line = document.createElement("li");
      line.dataset.state = results.get(name).state;
      line.textContent = `${name}: ${results.get(name).text}`;
      return line;
    }));
  }

  function paint() {
    const failed = named("failed").length;
    const sending = named("sending").length;
    const stopped = `${named("stopped").length} of ${results.size} stopped`;
    if (failed) report("failed", `STOP ALL FAILED for ${failed}: ${stopped}${sending ? `, waiting for ${sending}` : ""}`);
    else if (sending) report("sending", `Stop all sent: ${stopped}, waiting for ${sending}`);
    else report("confirmed", `All stopped at ${new Date().toLocaleTimeString()}`);
  }

  function outcomeOf({ status, body, error }) {
    if (status === 200 && body && body.ok === true) return { state: "stopped", text: "stopped" };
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
    results.set(name, outcomeOf(reply));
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
    paint();
  }

  function sendToAll() {
    waiting = false;
    for (const name of named("stopped").concat(named("failed"))) if (!names.includes(name)) results.delete(name);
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
    reportWaiting();
  }

  function update(view) {
    problem = view.problem;
    if (view.receivedAt !== null) {
      const answers = (row) => row.status === "ok";
      names = [...view.rows.filter(answers), ...view.rows.filter((row) => !answers(row))].map((row) => row.name);
    }
    if (!waiting) return;
    if (names) sendToAll();
    else reportWaiting();
  }

  function close() {
    const open = [...named("failed"), ...named("sending")];
    const lost = waiting ? "STOP ALL FAILED: it was not sent." : "";
    const unsure = open.length ? `STOP ALL not confirmed for: ${open.join(", ")}.` : "";
    names = null;
    problem = null;
    waiting = false;
    results = new Map();
    holdPictures(false);
    report("idle", "");
    return lost || unsure;
  }

  node("stop-all").addEventListener("click", tap);
  node("stop-retry").addEventListener("click", () => send(named("failed")));
  node("stop-all").disabled = false;
  report("idle", "");
  window.stopAll = { update, close };
})();
