"use strict";

const TOKEN_KEY = "mlc.token";
const WS_PROTOCOL = "mlc.bearer";
const TICK_MS = 250;
const RETRY_MS = 1000;
const REFUSED = "Wrong token: the agent refused it.";
const REASONS = { agent: "agent unreachable", bot: "bot down", age: "no new state", "": "" };

const el = (id) => document.getElementById(id);
const view = { open: false, status: null, ts: null, seenAtMs: null };
let socket = null;
let session = 0;
let retry = null;

function showError(text) {
  el("error").textContent = text;
  el("error").hidden = false;
}

function showBoard(visible) {
  el("board").hidden = !visible;
  el("login").hidden = visible;
}

function duration(seconds) {
  const s = Math.floor(seconds);
  const hh = Math.floor(s / 3600);
  const mm = String(Math.floor((s % 3600) / 60)).padStart(2, "0");
  const ss = String(s % 60).padStart(2, "0");
  return `${hh}:${mm}:${ss}`;
}

function tick() {
  const result = freshness(view, Date.now(), FRESHNESS_LIMITS);
  el("board").dataset.freshness = result.level.toLowerCase();
  el("freshness").textContent = result.level;
  el("freshness-reason").textContent = REASONS[result.reason];
  el("age").textContent = result.ageS === null ? "no data" : `${result.ageS} s`;
}

function render(payload) {
  const snap = payload.snapshot;
  view.status = payload.status;
  if (!snap) {
    view.ts = null;
    view.seenAtMs = null;
  } else if (snap.ts !== view.ts) {
    view.ts = snap.ts;
    view.seenAtMs = Date.now();
  }
  el("bot-status").textContent = payload.status;
  el("bot-state").textContent = snap ? snap.bot.state : "-";
  el("uptime").textContent = snap ? duration(snap.bot.uptime_s) : "-";
  el("live-mode").textContent = snap ? String(snap.bot.live_mode) : "-";
  el("version").textContent = snap ? snap.bot.version : "-";
  el("updated").textContent = new Date().toLocaleTimeString();
  tick();
}

function reset() {
  session += 1;
  clearTimeout(retry);
  retry = null;
  if (socket) socket.close();
  socket = null;
  Object.assign(view, { open: false, status: null, ts: null, seenAtMs: null });
  return session;
}

function later(token, mine, text = "Agent does not answer.") {
  if (el("board").hidden) showError(`${text} Trying again with the saved token.`);
  retry = setTimeout(() => connect(token, mine, true), RETRY_MS);
}

function stream(token, mine) {
  const scheme = location.protocol === "https:" ? "wss:" : "ws:";
  socket = new WebSocket(`${scheme}//${location.host}/ws/state`, [WS_PROTOCOL, token]);
  socket.onmessage = (event) => {
    if (mine === session) render(JSON.parse(event.data));
  };
  socket.onclose = () => {
    if (mine !== session) return;
    socket = null;
    view.open = false;
    el("bot-status").textContent = "disconnected";
    tick();
    later(token, mine);
  };
}

function forget(text) {
  reset();
  sessionStorage.removeItem(TOKEN_KEY);
  showBoard(false);
  if (text) showError(text);
}

function loginFailed(text, mine) {
  const kept = sessionStorage.getItem(TOKEN_KEY);
  if (kept) later(kept, mine, text);
  else forget(text);
}

async function connect(token, mine, retrying) {
  let reply;
  let payload;
  try {
    reply = await fetch("/state", { headers: { Authorization: `Bearer ${token}` }, cache: "no-store" });
    payload = reply.ok ? await reply.json() : null;
  } catch {
    if (mine !== session) return;
    if (retrying) later(token, mine);
    else loginFailed("Agent unreachable.", mine);
    return;
  }
  if (mine !== session) return;
  if (reply.status === 401) {
    if (token === sessionStorage.getItem(TOKEN_KEY)) forget(REFUSED);
    else loginFailed(REFUSED, mine);
    return;
  }
  if (!reply.ok) {
    if (retrying) later(token, mine);
    else loginFailed(`Agent error ${reply.status}.`, mine);
    return;
  }
  sessionStorage.setItem(TOKEN_KEY, token);
  el("error").hidden = true;
  showBoard(true);
  view.open = true;
  render(payload);
  stream(token, mine);
}

el("login").addEventListener("submit", (event) => {
  event.preventDefault();
  const token = el("token").value.trim();
  el("token").value = "";
  connect(token, reset(), false);
});

el("logout").addEventListener("click", () => forget(""));

setInterval(tick, TICK_MS);

const saved = sessionStorage.getItem(TOKEN_KEY);
if (saved) connect(saved, reset(), true);
