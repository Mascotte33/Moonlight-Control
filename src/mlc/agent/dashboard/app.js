"use strict";

const TOKEN_KEY = "mlc.token";
const WS_PROTOCOL = "mlc.bearer";

const el = (id) => document.getElementById(id);
let socket = null;

function showError(text) {
  el("error").textContent = text;
  el("error").hidden = false;
}

function showBoard(visible) {
  el("board").hidden = !visible;
  el("login").hidden = visible;
}

function render(payload) {
  el("bot-status").textContent = payload.status;
  el("updated").textContent = new Date().toLocaleTimeString();
}

function stream(token) {
  const scheme = location.protocol === "https:" ? "wss:" : "ws:";
  socket = new WebSocket(`${scheme}//${location.host}/ws/state`, [WS_PROTOCOL, token]);
  socket.onmessage = (event) => render(JSON.parse(event.data));
  socket.onclose = () => { el("bot-status").textContent = "disconnected"; };
}

function forget(text) {
  sessionStorage.removeItem(TOKEN_KEY);
  if (socket) socket.close();
  socket = null;
  showBoard(false);
  if (text) showError(text);
}

async function connect(token) {
  let reply;
  try {
    reply = await fetch("/state", { headers: { Authorization: `Bearer ${token}` }, cache: "no-store" });
  } catch {
    forget("Agent unreachable.");
    return;
  }
  if (reply.status === 401) {
    forget("Wrong token: the agent refused it.");
    return;
  }
  if (!reply.ok) {
    forget(`Agent error ${reply.status}.`);
    return;
  }
  sessionStorage.setItem(TOKEN_KEY, token);
  el("error").hidden = true;
  showBoard(true);
  render(await reply.json());
  stream(token);
}

el("login").addEventListener("submit", (event) => {
  event.preventDefault();
  const token = el("token").value.trim();
  el("token").value = "";
  connect(token);
});

el("logout").addEventListener("click", () => forget(""));

const saved = sessionStorage.getItem(TOKEN_KEY);
if (saved) connect(saved);
