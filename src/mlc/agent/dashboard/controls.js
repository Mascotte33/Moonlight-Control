"use strict";

(() => {
  const LABELS = { pause: "PAUSE", resume: "RESUME", stop: "STOP" };
  const node = (id) => document.getElementById(id);
  let attempt = 0;
  let last = null;

  function report(outcome, text) {
    node("control-bar").dataset.outcome = outcome;
    node("control-status").textContent = text;
    node("control-retry").hidden = outcome !== "failed";
    node("control-retry").textContent = `Retry ${LABELS[last]}`;
  }

  async function send(cmd) {
    const mine = ++attempt;
    last = cmd;
    report("sending", `${LABELS[cmd]} sent, waiting for the bot`);
    const result = await sendCommand(cmd, LABELS[cmd]);
    if (mine === attempt) report(result.outcome, result.text);
  }

  for (const cmd of Object.keys(LABELS)) node(cmd)?.addEventListener("click", () => send(cmd));
  node("control-retry").addEventListener("click", () => send(last));
})();
