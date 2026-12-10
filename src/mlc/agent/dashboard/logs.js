"use strict";

(() => {
  const LINES = 200;
  const TIMEOUT_MS = 5000;
  const node = (id) => document.getElementById(id);
  let attempt = 0;

  function valid(body) {
    return body && Array.isArray(body.lines) && body.lines.every((line) => typeof line === "string");
  }

  function report(outcome, text) {
    node("logs-panel").dataset.outcome = outcome;
    node("logs-status").textContent = text;
  }

  function failure(reply) {
    if (reply.error === "timeout") return `Logs failed (timeout): no answer within ${TIMEOUT_MS / 1000} s`;
    if (reply.error) return "Logs failed: agent unreachable";
    if (reply.status === 401) return "Logs failed (401): no valid token, connect first";
    if (reply.status === 200) return "Logs failed: bad reply from the agent";
    return `Logs failed (${reply.status})${replyDetail(reply.body)}`;
  }

  async function refresh() {
    const mine = ++attempt;
    report("loading", "Loading logs");
    const reply = await agentRequest(`/logs?lines=${LINES}`, {
      timeoutMs: TIMEOUT_MS,
      read: (r) => r.json().catch(() => null),
    });
    if (mine !== attempt) return;
    if (reply.status !== 200 || !valid(reply.body)) {
      node("log-lines").textContent = "";
      report("failed", failure(reply));
      return;
    }
    node("log-lines").textContent = reply.body.lines.join("\n");
    const cut = reply.body.truncated ? ", older lines cut" : "";
    report("ok", `Last ${reply.body.lines.length} lines at ${new Date().toLocaleTimeString()}${cut}`);
  }

  node("logs-refresh").addEventListener("click", refresh);
})();
