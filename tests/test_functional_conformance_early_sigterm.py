import os
import signal
import subprocess
import sys
from pathlib import Path

import pytest
from conformance_bot import StubBot

from mlc.conformance import cli, early_term

BIN = Path(sys.executable).parent


def block_sigterm() -> None:
    signal.pthread_sigmask(signal.SIG_BLOCK, {signal.SIGTERM})


def pending_sigterm(*argv: str) -> subprocess.CompletedProcess:
    proc = subprocess.Popen(  # noqa: S603
        [BIN / "mlc-contract-check", *argv],
        stdout=subprocess.PIPE,
        stderr=subprocess.PIPE,
        text=True,
        preexec_fn=block_sigterm,  # noqa: PLW1509 - signal must be pending before the interpreter starts
    )
    proc.send_signal(signal.SIGTERM)
    out, err = proc.communicate(timeout=30)
    return subprocess.CompletedProcess(proc.args, proc.returncode, out, err)


@pytest.fixture
def recorder():
    previous = signal.signal(signal.SIGTERM, early_term._record)
    early_term._received.clear()
    yield
    early_term._received.clear()
    signal.signal(signal.SIGTERM, previous)


def test_entry_module_loads_no_zmq_before_handler():
    probe = (
        "import sys, mlc.conformance.entry; print(sorted(m for m in sys.modules"
        " if m.startswith(('zmq', 'jsonschema', 'mlc.conformance.cli'))))"
    )
    out = subprocess.run(  # noqa: S603
        [sys.executable, "-c", probe], capture_output=True, text=True, timeout=30, check=True
    ).stdout
    assert out.strip() == "[]", out


def test_console_script_points_at_early_entry():
    text = (Path(__file__).resolve().parents[1] / "pyproject.toml").read_text()
    assert 'mlc-contract-check = "mlc.conformance.entry:run"' in text


def test_sigterm_during_client_setup_runs_no_check_and_only_pauses(
    ipc_root, capsys, monkeypatch, recorder
):
    real = cli.BotClient

    def slow_client(*a, **kw):
        os.kill(os.getpid(), signal.SIGTERM)
        return real(*a, **kw)

    monkeypatch.setattr(cli, "BotClient", slow_client)
    with StubBot(ipc_root) as stub:
        assert stub.bot.state == "running"
        code = cli.main([*stub.args, "--timeout", "1"])
    out = capsys.readouterr().out
    assert code == 143, out
    assert out.splitlines() == ["TERMINATED", "PASS  final pause: bot left paused"], out
    assert stub.commands() == ["pause"]
    assert stub.bot.state == "paused"
    assert signal.getsignal(signal.SIGTERM) is early_term._record


def test_pending_sigterm_with_no_bot_does_not_claim_143(ipc_root):
    args = [
        "--state-endpoint",
        f"ipc://{ipc_root}/t",
        "--command-endpoint",
        f"ipc://{ipc_root}/c",
        "--state-file",
        str(ipc_root / "s.json"),
    ]
    res = pending_sigterm(*args, "--timeout", "1")
    assert res.returncode == 3, res.stdout + res.stderr
    assert res.stdout.count("TERMINATED") == 1
    assert "FAIL  final pause" in res.stdout
    assert "Traceback" not in res.stdout + res.stderr


def test_pending_sigterm_with_malformed_endpoint_exits_2_without_traceback(ipc_root):
    res = pending_sigterm(
        "--state-endpoint", "bogus", "--command-endpoint", f"ipc://{ipc_root}/c", "--timeout", "1"
    )
    assert res.returncode == 2, res.stdout + res.stderr
    assert "no command sent" in res.stdout
    assert "Traceback" not in res.stdout + res.stderr


@pytest.mark.parametrize("bad", [["--timeout", "0"], ["--timeout", "-1"], ["--nope"]])
def test_pending_sigterm_with_bad_args_exits_2_without_traceback(bad):
    res = pending_sigterm(*bad)
    assert res.returncode == 2, res.stdout + res.stderr
    assert "Traceback" not in res.stdout + res.stderr
