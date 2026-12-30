import json
import threading
import time
from collections.abc import Callable
from pathlib import Path

import zmq

from mlc.sim.fake_bot import FakeBot, write_state_file


class StubBot:
    def __init__(
        self,
        ipc_root: Path,
        bot: FakeBot | None = None,
        publish: Callable[[dict], bytes | None] | None = None,
        reply: Callable[[bytes, FakeBot], bytes | None] | None = None,
    ) -> None:
        self.ipc_root = ipc_root
        self.bot = bot or FakeBot()
        self.publish = publish or (lambda snap: json.dumps(snap).encode())
        self.reply = reply or (lambda raw, bot: json.dumps(bot.handle(json.loads(raw))).encode())
        self.received: list[bytes] = []
        self._stop = threading.Event()
        self._thread = threading.Thread(target=self._run, daemon=True)

    @property
    def args(self) -> list[str]:
        return [
            "--state-endpoint",
            f"ipc://{self.ipc_root}/t",
            "--command-endpoint",
            f"ipc://{self.ipc_root}/c",
            "--state-file",
            str(self.ipc_root / "s.json"),
        ]

    def __enter__(self) -> "StubBot":
        self._thread.start()
        time.sleep(0.1)
        return self

    def __exit__(self, *exc) -> None:
        self._stop.set()
        self._thread.join(5)

    def _run(self) -> None:
        ctx = zmq.Context()
        pub = ctx.socket(zmq.PUB)
        pub.bind(f"ipc://{self.ipc_root}/t")
        rep = ctx.socket(zmq.REP)
        rep.bind(f"ipc://{self.ipc_root}/c")
        silent = False
        try:
            while not self._stop.is_set():
                if not silent and rep.poll(50):
                    raw = rep.recv()
                    self.received.append(raw)
                    out = self.reply(raw, self.bot)
                    if out is None:
                        silent = True
                    else:
                        rep.send(out)
                snap = self.bot.step()
                write_state_file(self.ipc_root / "s.json", snap)
                body = self.publish(snap)
                if body is not None:
                    pub.send(body)
                if silent:
                    time.sleep(0.05)
        finally:
            ctx.destroy(linger=0)

    def wait_until(self, done: Callable[[], bool], timeout_s: float = 10.0) -> None:
        deadline = time.monotonic() + timeout_s
        while not done() and time.monotonic() < deadline:
            time.sleep(0.02)

    def commands(self) -> list[str]:
        cmds = []
        for raw in self.received:
            try:
                cmds.append(json.loads(raw).get("cmd"))
            except ValueError:
                cmds.append(None)
        return cmds
