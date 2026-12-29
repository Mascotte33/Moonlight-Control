"use strict";

(() => {
  function takeOverOnceInstalled(registration) {
    const takeOver = () => registration.waiting?.postMessage("take-over");
    const follow = () => registration.installing?.addEventListener("statechange", takeOver);
    registration.addEventListener("updatefound", follow);
    follow();
    takeOver();
  }

  if ("serviceWorker" in navigator) {
    navigator.serviceWorker.register("sw.js").then(takeOverOnceInstalled).catch(() => {});
  }
})();
