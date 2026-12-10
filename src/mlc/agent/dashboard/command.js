"use strict";

const COMMAND_TIMEOUT_MS = 5000;

function commandFailure(label, status, body) {
  const detail = replyDetail(body);
  if (status === 504) return `${label} FAILED (504 timeout): the bot did not answer${detail}`;
  if (status === 502) return `${label} FAILED (502): bad reply from the bot${detail}`;
  if (status === 401) return `${label} FAILED (401): no valid token, connect first`;
  return `${label} FAILED (${status})${detail}`;
}

async function sendCommand(cmd, label) {
  const reply = await agentRequest("/command", {
    method: "POST",
    json: { cmd },
    timeoutMs: COMMAND_TIMEOUT_MS,
    read: (r) => r.json().catch(() => null),
  });
  if (reply.status === null) {
    const text = reply.error === "timeout"
      ? `${label} FAILED (timeout): no answer within ${COMMAND_TIMEOUT_MS / 1000} s`
      : `${label} FAILED: agent unreachable`;
    return { outcome: "failed", text };
  }
  const { status, body } = reply;
  if (status === 200 && body && body.ok === true) {
    return { outcome: "confirmed", text: `${label} confirmed by the bot at ${new Date().toLocaleTimeString()}` };
  }
  if (status === 200) {
    const why = body && typeof body.error === "string" ? `: ${body.error}` : "";
    return { outcome: "failed", text: `${label} REFUSED by the bot${why}` };
  }
  return { outcome: "failed", text: commandFailure(label, status, body) };
}
