from __future__ import annotations

import json
import uuid
from typing import Any

import zmq

from mlc.contract import SCHEMA_VERSION, ContractError, validate


class BotUnreachable(Exception):
    pass


class BadReply(Exception):
    pass


class BotSocket:
    def __init__(self, endpoint: str, timeout_s: float = 2.0) -> None:
        self.endpoint = endpoint
        self.timeout_s = timeout_s

    def send(self, cmd: str) -> dict[str, Any]:
        request = {"schema_version": SCHEMA_VERSION, "id": f"agent-{uuid.uuid4().hex}", "cmd": cmd}
        validate("command", request)
        ctx = zmq.Context()
        try:
            sock = ctx.socket(zmq.REQ)
            sock.setsockopt(zmq.LINGER, 0)
            try:
                sock.connect(self.endpoint)
                sock.send_json(request, zmq.NOBLOCK)
                if not sock.poll(self.timeout_s * 1000):
                    raise BotUnreachable(f"no reply to {cmd!r} within {self.timeout_s:g} s")
                raw = sock.recv()
            except zmq.ZMQError as exc:
                raise BotUnreachable(f"command socket error: {exc}") from exc
        finally:
            ctx.destroy(linger=0)
        return check_reply(raw, request["id"])


def check_reply(raw: bytes, request_id: str) -> dict[str, Any]:
    try:
        reply = validate("reply", json.loads(raw))
    except (ValueError, ContractError) as exc:
        raise BadReply(f"reply breaks command.v1: {exc}") from exc
    if reply["id"] != request_id:
        raise BadReply(f"reply id {reply['id']!r} does not match {request_id!r}")
    return reply
