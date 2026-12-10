"use strict";

(() => {
  const MAX_BYTES = 8 * 1024 * 1024;
  const TIMEOUT_MS = 15000;
  const node = (id) => document.getElementById(id);
  let attempt = 0;
  let shown = null;

  async function boundedPng(reply) {
    if (!reply.ok) return reply.json().catch(() => null);
    if (!(reply.headers.get("Content-Type") || "").startsWith("image/png")) {
      await reply.body.cancel();
      throw badReply("not_png");
    }
    if (Number(reply.headers.get("Content-Length") || 0) > MAX_BYTES) {
      await reply.body.cancel();
      throw badReply("too_large");
    }
    const reader = reply.body.getReader();
    const chunks = [];
    let size = 0;
    for (;;) {
      const { done, value } = await reader.read();
      if (done) break;
      size += value.length;
      if (size > MAX_BYTES) {
        await reader.cancel();
        throw badReply("too_large");
      }
      chunks.push(value);
    }
    return new Blob(chunks, { type: "image/png" });
  }

  function clear() {
    if (shown) URL.revokeObjectURL(shown);
    shown = null;
    node("screenshot-img").removeAttribute("src");
    node("screenshot-img").hidden = true;
  }

  function report(outcome, text) {
    node("screenshot-panel").dataset.outcome = outcome;
    node("screenshot-status").textContent = text;
  }

  function failure(reply) {
    if (reply.error === "too_large") return `Screenshot refused: larger than ${MAX_BYTES / 1048576} MiB`;
    if (reply.error === "timeout") return `Screenshot failed (timeout): no answer within ${TIMEOUT_MS / 1000} s`;
    if (reply.error === "not_png") return "Screenshot failed: the agent did not send a PNG";
    if (reply.error) return "Screenshot failed: agent unreachable";
    if (reply.status === 401) return "Screenshot failed (401): no valid token, connect first";
    return `Screenshot failed (${reply.status})${replyDetail(reply.body)}`;
  }

  async function refresh() {
    const mine = ++attempt;
    report("loading", "Capturing screenshot");
    const reply = await agentRequest("/screenshot", { timeoutMs: TIMEOUT_MS, read: boundedPng });
    if (mine !== attempt) return;
    if (reply.status !== 200) {
      clear();
      report("failed", failure(reply));
      return;
    }
    clear();
    shown = URL.createObjectURL(reply.body);
    node("screenshot-img").src = shown;
    node("screenshot-img").hidden = false;
    const kib = Math.ceil(reply.body.size / 1024);
    report("ok", `Screenshot taken at ${new Date().toLocaleTimeString()} (${kib} KiB)`);
  }

  node("screenshot-refresh").addEventListener("click", refresh);
})();
