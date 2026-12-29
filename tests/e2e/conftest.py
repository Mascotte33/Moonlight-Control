import os
import secrets
import shutil
import subprocess
import sysconfig
import tempfile
import time
from collections.abc import Callable
from contextlib import ExitStack
from dataclasses import dataclass, field
from pathlib import Path

import httpx
import pytest
from own_port import start_on_own_port
from playwright._impl._driver import compute_driver_executable
from playwright.sync_api import sync_playwright

DEADLINE_S = 20.0
NO_NETLINK = str(Path(__file__).with_name("no_netlink.py"))


def keep_browsers_blind_to_network_changes():
    node = compute_driver_executable()[0]
    if node != NO_NETLINK:
        os.environ["E2E_REAL_NODE"] = node
        os.environ["PLAYWRIGHT_NODEJS_PATH"] = NO_NETLINK


keep_browsers_blind_to_network_changes()


@dataclass
class Stack:
    url: str
    token: str
    logs: list[Path]
    procs: list[subprocess.Popen] = field(default_factory=list)
    state_file: Path | None = None
    relaunch_agent: Callable[..., subprocess.Popen] | None = None
    bot: subprocess.Popen | None = None
    firmware_log: Path | None = None
    log_file: Path | None = None


def script(name):
    path = shutil.which(name, path=sysconfig.get_path("scripts"))
    assert path, f"{name} is not installed; run `uv sync`"
    return path


def start(stack, argv, env, log):
    sink = stack.enter_context(log.open("w"))
    proc = subprocess.Popen(argv, env=env, stdout=sink, stderr=subprocess.STDOUT)  # noqa: S603 - fixed argv from this fixture, no shell

    def stop():
        proc.terminate()
        try:
            proc.wait(5)
        except subprocess.TimeoutExpired:
            proc.kill()
            proc.wait(5)

    stack.callback(stop)
    return proc


def wait_healthy(url, procs, logs):
    deadline = time.monotonic() + DEADLINE_S
    while time.monotonic() < deadline:
        for proc, log in zip(procs, logs, strict=True):
            assert proc.poll() is None, log.read_text()
        try:
            if httpx.get(f"{url}/health", timeout=1).json()["bot"] == "ok":
                return
        except httpx.TransportError:
            pass
        time.sleep(0.05)
    raise AssertionError("fake bot and agent did not become healthy")


def wait_tty(proc, out):
    deadline = time.monotonic() + DEADLINE_S
    while time.monotonic() < deadline:
        assert proc.poll() is None, out.read_text()
        line = out.read_text().partition("\n")
        if line[1]:
            return line[0].strip()
        time.sleep(0.05)
    raise AssertionError("fake arduino did not print its pty")


def run_stack(firmware, scenario="hunt", agent_extra=None):
    root = Path(tempfile.mkdtemp(prefix="mlc", dir="/tmp"))  # noqa: S108 - AF_UNIX socket paths are limited to 107 bytes
    token = secrets.token_hex(32)
    dropped = ("MLC_", "DISPLAY", "WAYLAND_DISPLAY", "XDG_SESSION_TYPE")
    env = {k: v for k, v in os.environ.items() if not k.startswith(dropped)}
    env |= {"NO_PROXY": "127.0.0.1", "no_proxy": "127.0.0.1"}
    agent_env = (
        env
        | {
            "MLC_BIND": "127.0.0.1",
            "MLC_TOKEN": token,
            "MLC_STATE_FILE": str(root / "state.json"),
            "MLC_COMMAND_ENDPOINT": f"ipc://{root}/command",
            "MLC_LOG_FILE": str(root / "bot.log"),
        }
        | (agent_extra or {})
    )
    bot = [
        script("mlc-fake-bot"),
        f"--scenario={scenario}",
        "--rate=20",
        f"--state-endpoint=ipc://{root}/telemetry",
        f"--command-endpoint=ipc://{root}/command",
        f"--state-file={root / 'state.json'}",
    ]
    logs = [root / "bot.out", root / "agent.out"]
    firmware_log = root / "firmware.log" if firmware else None
    with ExitStack() as stack:
        stack.callback(shutil.rmtree, root, ignore_errors=True)
        if firmware:
            out = root / "arduino.out"
            arduino = start(stack, [script("mlc-fake-arduino"), f"--log={firmware_log}"], env, out)
            bot.append(f"--serial={wait_tty(arduino, out)}")
        bot_proc = start(stack, bot, env, logs[0])

        def launch(port):
            return start(stack, [script("mlc-agent")], agent_env | {"MLC_PORT": str(port)}, logs[1])

        agent, port = start_on_own_port(launch, logs[1])
        agent_env["MLC_PORT"] = str(port)
        url = f"http://127.0.0.1:{port}"
        procs = [bot_proc, agent]
        wait_healthy(url, procs, logs)

        def relaunch_agent(new_token=token):
            log = root / f"agent{len(logs)}.out"
            logs.append(log)
            proc = start(stack, [script("mlc-agent")], agent_env | {"MLC_TOKEN": new_token}, log)
            procs.append(proc)
            return proc

        yield Stack(
            url,
            token,
            logs,
            procs,
            root / "state.json",
            relaunch_agent,
            procs[0],
            firmware_log,
            root / "bot.log",
        )


@pytest.fixture
def dashboard_stack():
    yield from run_stack(firmware=False)


@pytest.fixture
def firmware_stack():
    yield from run_stack(firmware=True)


@pytest.fixture
def browser_page():
    with sync_playwright() as pw:
        browser = pw.chromium.launch()
        context = browser.new_context()
        page = context.new_page()
        console = []
        page.on("console", lambda msg: console.append(msg.text))
        page.console_lines = console
        try:
            yield page
        finally:
            context.close()
            browser.close()
