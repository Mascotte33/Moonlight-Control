from __future__ import annotations

import asyncio
import json

import httpx
from fastapi import HTTPException

from mlc.hub.targets import Worker

MAX_REPLY_BYTES = 8 * 1024 * 1024
AGENT_AUTH_STATUSES = (401, 403)


async def exchange(
    worker: Worker, method: str, path: str, auth: dict, timeout_s: float, body: dict | None
) -> tuple[int, bytes]:
    headers = {**auth, "Accept-Encoding": "identity"}
    async with (
        httpx.AsyncClient(timeout=httpx.Timeout(timeout_s), trust_env=False) as client,
        client.stream(method, f"{worker.url}{path}", headers=headers, json=body) as reply,
    ):
        content = bytearray()
        async for chunk in reply.aiter_raw():
            content += chunk
            if len(content) > MAX_REPLY_BYTES:
                raise HTTPException(502, "the agent reply is too large")
        return reply.status_code, bytes(content)


def json_object(content: bytes) -> dict:
    try:
        value = json.loads(content)
    except (ValueError, RecursionError):
        return {}
    return value if isinstance(value, dict) else {}


async def relay(
    worker: Worker,
    method: str,
    path: str,
    *,
    auth: dict,
    timeout_s: float,
    body: dict | None = None,
) -> bytes:
    try:
        status, content = await asyncio.wait_for(
            exchange(worker, method, path, auth, timeout_s, body), timeout_s
        )
    except (TimeoutError, httpx.TimeoutException) as exc:
        raise HTTPException(504, f"the agent did not answer within {timeout_s:g} s") from exc
    except (httpx.HTTPError, httpx.InvalidURL) as exc:
        raise HTTPException(502, f"the agent is unreachable ({type(exc).__name__})") from exc
    if status == 200:
        return content
    if status in AGENT_AUTH_STATUSES:
        raise HTTPException(502, "the agent refused the token of the hub")
    if status < 400:
        raise HTTPException(502, f"the agent answered {status}")
    detail = json_object(content).get("detail")
    if not isinstance(detail, str):
        detail = f"the agent answered {status}"
    raise HTTPException(status, detail)
