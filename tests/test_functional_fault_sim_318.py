import json
import signal
import subprocess
import sys
import threading
import time
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

import pytest

import mlc.observability.fault_cycle as fault_cycle
import mlc.observability.fault_sim as fault_sim
from mlc.contract import SCHEMA_VERSION
from mlc.observability.errors import FaultSimError, RefusedError
from mlc.observability.fake_stack import FakeStack
from mlc.observability.faults import FAULTS


@pytest.fixture
def agent_504():
    class Handler(BaseHTTPRequestHandler):
        def do_POST(self):
            self.rfile.read(int(self.headers["Content-Length"]))
            body = b'{"detail":"bot did not answer"}'
            self.send_response(504)
            self.send_header("Content-Length", str(len(body)))
            self.end_headers()
            self.wfile.write(body)

        def log_message(self, *_):
            return

    server = ThreadingHTTPServer(("127.0.0.1", 0), Handler)
    thread = threading.Thread(target=server.serve_forever, daemon=True)
    thread.start()
    yield server.server_address[1]
    server.shutdown()
    server.server_close()


def test_an_agent_timeout_on_a_fault_command_still_writes_the_report(
    monkeypatch, tmp_path, agent_504
):
    monkeypatch.delenv("MLC_LIVE_MODE", raising=False)

    def simulate(_faults, _out, results):
        results.append({"fault": "bot-stopped"})
        FakeStack(tmp_path, agent_504).command("stop")

    monkeypatch.setattr(fault_sim, "simulate", simulate)
    out = tmp_path / "out"
    with pytest.raises(SystemExit) as exited:
        fault_sim.main(["--out", str(out)])
    assert exited.value.code == 1
    report = json.loads((out / "fault-sim.json").read_text())
    assert report == {"exit": 1, "faults": [{"fault": "bot-stopped"}]}


class Fleet:
    def __init__(self, turns_live_before):
        self.turns_live_before = turns_live_before
        self.live, self.active, self.messages, self.injected = False, set(), [], []
        self.x = 0

    def state(self):
        return {"status": "ok", "snapshot": {"bot": {"state": "running", "live_mode": self.live}}}

    def running(self):
        return True

    def agent_up(self):
        return True

    def releases(self):
        return self.x

    def alerts(self, state=None):
        return set(self.active)

    def lines(self, status, alert, since=0):
        return [m for m in self.messages[since:] if m == f"{status} {alert}"]


def test_a_bot_that_turns_live_before_the_last_fault_gets_no_fault(monkeypatch):
    for name in ("MARGIN_S", "TELEGRAM_S", "RELEASE_S"):
        monkeypatch.setattr(fault_cycle, name, 0)
    fleet = Fleet(FAULTS[-1].name)

    def inject(alert, name):
        def step(_stack):
            fleet.injected.append(name)
            fleet.x += 1
            fleet.active.add(alert)
            fleet.messages.append(f"FIRING {alert}")

        return step

    def clear(alert):
        def step(_stack):
            fleet.active.discard(alert)
            fleet.messages.append(f"RESOLVED {alert}")

        return step

    faults = [
        fault_cycle.Fault(f.name, f.alert, inject(f.alert, f.name), clear(f.alert), f.releases)
        for f in FAULTS
    ]
    with pytest.raises(RefusedError, match="live_mode"):
        for fault in faults:
            if fault.name == fleet.turns_live_before:
                fleet.live = True
            fault_cycle.run_fault(fault, 0, fleet, fleet, fleet)
    assert fleet.injected == [f.name for f in FAULTS[:-1]]


def zmq_request(endpoint, cmd):
    import zmq

    ctx = zmq.Context()
    sock = ctx.socket(zmq.REQ)
    sock.setsockopt(zmq.RCVTIMEO, 5000)
    sock.setsockopt(zmq.LINGER, 0)
    try:
        sock.connect(endpoint)
        sock.send_json({"schema_version": SCHEMA_VERSION, "id": f"ft-{cmd}", "cmd": cmd})
        return sock.recv_json()
    finally:
        sock.close()
        ctx.destroy(linger=0)


