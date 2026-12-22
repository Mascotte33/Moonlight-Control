from __future__ import annotations

import json
import threading
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from typing import Any


class FakeTelegram:
    def __init__(self, port: int) -> None:
        self.messages: list[str] = []
        self.port = port
        received = self.messages

        class Handler(BaseHTTPRequestHandler):
            def do_POST(self) -> None:
                body = json.loads(self.rfile.read(int(self.headers["Content-Length"])))
                if self.path.endswith("/sendMessage"):
                    received.append(body["text"])
                chat = {"id": 1, "type": "private"}
                result = {"message_id": len(received), "date": 0, "chat": chat}
                data = json.dumps({"ok": True, "result": result}).encode()
                self.send_response(200)
                self.send_header("Content-Type", "application/json")
                self.send_header("Content-Length", str(len(data)))
                self.end_headers()
                self.wfile.write(data)

            def log_message(self, *_: Any) -> None:
                return

        self.server = ThreadingHTTPServer(("127.0.0.1", port), Handler)
        self.thread = threading.Thread(target=self.server.serve_forever, daemon=True)

    def start(self) -> None:
        self.thread.start()

    def stop(self) -> None:
        if self.thread.is_alive():
            self.server.shutdown()
            self.thread.join()
        self.server.server_close()

    def lines(self, status: str, alert: str, since: int = 0) -> list[str]:
        return [
            line
            for text in self.messages[since:]
            for line in text.splitlines()
            if line.startswith(f"{status} ") and f" {alert} (" in line
        ]
