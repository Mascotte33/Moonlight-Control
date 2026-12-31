"use strict";

(() => {
  const bar = document.getElementById("estop-bar");
  const reserve = () => document.body.style.setProperty("--bar", `${bar.offsetHeight}px`);
  new ResizeObserver(reserve).observe(bar, { box: "border-box" });
})();
