"use strict";

(() => {
  if (window.earlyEstop) return;
  window.earlyEstop = true;

  const RETRY_MS = 1000;
  const TOKEN_KEY = "mlc.token";
  const NAMES = ["estop.js", "relay.js", "token.js"];
  const bar = () => document.getElementById("estop-bar");
  const lost = new Set();
  let tapped = false;
  let broken = false;
  let waiting = true;

  function scriptName(node) {
    if (node.tagName !== "SCRIPT") return undefined;
    return NAMES.find((name) => node.src.endsWith(`/${name}`));
  }

  function relayRan() {
    const { needs } = bar().dataset;
    return !needs || typeof window[needs] === "function";
  }

  function works() {
    const tokenKnown = !lost.has("token.js") || Boolean(sessionStorage.getItem(TOKEN_KEY));
    return Boolean(bar().dataset.armed) && relayRan() && tokenKnown;
  }

  function report(outcome, text) {
    bar().dataset.outcome = outcome;
    document.getElementById("estop-status").textContent = text;
  }

  function showWaiting() {
    waiting = true;
    if (broken || lost.size) {
      const what = bar().dataset.needs ? "app" : "page";
      const kept = tapped && !broken ? ", or keep it open: this tap is sent once if the script loads" : "";
      report("failed", `E-STOP FAILED: the ${what} did not load, nothing was sent. Reload the page and tap again${kept}`);
    } else if (tapped) {
      report("sending", "E-STOP tapped, not sent yet: the page is still loading");
    } else {
      report("idle", "Loading");
    }
  }

  function settle() {
    if (!works()) {
      showWaiting();
      return;
    }
    if (tapped) {
      tapped = false;
      document.getElementById("estop").click();
    } else if (waiting) {
      report("idle", "Ready");
    }
    waiting = false;
  }

  function early(event) {
    if (!event.target.closest("#estop") || works()) return;
    event.preventDefault();
    if (bar().dataset.armed) event.stopPropagation();
    tapped = true;
    showWaiting();
  }

  function loaded(event) {
    const name = scriptName(event.target);
    if (!name) return;
    lost.delete(name);
    if (name === "estop.js" && !bar().dataset.armed) broken = true;
    if (name === "relay.js" && !relayRan()) broken = true;
    settle();
  }

  function requestAgain(script) {
    const again = document.createElement("script");
    again.src = script.src;
    script.replaceWith(again);
  }

  function failed(event) {
    const name = scriptName(event.target);
    if (!name) return;
    lost.add(name);
    settle();
    setTimeout(requestAgain, RETRY_MS, event.target);
  }

  function adoptUnsentTap() {
    const unsent = document.getElementById("estop-unsent");
    if (!unsent || !("popover" in unsent) || !unsent.matches(":popover-open")) return;
    unsent.hidePopover();
    tapped = true;
    settle();
  }

  document.addEventListener("click", early, true);
  document.addEventListener("load", loaded, true);
  document.addEventListener("error", failed, true);
  adoptUnsentTap();
})();
