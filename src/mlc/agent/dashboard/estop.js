"use strict";

(() => {
  const node = (id) => document.getElementById(id);
  let attempt = 0;

  function report(outcome, text) {
    node("estop-bar").dataset.outcome = outcome;
    node("estop-status").textContent = text;
    node("estop-retry").hidden = outcome !== "failed";
  }

  async function send() {
    const mine = ++attempt;
    report("sending", "E-STOP sent, waiting for the bot");
    const result = await sendCommand("estop", "E-STOP");
    if (mine === attempt) report(result.outcome, result.text);
  }

  node("estop").addEventListener("click", send);
  node("estop-retry").addEventListener("click", send);
})();
