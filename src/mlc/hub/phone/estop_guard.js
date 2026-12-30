"use strict";

(() => {
  const unsent = document.getElementById("estop-unsent");
  if (!unsent || window.earlyEstop) return;
  unsent.textContent = "E-STOP FAILED: not sent, the app did not load. Reload the page and tap again";
  document.getElementById("estop-bar").dataset.outcome = "failed";
  document.getElementById("estop-status").textContent =
    "E-STOP FAILED: the app did not load, nothing was sent. Reload the page and tap again";
})();
