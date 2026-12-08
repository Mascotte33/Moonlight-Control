"""Runs the fake bot as a real process and talks to it over ZeroMQ, as the agent will."""

import json
import subprocess
import sys
import time

import zmq


def test_fake_bot_process_over_zmq(ipc_root):
    state_ep = f"ipc://{ipc_root}/telemetry"
    cmd_ep = f"ipc://{ipc_root}/command"
    state_file = ipc_root / "state.json"
    proc = subprocess.Popen(  # noqa: S603
        [
            sys.executable,
            "-m",
            "mlc.sim.fake_bot",
            "--rate",
            "20",
            "--state-endpoint",
            state_ep,
            "--command-endpoint",
            cmd_ep,
            "--state-file",
            str(state_file),
        ],
    )
    ctx = zmq.Context()
    try:
        sub = ctx.socket(zmq.SUB)
        sub.setsockopt(zmq.SUBSCRIBE, b"")
        sub.setsockopt(zmq.RCVTIMEO, 5000)
        sub.connect(state_ep)
        snap = json.loads(sub.recv())
        assert snap["schema_version"] == 1

        req = ctx.socket(zmq.REQ)
        req.setsockopt(zmq.RCVTIMEO, 5000)
        req.connect(cmd_ep)
        req.send_json({"schema_version": 1, "id": "e2e", "cmd": "estop"})
        assert req.recv_json()["ok"] is True

        deadline = time.time() + 5
        while time.time() < deadline:
            if json.loads(sub.recv())["bot"]["state"] == "stopped":
                break
        else:
            raise AssertionError("bot never reported stopped")
        assert json.loads(state_file.read_text())["schema_version"] == 1
    finally:
        proc.terminate()
        proc.wait(5)
        ctx.destroy(linger=0)
