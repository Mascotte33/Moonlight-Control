"use strict";

(() => {
  const REFUSED = "the hub refused the token (401), go back to the fleet and enter it again";
  const node = (id) => document.getElementById(id);
  node("worker-name").textContent = workerName || "No worker chosen";
  document.title = workerName || "Moonlight Control";

  function problem(text) {
    node("card").dataset.kind = "stale";
    node("card").dataset.live = "null";
    node("card").querySelector('[data-field="state"]').textContent = "STALE";
    node("card").querySelector('[data-field="reason"]').textContent = text;
    node("card").querySelector('[data-field="live"]').textContent = "live_mode unknown";
  }

  function render(view, nowMs) {
    node("hub-status").hidden = !view.problem;
    node("hub-status").textContent = view.problem ? `Problem: ${view.problem}` : "";
    const row = view.rows.find((candidate) => candidate.name === workerName);
    if (row) fillCard(node("card"), row, view, nowMs);
    else problem(view.problem || "the hub does not know this worker");
  }

  fleetFeed({
    render,
    async refused() {
      phoneToken.forget();
      problem(REFUSED);
      const alerts = await pushLeave.forget();
      if (alerts !== "none") problem(`${REFUSED}. ${pushLeave.OUTCOME[alerts]}`);
    },
  }).start();
  node("screenshot-refresh").click();
  node("logs-refresh").click();
})();
