"use strict";

(() => {
  const REFUSED = "the hub refused the token (401), go back to the fleet and enter it again";
  const TOKEN_SCRIPT_RETRY_MS = 1000;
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

  let askedWithToken = Boolean(sessionStorage.getItem("mlc.token"));
  const feed = fleetFeed({
    render,
    async refused() {
      if (typeof phoneToken === "undefined") {
        setTimeout(feed.start, TOKEN_SCRIPT_RETRY_MS);
        return;
      }
      if (!askedWithToken && phoneToken.present()) {
        askedWithToken = true;
        feed.start();
        return;
      }
      phoneToken.forget();
      problem(REFUSED);
      const alerts = await pushLeave.forget();
      if (alerts !== "none") problem(`${REFUSED}. ${pushLeave.OUTCOME[alerts]}`);
    },
  });
  feed.start();
  node("screenshot-refresh").click();
  node("logs-refresh").click();
})();
