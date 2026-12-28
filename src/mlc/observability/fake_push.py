from __future__ import annotations

import json
import threading
from collections import deque
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

from cryptography.hazmat.primitives.asymmetric import ec
from cryptography.hazmat.primitives.ciphers.aead import AESGCM

from mlc.hub.push_keys import b64url, public_point
from mlc.hub.webpush import LAST_RECORD, content_keys

AUTH = b"fake-push-auth-1"


class FakePush:
    def __init__(self, port: int = 0) -> None:
        self.private = ec.generate_private_key(ec.SECP256R1())
        self.messages: list[dict] = []
        self.requests: list[tuple[str, dict[str, str]]] = []
        self.replies: deque[int] = deque()
        push = self

        class Handler(BaseHTTPRequestHandler):
            def do_POST(self) -> None:
                body = self.rfile.read(int(self.headers["Content-Length"]))
                push.requests.append((self.path, dict(self.headers.items())))
                status = push.replies.popleft() if push.replies else 201
                if status == 201:
                    try:
                        push.messages.append(json.loads(push.decrypt(body)))
                    except Exception:  # noqa: BLE001 any undecryptable body is a bad request
                        status = 400
                self.send_response(status)
                self.send_header("Content-Length", "0")
                self.end_headers()

            def log_message(self, *args) -> None:
                pass

        self._server = ThreadingHTTPServer(("127.0.0.1", port), Handler)
        self.port = self._server.server_address[1]
        self._thread = threading.Thread(target=self._server.serve_forever, daemon=True)

    @property
    def origin(self) -> str:
        return f"http://127.0.0.1:{self.port}"

    def start(self) -> None:
        self._thread.start()

    def stop(self) -> None:
        if self._thread.is_alive():
            self._server.shutdown()
            self._thread.join()
        self._server.server_close()

    def subscription(self, name: str = "phone") -> dict:
        return {
            "endpoint": f"{self.origin}/{name}",
            "keys": {
                "p256dh": b64url(public_point(self.private.public_key())),
                "auth": b64url(AUTH),
            },
        }

    def decrypt(self, body: bytes) -> bytes:
        salt, sender, sealed = body[:16], body[21:86], body[86:]
        peer = ec.EllipticCurvePublicKey.from_encoded_point(ec.SECP256R1(), sender)
        receiver = public_point(self.private.public_key())
        shared = self.private.exchange(ec.ECDH(), peer)
        key, nonce = content_keys(shared, AUTH, receiver, sender, salt)
        return AESGCM(key).decrypt(nonce, sealed, None).removesuffix(LAST_RECORD)

    def told(self, status: str, alert: str, since: int = 0) -> list[dict]:
        return [m for m in self.messages[since:] if m["status"] == status and m["alert"] == alert]
