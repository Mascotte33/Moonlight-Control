"use strict";

(() => {
  const isEstop = (script) => script.tagName === "SCRIPT" && script.src.endsWith("/shared/estop.js");
  let tapped = false;
  let broken = false;

  function report(outcome, text) {
    document.getElementById("estop-bar").dataset.outcome = outcome;
    document.getElementById("estop-status").textContent = text;
  }

  function showBroken() {
    report("failed", "E-STOP FAILED: the app did not load, nothing was sent. Reload the page and tap again");
  }

  function early(event) {
    if (!event.target.closest("#estop")) return;
    tapped = true;
    if (broken) showBroken();
    else report("sending", "E-STOP tapped, not sent yet: the page is still loading");
  }

  function loaded(event) {
    if (!isEstop(event.target)) return;
    document.removeEventListener("click", early, true);
    if (tapped) document.getElementById("estop").click();
    else report("idle", "Ready");
  }

  function failed(event) {
    if (!isEstop(event.target)) return;
    broken = true;
    showBroken();
  }

  document.addEventListener("click", early, true);
  document.addEventListener("load", loaded, true);
  document.addEventListener("error", failed, true);
})();
