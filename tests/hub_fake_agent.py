from __future__ import annotations

import json
import threading
import time
from contextlib import contextmanager
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

HEALTH = {"agent": "ok", "bot": "ok"}


def state(ts):
    return {"status": "ok", "snapshot": {"ts": ts, "bot": {"state": "hunting", "live_mode": False}}}


@contextmanager
def fake_agent(delay_s=0.0, body=None, status=200, raw=None):
    seen = []

    class Handler(BaseHTTPRequestHandler):
        def handle_one(self):
            seen.append((self.command, self.path, self.headers.get("Authorization")))
            time.sleep(delay_s)
            payload = (
                raw
                if raw is not None
                else json.dumps(
                    body
                    if body is not None
                    else (HEALTH if self.path == "/health" else state(time.time()))
                ).encode()
            )
            self.send_response(status)
            self.send_header("Content-Length", str(len(payload)))
            self.end_headers()
            self.wfile.write(payload)

        do_GET = do_POST = handle_one

        def log_message(self, *args):
            pass

    server = ThreadingHTTPServer(("127.0.0.1", 0), Handler)
    server.daemon_threads = True
    thread = threading.Thread(target=server.serve_forever, daemon=True)
    thread.start()
    try:
        yield f"http://127.0.0.1:{server.server_port}", seen
    finally:
        server.shutdown()
        server.server_close()
