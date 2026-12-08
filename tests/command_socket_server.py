from __future__ import annotations

import json
import threading
from collections.abc import Callable
from typing import Any

import zmq

Handler = Callable[[dict[str, Any]], bytes | None]


class CommandSocketServer:
    def __init__(self, endpoint: str, handler: Handler) -> None:
        self.endpoint = endpoint
        self.handler = handler
        self.received: list[dict[str, Any]] = []
        self._stop = threading.Event()
        self._ready = threading.Event()
        self._thread = threading.Thread(target=self._run, daemon=True)

    def __enter__(self) -> CommandSocketServer:
        self._thread.start()
        self._ready.wait(5)
        return self

    def __exit__(self, *_: object) -> None:
        self._stop.set()
        self._thread.join(5)

    def _run(self) -> None:
        ctx = zmq.Context()
        sock = ctx.socket(zmq.ROUTER)
        sock.setsockopt(zmq.LINGER, 0)
        sock.bind(self.endpoint)
        self._ready.set()
        try:
            while not self._stop.is_set():
                if not sock.poll(50):
                    continue
                peer, empty, raw = sock.recv_multipart()
                request = json.loads(raw)
                self.received.append(request)
                reply = self.handler(request)
                if reply is not None:
                    sock.send_multipart([peer, empty, reply])
        finally:
            ctx.destroy(linger=0)


def json_reply(reply: dict[str, Any]) -> bytes:
    return json.dumps(reply).encode()