def poll(probe, timeout=15.0):
    deadline = time.monotonic() + timeout
    value = None
    while time.monotonic() < deadline:
        value = probe()
        if value:
            return value
        time.sleep(0.05)
    raise AssertionError(f"timed out; last value {value!r}")


@pytest.fixture
def bot_process(ipc_root):
    log = ipc_root / "firmware.log"
    arduino = subprocess.Popen(  # noqa: S603 - fixed argv, no shell
        [sys.executable, "-m", "mlc.sim.fake_arduino", "--log", str(log)],
        stdout=subprocess.PIPE,
        text=True,
    )
    bot = None
    try:
        tty = arduino.stdout.readline().strip()
        state = ipc_root / "state.json"
        bot = subprocess.Popen(  # noqa: S603 - fixed argv, no shell
            [sys.executable, "-m", "mlc.sim.fake_bot", "--serial", tty]
            + ["--state-endpoint", f"ipc://{ipc_root}/telemetry"]
            + ["--command-endpoint", f"ipc://{ipc_root}/command"]
            + ["--state-file", str(state), "--fault-file", str(ipc_root / "fault")],
            stderr=subprocess.PIPE,
            text=True,
        )
        poll(state.exists)
        yield bot, log, ipc_root
    finally:
        for proc in (bot, arduino):
            if proc:
                proc.kill()
                proc.communicate()


def xs(log):
    return log.read_text().splitlines().count("X -> OK") if log.exists() else 0


def snapshot(ipc_root):
    try:
        return json.loads((ipc_root / "state.json").read_text())
    except ValueError:
        return {}


def test_live_bot_releases_on_error_fault_estop_and_sigterm(bot_process):
    bot, log, ipc_root = bot_process
    staged = ipc_root / "staged"
    staged.write_text("error")
    staged.replace(ipc_root / "fault")
    poll(lambda: snapshot(ipc_root).get("bot", {}).get("state") == "error")
    assert poll(lambda: xs(log) == 1)
    reply = zmq_request(f"ipc://{ipc_root}/command", "resume")
    assert reply["ok"] is False
    assert "bot error active" in reply["error"]
    (ipc_root / "fault").unlink()
    assert zmq_request(f"ipc://{ipc_root}/command", "estop")["ok"] is True
    assert xs(log) == 2
    poll(lambda: snapshot(ipc_root).get("bot", {}).get("state") == "stopped")
    assert snapshot(ipc_root)["bot"]["live_mode"] is False
    bot.send_signal(signal.SIGTERM)
    assert bot.wait(15) == 143
    assert xs(log) == 3


def test_live_bot_holds_a_safety_trip_paused_and_releases(bot_process):
    bot, log, ipc_root = bot_process
    staged = ipc_root / "staged"
    staged.write_text("black_frame")
    staged.replace(ipc_root / "fault")
    poll(lambda: "black_frame" in snapshot(ipc_root).get("safety", {}).get("tripped", []))
    poll(lambda: snapshot(ipc_root)["bot"]["state"] == "paused")
    assert xs(log) == 1
    assert zmq_request(f"ipc://{ipc_root}/command", "resume")["ok"] is False
    (ipc_root / "fault").unlink()
    poll(lambda: snapshot(ipc_root).get("safety", {}).get("tripped") == [])
    assert snapshot(ipc_root)["bot"]["state"] == "paused"
    assert zmq_request(f"ipc://{ipc_root}/command", "resume")["ok"] is True
    poll(lambda: snapshot(ipc_root).get("bot", {}).get("state") == "running")
    bot.send_signal(signal.SIGINT)
    assert bot.wait(15) == 130
    assert xs(log) == 2


