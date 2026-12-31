"use strict";

function fleetFeed({ render, refused }) {
  const TIMEOUT_MS = 8000;
  const PAUSE_MS = 2000;
  const TOKEN_SCRIPT_RETRY_MS = 1000;
  const TOKEN_SCRIPT_TRIES = 10;
  let generation = 0;
  let unjudged = 0;
  let view = { rows: [], askedAt: null, receivedAt: null, problem: null };

  const show = () => render(view, Date.now());
  const tokenScriptLost = () => typeof phoneToken === "undefined";
  const again = (mine, ms) => setTimeout(() => { if (mine === generation) poll(mine); }, ms);

  async function poll(mine) {
    if (!tokenScriptLost()) phoneToken.load();
    const sent = sessionStorage.getItem("mlc.token") || "";
    const askedAt = performance.now();
    const reply = await agentRequest("/api/fleet", {
      timeoutMs: TIMEOUT_MS,
      read: (r) => r.json().catch(() => null),
    });
    if (mine !== generation) return;
    if (reply.status === 401 && tokenScriptLost()) {
      unjudged += 1;
      const gone = unjudged > TOKEN_SCRIPT_TRIES;
      view = {
        ...view,
        problem: gone ? "the app could not load its token, reload the page" : "the app is still loading its token",
      };
      show();
      again(mine, gone ? PAUSE_MS : TOKEN_SCRIPT_RETRY_MS);
      return;
    }
    unjudged = 0;
    if (reply.status === 401 && phoneToken.present() && phoneToken.stored() !== sent) {
      poll(mine);
      return;
    }
    if (reply.status === 401) {
      generation += 1;
      view = { rows: [], askedAt: null, receivedAt: null, problem: null };
      refused();
      return;
    }
    const rows = reply.status === 200 && reply.body && reply.body.workers;
    if (Array.isArray(rows)) view = { rows, askedAt, receivedAt: Date.now(), problem: null };
    else if (reply.error === "timeout") view = { ...view, problem: "the hub does not answer" };
    else if (reply.error) view = { ...view, problem: "the hub is unreachable" };
    else view = { ...view, problem: `bad reply from the hub (${reply.status})` };
    show();
    again(mine, PAUSE_MS);
  }

  setInterval(() => { if (view.receivedAt !== null) show(); }, 1000);
  document.addEventListener("visibilitychange", () => {
    if (!document.hidden && view.receivedAt !== null) show();
  });

  return {
    start() {
      view = { rows: [], askedAt: null, receivedAt: null, problem: null };
      poll(++generation);
    },
    stop() {
      generation += 1;
      view = { rows: [], askedAt: null, receivedAt: null, problem: null };
    },
  };
}
