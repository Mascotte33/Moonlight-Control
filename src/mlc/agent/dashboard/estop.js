"use strict";

(() => {
  const TIMEOUT_MS = 5000;
  const TOKEN_KEY = "mlc.token";
  const node = (id) => document.getElementById(id);
  let attempt = 0;

  function report(outcome, text) {
    node("estop-bar").dataset.outcome = outcome;
    node("estop-status").textContent = text;
    node("estop-retry").hidden = outcome !== "failed";
  }

  function failure(status, body) {
    const detail = body && typeof body.detail === "string" ? `: ${body.detail}` : "";
    if (status === 504) return `E-STOP FAILED (504 timeout): the bot did not answer${detail}`;
    if (status === 502) return `E-STOP FAILED (502): bad reply from the bot${detail}`;
    if (status === 401) return "E-STOP FAILED (401): no valid token, connect first";
    return `E-STOP FAILED (${status})${detail}`;
  }

  async function send() {
    const mine = ++attempt;
    report("sending", "E-STOP sent, waiting for the bot");
    const abort = new AbortController();
    const timer = setTimeout(() => abort.abort(), TIMEOUT_MS);
    let status;
    let body = null;
    try {
      const reply = await fetch(window.mlcPath ? window.mlcPath("/command") : "/command", {
        method: "POST",
        headers: {
          Authorization: `Bearer ${sessionStorage.getItem(TOKEN_KEY) || ""}`,
          "Content-Type": "application/json",
        },
        body: JSON.stringify({ cmd: "estop" }),
        cache: "no-store",
        signal: abort.signal,
      });
      status = reply.status;
      body = await reply.json().catch(() => null);
    } catch {
      if (mine !== attempt) return;
      report("failed", abort.signal.aborted
        ? `E-STOP FAILED (timeout): no answer within ${TIMEOUT_MS / 1000} s`
        : "E-STOP FAILED: agent unreachable");
      return;
    } finally {
      clearTimeout(timer);
    }
    if (mine !== attempt) return;
    if (status === 200 && body && body.ok === true) {
      report("confirmed", `E-STOP confirmed by the bot at ${new Date().toLocaleTimeString()}`);
    } else if (status === 200) {
      const why = body && typeof body.error === "string" ? `: ${body.error}` : "";
      report("failed", `E-STOP REFUSED by the bot${why}`);
    } else {
      report("failed", failure(status, body));
    }
  }

  node("estop").addEventListener("click", send);
  node("estop-retry").addEventListener("click", send);
})();
