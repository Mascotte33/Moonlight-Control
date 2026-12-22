from __future__ import annotations

import json
import os
import secrets
import signal
import subprocess
import sys
import urllib.request
from pathlib import Path
from typing import Any

from mlc.observability.errors import FaultSimError
from mlc.observability.waiting import wait_until

STOP_S = 10.0
RELEASED = "X -> OK"


class FakeStack:
    def __init__(self, work: Path, agent_port: int) -> None:
        self.work = work
        self.port = agent_port
        self.token = secrets.token_urlsafe(32)
        self.fault_file = work / "fault"
        self.firmware_log = work / "firmware.log"
        self.procs: dict[str, subprocess.Popen] = {}

    def _spawn(self, name: str, module: str, *args: str) -> None:
        env = {k: v for k, v in os.environ.items() if not k.startswith("MLC_")}
        env |= {
            "MLC_BIND": "127.0.0.1",
            "MLC_PORT": str(self.port),
            "MLC_TOKEN": self.token,
            "MLC_STATE_FILE": str(self.work / "state.json"),
            "MLC_COMMAND_ENDPOINT": f"ipc://{self.work}/command",
            "MLC_LOG_FILE": str(self.work / "bot.log"),
        }
        entry = f"from {module} import main; main()"
        with (self.work / f"{name}.log").open("a") as log:
            self.procs[name] = subprocess.Popen(  # noqa: S603 - fixed argv, no shell
                [sys.executable, "-c", entry, *args],
                env=env,
                stdout=log,
                stderr=subprocess.STDOUT,
                start_new_session=True,
            )

    def start(self) -> None:
        self._spawn("arduino", "mlc.sim.fake_arduino", "--log", str(self.firmware_log))
        wait_until("fake arduino did not print its port", self._firmware_port, 15)
        self._spawn(
            "bot",
            "mlc.sim.fake_bot",
            *("--state-endpoint", f"ipc://{self.work}/telemetry"),
            *("--command-endpoint", f"ipc://{self.work}/command"),
            *("--state-file", str(self.work / "state.json")),
            *("--serial", self._firmware_port()),
            *("--fault-file", str(self.fault_file)),
        )
        self.start_agent()

    def _firmware_port(self) -> str:
        line, newline, _ = (self.work / "arduino.log").read_text().partition("\n")
        return line.strip() if newline else ""

    def start_agent(self) -> None:
        self._spawn("agent", "mlc.agent.app")
        wait_until("bot is not running behind the agent", self.running, 30)

    def _request(self, path: str, body: dict | None = None) -> Any:
        request = urllib.request.Request(  # noqa: S310 - fixed loopback URL
            f"http://127.0.0.1:{self.port}{path}",
            data=None if body is None else json.dumps(body).encode(),
            headers={
                "Authorization": f"Bearer {self.token}",
                "Content-Type": "application/json",
            },
        )
        with urllib.request.urlopen(request, timeout=5) as reply:  # noqa: S310 - fixed loopback URL
            return json.loads(reply.read())

    def state(self) -> dict:
        return self._request("/state")

    def running(self) -> bool:
        state = self.state()
        return state["status"] == "ok" and state["snapshot"]["bot"]["state"] == "running"

    def command(self, cmd: str) -> None:
        try:
            reply = self._request("/command", {"cmd": cmd})
        except (OSError, ValueError) as exc:
            raise FaultSimError(f"agent did not confirm {cmd!r}: {exc}") from exc
        if not reply["ok"]:
            raise FaultSimError(f"bot refused {cmd!r}: {reply.get('error')}")

    def set_fault(self, fault: str) -> None:
        staged = self.fault_file.with_suffix(".tmp")
        staged.write_text(fault)
        staged.replace(self.fault_file)

    def clear_fault(self) -> None:
        self.fault_file.unlink()
        self.command("resume")

    def freeze_bot(self) -> None:
        os.killpg(self.procs["bot"].pid, signal.SIGSTOP)

    def thaw_bot(self) -> None:
        os.killpg(self.procs["bot"].pid, signal.SIGCONT)

    def kill_agent(self) -> None:
        self.procs["agent"].kill()
        self.procs["agent"].wait(STOP_S)

    def releases(self) -> int:
        if not self.firmware_log.exists():
            return 0
        return self.firmware_log.read_text().splitlines().count(RELEASED)

    def stop(self) -> None:
        problems = []
        before = self.releases()
        for name in ("bot", "agent", "arduino"):
            proc = self.procs.get(name)
            if proc is None or proc.poll() is not None:
                continue
            os.killpg(proc.pid, signal.SIGCONT)
            proc.terminate()
            try:
                proc.wait(STOP_S)
            except subprocess.TimeoutExpired:
                proc.kill()
                proc.wait()
                problems.append(f"{name} ignored SIGTERM for {STOP_S:g} s")
            if name == "bot" and self.releases() <= before:
                problems.append("bot exited without releasing all inputs (X)")
        if problems:
            raise FaultSimError("; ".join(problems))
