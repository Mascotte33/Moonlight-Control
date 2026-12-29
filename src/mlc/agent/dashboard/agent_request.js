"use strict";

async function agentRequest(path, { method = "GET", json, timeoutMs, read, signal }) {
  const abort = new AbortController();
  signal?.addEventListener("abort", () => abort.abort());
  const timer = setTimeout(() => abort.abort(), timeoutMs);
  const headers = { Authorization: `Bearer ${sessionStorage.getItem("mlc.token") || ""}` };
  if (json !== undefined) headers["Content-Type"] = "application/json";
  try {
    const reply = await fetch(path, {
      method,
      headers,
      body: json === undefined ? undefined : JSON.stringify(json),
      cache: "no-store",
      signal: abort.signal,
    });
    return { status: reply.status, body: await read(reply) };
  } catch (error) {
    if (abort.signal.aborted) return { status: null, error: "timeout" };
    return { status: null, error: (error && error.reason) || "unreachable" };
  } finally {
    clearTimeout(timer);
  }
}

function badReply(reason) {
  return Object.assign(new Error(reason), { reason });
}

function replyDetail(body) {
  return body && typeof body.detail === "string" ? `: ${body.detail}` : "";
}
