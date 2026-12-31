"use strict";

const phoneToken = {
  KEY: "mlc.token",
  usable: (token) => /^[\x21-\x7e]+$/.test(token),
  stored: () => localStorage.getItem(phoneToken.KEY) || "",
  present: () => Boolean(phoneToken.stored()),
  load() {
    const token = localStorage.getItem(phoneToken.KEY);
    if (token) sessionStorage.setItem(phoneToken.KEY, token);
    else sessionStorage.removeItem(phoneToken.KEY);
  },
  save(token) {
    localStorage.setItem(phoneToken.KEY, token);
    phoneToken.load();
  },
  forget() {
    localStorage.removeItem(phoneToken.KEY);
    phoneToken.load();
  },
};

phoneToken.load();
window.addEventListener("storage", (event) => {
  if (event.key === phoneToken.KEY || event.key === null) phoneToken.load();
});
document.addEventListener("visibilitychange", () => {
  if (!document.hidden) phoneToken.load();
});
