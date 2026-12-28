from __future__ import annotations

import json
import os
import secrets
import subprocess
import sys
import urllib.request
from pathlib import Path

from cryptography.hazmat.primitives.asymmetric import ec
from cryptography.hazmat.primitives.serialization import Encoding, NoEncryption, PrivateFormat

from mlc.observability.alert_stack import ALERT_SECRET, HOST_LABEL
from mlc.observability.errors import FaultSimError
from mlc.observability.waiting import wait_until

STOP_S = 10.0


class HubProcess:
    def __init__(self, work: Path, port: int, *, agent: tuple[int, str], push_origin: str) -> None:
        self.work = work
        self.port = port
        self.agent_port, self.agent_token = agent
        self.push_origin = push_origin
        self.token = secrets.token_urlsafe(32)
        self.proc: subprocess.Popen | None = None

    def _files(self) -> dict[str, str]:
        key = ec.generate_private_key(ec.SECP256R1())
        pem = key.private_bytes(Encoding.PEM, PrivateFormat.PKCS8, NoEncryption())
        target = {
            "targets": [f"127.0.0.1:{self.agent_port}"],
            "labels": {"worker": HOST_LABEL},
        }
        contents = {
            "MLC_HUB_TOKEN_FILE": ("hub_token", self.token),
            "MLC_HUB_ALERT_SECRET_FILE": (ALERT_SECRET, secrets.token_urlsafe(32)),
            "MLC_HUB_VAPID_KEY_FILE": ("hub_vapid.pem", pem.decode()),
            "MLC_HUB_TARGETS": ("hub_targets.json", json.dumps([target])),
        }
        for name, text in contents.values():
            (self.work / name).write_text(text)
        (self.work / ALERT_SECRET).chmod(0o644)
        return {variable: str(self.work / name) for variable, (name, _) in contents.items()}

    def _request(self, path: str, body: dict | None = None) -> int:
        request = urllib.request.Request(  # noqa: S310 - fixed loopback URL
            f"http://127.0.0.1:{self.port}{path}",
            data=None if body is None else json.dumps(body).encode(),
            headers={
                "Authorization": f"Bearer {self.token}",
                "Content-Type": "application/json",
            },
        )
        with urllib.request.urlopen(request, timeout=5) as reply:  # noqa: S310 - fixed loopback URL
            return reply.status

    def start(self, subscription: dict) -> None:
        env = {k: v for k, v in os.environ.items() if not k.startswith("MLC_")}
        env |= self._files() | {
            "MLC_HUB_BIND": "127.0.0.1",
            "MLC_HUB_PORT": str(self.port),
            "MLC_HUB_SUBSCRIPTIONS_FILE": str(self.work / "hub_subscriptions.json"),
            "MLC_HUB_PUSH_TEST_ORIGIN": self.push_origin,
            "MLC_TOKEN": self.agent_token,
        }
        with (self.work / "hub.log").open("a") as log:
            self.proc = subprocess.Popen(  # noqa: S603 - fixed argv, no shell
                [sys.executable, "-c", "from mlc.hub.app import main; main()"],
                env=env,
                stdout=log,
                stderr=subprocess.STDOUT,
                start_new_session=True,
            )
        wait_until("hub did not answer", lambda: self._request("/api/push/key") == 200, 30)
        try:
            self._request("/api/push/subscribe", subscription)
        except OSError as exc:
            raise FaultSimError(f"hub refused the fake phone: {exc}") from exc

    def stop(self) -> None:
        if self.proc is None or self.proc.poll() is not None:
            return
        self.proc.terminate()
        try:
            self.proc.wait(STOP_S)
        except subprocess.TimeoutExpired:
            self.proc.kill()
            self.proc.wait()
            raise FaultSimError(f"hub ignored SIGTERM for {STOP_S:g} s") from None
