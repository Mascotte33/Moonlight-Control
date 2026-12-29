"use strict";

(() => {
  const isScript = (node, name) => node.tagName === "SCRIPT" && node.src.endsWith(`/${name}`);
  let tapped = false;
  let broken = false;

  function report(outcome, text) {
    document.getElementById("estop-bar").dataset.outcome = outcome;
    document.getElementById("estop-status").textContent = text;
  }

  function showBroken() {
    report("failed", "E-STOP FAILED: the page did not load, nothing was sent. Reload the page and tap again");
  }

  function early(event) {
    if (!event.target.closest("#estop")) return;
    event.preventDefault();
    tapped = true;
    if (broken) showBroken();
    else report("sending", "E-STOP tapped, not sent yet: the page is still loading");
  }

  function loaded(event) {
    if (!isScript(event.target, "estop.js")) return;
    if (!document.getElementById("estop-bar").dataset.armed) {
      broken = true;
      showBroken();
      return;
    }
    document.removeEventListener("click", early, true);
    if (tapped) document.getElementById("estop").click();
    else if (!document.getElementById("estop-bar").dataset.needs) report("idle", "Ready");
  }

  function failed(event) {
    if (!["estop.js", "relay.js"].some((name) => isScript(event.target, name))) return;
    broken = true;
    showBroken();
  }

  document.addEventListener("click", early, true);
  document.addEventListener("load", loaded, true);
  document.addEventListener("error", failed, true);
})();
