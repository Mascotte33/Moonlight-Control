import json
import re
import signal
import subprocess
import sys
import time
from pathlib import Path

import pytest
import zmq
from conformance_bot import StubBot

from mlc.conformance.cli import main

BIN = Path(sys.executable).parent
SRC = Path(__file__).resolve().parents[1] / "src" / "mlc" / "conformance"
SCENARIOS = [
    "hunt",
    "low_hp",
    "stuck",
    "black_frame",
    "arduino_lost",
    "skills_closed",
    "old_bot",
]


def endpoints(ipc_root: Path) -> list[str]:
    return [
        "--state-endpoint",
        f"ipc://{ipc_root}/t",
        "--command-endpoint",
        f"ipc://{ipc_root}/c",
        "--state-file",
        str(ipc_root / "s.json"),
    ]


@pytest.fixture
def bot(ipc_root):
    procs = []

    def start(*extra: str) -> tuple[list[str], subprocess.Popen]:
        args = endpoints(ipc_root)
        proc = subprocess.Popen(  # noqa: S603
            [BIN / "mlc-fake-bot", "--rate", "20", *args, *extra],
            stdout=subprocess.DEVNULL,
            stderr=subprocess.DEVNULL,
        )
        procs.append(proc)
        time.sleep(0.7)
        return args, proc

    yield start
    for proc in procs:
        if proc.poll() is None:
            proc.terminate()
            proc.wait(5)


def bot_state(args: list[str]) -> str:
    ctx = zmq.Context()
    try:
        req = ctx.socket(zmq.REQ)
        req.setsockopt(zmq.RCVTIMEO, 3000)
        req.connect(args[3])
        req.send_json({"schema_version": 1, "id": "probe", "cmd": "get_snapshot"})
        return req.recv_json()["snapshot"]["bot"]["state"]
    finally:
        ctx.destroy(linger=0)


def check(args: list[str], *extra: str, stdout=subprocess.PIPE) -> subprocess.Popen:
    return subprocess.Popen(  # noqa: S603
        [BIN / "mlc-contract-check", *args, *extra],
        stdout=stdout,
        stderr=subprocess.PIPE,
        text=True,
    )


def wait_for_first_pass(log: Path, proc: subprocess.Popen) -> None:
    deadline = time.monotonic() + 10
    while "PASS  " not in log.read_text():
        assert proc.poll() is None and time.monotonic() < deadline, log.read_text()
        time.sleep(0.02)


@pytest.mark.parametrize("scenario", SCENARIOS)
def test_every_scenario_passes_and_is_left_paused(bot, scenario):
    args, _ = bot("--scenario", scenario)
    proc = check(args, "--timeout", "2")
    out, err = proc.communicate(timeout=60)
    assert proc.returncode == 0, out + err
    assert bot_state(args) == "paused"


def test_sigterm_mid_run_leaves_bot_paused(bot):
    args, _ = bot("--scenario", "hunt")
    proc = check(args, "--timeout", "2", "--pc-silent-after", "5")
    deadline = time.time() + 10
    while time.time() < deadline and bot_state(args) != "running":
        time.sleep(0.1)
    time.sleep(2.0)
    proc.send_signal(signal.SIGTERM)
    out, err = proc.communicate(timeout=20)
    assert proc.returncode != 0, out
    assert bot_state(args) == "paused", f"SIGTERM left the bot running\n{out}{err}"


def test_malformed_endpoint_fails_with_message_not_traceback(ipc_root):
    proc = check(
        ["--state-endpoint", "bogus", "--command-endpoint", f"ipc://{ipc_root}/c"],
        "--state-file",
        str(ipc_root / "s.json"),
        "--timeout",
        "1",
    )
    out, err = proc.communicate(timeout=30)
    assert proc.returncode != 0
    assert "Traceback" not in out + err, out + err


def test_bot_killed_mid_run_fails_fast_without_traceback(bot, tmp_path):
    args, bot_proc = bot("--scenario", "hunt", "--pc-silent-after", "3")
    assert bot_state(args) == "running"
    log = tmp_path / "check.out"
    started = time.monotonic()
    with log.open("w") as sink:
        proc = check(args, "--timeout", "1", "--pc-silent-after", "3", stdout=sink)
    wait_for_first_pass(log, proc)
    bot_proc.kill()
    bot_proc.wait(5)
    _, err = proc.communicate(timeout=30)
    out = log.read_text()
    assert proc.returncode == 1, out + err
    assert "Traceback" not in out + err
    assert "FAIL  final pause" in out
    assert time.monotonic() - started < 25