def test_a_failed_wait_message_ends_up_on_stderr_with_the_alert(monkeypatch, capsys):
    monkeypatch.delenv("MLC_LIVE_MODE", raising=False)

    def simulate(_faults, _out, _results):
        raise FaultSimError("MlcAgentDown did not fire within 120 s (last: False)")

    monkeypatch.setattr(fault_sim, "simulate", simulate)
    with pytest.raises(SystemExit) as exited:
        fault_sim.main(["--fault", "agent-killed"])
    assert exited.value.code == 1
    assert "FAIL MlcAgentDown did not fire within 120 s" in capsys.readouterr().err


def serve(handler_cls):
    server = ThreadingHTTPServer(("127.0.0.1", 0), handler_cls)
    server.daemon_threads = True
    threading.Thread(target=server.serve_forever, daemon=True).start()
    return server


class Hangs(BaseHTTPRequestHandler):
    release = threading.Event()

    def do_POST(self):
        self.rfile.read(int(self.headers["Content-Length"]))
        Hangs.release.wait(30)

    def log_message(self, *_):
        return


class NotJson(BaseHTTPRequestHandler):
    def do_POST(self):
        self.rfile.read(int(self.headers["Content-Length"]))
        body = b"<html>bad gateway</html>"
        self.send_response(200)
        self.send_header("Content-Length", str(len(body)))
        self.end_headers()
        self.wfile.write(body)

    def log_message(self, *_):
        return


class CutsOff(BaseHTTPRequestHandler):
    def do_POST(self):
        self.rfile.read(int(self.headers["Content-Length"]))
        self.send_response(200)
        self.send_header("Content-Length", "500")
        self.end_headers()
        self.wfile.write(b'{"ok": tr')
        self.wfile.flush()
        self.connection.shutdown(2)

    def log_message(self, *_):
        return


def run_main_against(monkeypatch, tmp_path, port):
    monkeypatch.delenv("MLC_LIVE_MODE", raising=False)

    def simulate(_faults, _out, results):
        results.append({"fault": "bot-error"})
        FakeStack(tmp_path, port).command("stop")

    monkeypatch.setattr(fault_sim, "simulate", simulate)
    out = tmp_path / "out"
    with pytest.raises(SystemExit) as exited:
        fault_sim.main(["--out", str(out)])
    report = json.loads((out / "fault-sim.json").read_text())
    return exited.value.code, report


@pytest.mark.parametrize("handler", [Hangs, NotJson, CutsOff])
def test_an_agent_that_never_gives_a_usable_reply_still_writes_the_report(
    monkeypatch, tmp_path, capsys, handler
):
    Hangs.release.clear()
    server = serve(handler)
    try:
        started = time.monotonic()
        code, report = run_main_against(monkeypatch, tmp_path, server.server_address[1])
        assert time.monotonic() - started < 20
    finally:
        Hangs.release.set()
        server.shutdown()
        server.server_close()
    assert code == 1
    assert report == {"exit": 1, "faults": [{"fault": "bot-error"}]}
    assert capsys.readouterr().err.startswith("FAIL ")


@pytest.mark.parametrize("handler", [Hangs, NotJson])
def test_a_timeout_or_garbage_reply_names_the_command(tmp_path, handler):
    Hangs.release.clear()
    server = serve(handler)
    try:
        with pytest.raises(FaultSimError, match="agent did not confirm 'resume'"):
            FakeStack(tmp_path, server.server_address[1]).command("resume")
    finally:
        Hangs.release.set()
        server.shutdown()
        server.server_close()


def test_terminate_and_ctrl_c_are_not_swallowed_by_the_catch_all(monkeypatch, tmp_path):
    from mlc.hil.sigterm import TerminatedError

    for error, code in ((TerminatedError("15"), 143), (KeyboardInterrupt(), 130)):
        monkeypatch.delenv("MLC_LIVE_MODE", raising=False)

        def simulate(_faults, _out, results, error=error):
            raise error

        monkeypatch.setattr(fault_sim, "simulate", simulate)
        out = tmp_path / f"out{code}"
        with pytest.raises(SystemExit) as exited:
            fault_sim.main(["--out", str(out)])
        assert exited.value.code == code
        assert json.loads((out / "fault-sim.json").read_text())["exit"] == code