def test_conformance_never_binds_and_never_sets_live_mode():
    code = "\n".join(p.read_text() for p in SRC.glob("*.py"))
    assert ".bind(" not in code
    assert "0.0.0.0" not in code  # noqa: S104 - asserting absence
    assert not re.search(r"live_mode\"?\s*[:=]\s*True", code)
    assert not re.search(r"\"live\"|set_live|live_on", code)


@pytest.mark.parametrize("delay", [0.3, 1.2])
def test_sigterm_at_any_point_exits_143_and_leaves_bot_paused(bot, delay):
    args, _ = bot("--scenario", "hunt")
    proc = check(args, "--timeout", "2", "--pc-silent-after", "5")
    time.sleep(delay)
    proc.send_signal(signal.SIGTERM)
    out, err = proc.communicate(timeout=20)
    assert proc.returncode == 143, out + err
    assert "TERMINATED" in out and "PASS  final pause: bot left paused" in out, out
    assert "Traceback" not in out + err
    assert bot_state(args) == "paused"


def test_sigterm_before_startup_exits_143_and_leaves_bot_paused(bot):
    args, _ = bot("--scenario", "hunt")
    proc = subprocess.Popen(  # noqa: S603
        [BIN / "mlc-contract-check", *args, "--timeout", "2"],
        stdout=subprocess.PIPE,
        stderr=subprocess.PIPE,
        text=True,
        preexec_fn=lambda: signal.pthread_sigmask(signal.SIG_BLOCK, {signal.SIGTERM}),  # noqa: PLW1509
    )
    proc.send_signal(signal.SIGTERM)
    out, err = proc.communicate(timeout=30)
    assert proc.returncode == 143, out + err
    assert "TERMINATED" in out and "PASS  final pause: bot left paused" in out, out
    assert "PASS  " not in out.replace("PASS  final pause", ""), out
    assert "Traceback" not in out + err
    assert bot_state(args) == "paused"


def test_second_sigterm_during_unconfirmed_final_pause_exits_3(ipc_root):
    proc = check(endpoints(ipc_root), "--timeout", "1")
    time.sleep(0.4)
    proc.send_signal(signal.SIGTERM)
    time.sleep(0.4)
    proc.send_signal(signal.SIGTERM)
    out, err = proc.communicate(timeout=20)
    assert proc.returncode == 3, out + err
    assert out.count("TERMINATED") == 1, out
    assert "FAIL  final pause: no reply to 'pause' within 1 s" in out
    assert "Traceback" not in out + err


@pytest.mark.parametrize(
    "flag,value",
    [
        ("--state-endpoint", "bogus"),
        ("--command-endpoint", "bogus"),
        ("--command-endpoint", ""),
        ("--state-endpoint", "tcp://0.0.0.0:notaport"),
    ],
)
def test_every_malformed_endpoint_exits_2_before_any_command(flag, value, ipc_root):
    args = endpoints(ipc_root)
    args[args.index(flag) + 1] = value
    proc = check(args, "--timeout", "1")
    out, err = proc.communicate(timeout=30)
    assert proc.returncode == 2, out + err
    assert out.startswith("FAIL  endpoints: ") and "no command sent" in out, out
    assert "Traceback" not in out + err


def test_tripped_rule_does_not_excuse_a_bad_command_that_stops_the_bot(capsys, ipc_root):
    def stop_on_wrong_version(raw, bot):
        req = json.loads(raw)
        reply = bot.handle(req)
        if req.get("schema_version") != 1:
            bot.scenario = "black_frame"
            bot.state = "stopped"
        return json.dumps(reply).encode()

    with StubBot(ipc_root, reply=stop_on_wrong_version) as stub:
        code = main([*stub.args, "--timeout", "0.4"])
    out = capsys.readouterr().out
    assert code == 1, out
    assert "FAIL  wrong schema_version gets ok:false, bot keeps running: state changed" in out
