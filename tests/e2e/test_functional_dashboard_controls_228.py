import re
import signal
import socket
import subprocess
import threading
import time
from pathlib import Path

import httpx
import pytest
from conftest import run_stack
from playwright.sync_api import expect

LIVE_MS = 10_000
DASHBOARD = Path(__file__).parents[2] / "src" / "mlc" / "agent" / "dashboard"


def login(page, stack):
    page.goto(f"{stack.url}/dashboard/")
    page.fill("#token", stack.token)
    page.click("button[type=submit]")
    expect(page.locator("#bot-status")).to_have_text("ok", timeout=LIVE_MS)


def releases(stack):
    if not stack.firmware_log.exists():
        return 0
    return stack.firmware_log.read_text().splitlines().count("X -> OK")


def wait_for(check, what, timeout_s=LIVE_MS / 1000):
    deadline = time.monotonic() + timeout_s
    while time.monotonic() < deadline:
        if check():
            return
        time.sleep(0.05)
    raise AssertionError(what)


def bot_state(stack):
    reply = httpx.get(
        f"{stack.url}/state", headers={"Authorization": f"Bearer {stack.token}"}, timeout=5
    )
    return reply.json()["snapshot"]["bot"]["state"]


def control_outcome(page, outcome, text, timeout=LIVE_MS):
    expect(page.locator("#control-bar")).to_have_attribute("data-outcome", outcome, timeout=timeout)
    expect(page.locator("#control-status")).to_contain_text(text)


def hold_connections(sock, held):
    while True:
        try:
            held.append(sock.accept())
        except OSError:
            return


def silent_x_server():
    for display in range(90, 200):
        sock = socket.socket()
        try:
            sock.bind(("127.0.0.1", 6000 + display))
        except OSError:
            sock.close()
            continue
        sock.listen()
        held = []
        threading.Thread(target=hold_connections, args=(sock, held), daemon=True).start()
        return display, sock, held
    raise AssertionError("no free X display port")


@pytest.fixture
def hung_display_stack():
    display, sock, held = silent_x_server()
    try:
        yield from run_stack(True, agent_extra={"DISPLAY": f"127.0.0.1:{display}"})
    finally:
        sock.close()
        for conn, _ in held:
            conn.close()


@pytest.fixture
def low_hp_stack():
    yield from run_stack(True, scenario="low_hp")


def test_real_hung_capture_does_not_delay_estop_or_stop(hung_display_stack, browser_page):
    stack = hung_display_stack
    page = browser_page
    login(page, stack)
    for _ in range(8):
        page.click("#screenshot-refresh")
    expect(page.locator("#screenshot-panel")).to_have_attribute(
        "data-outcome", re.compile("loading|failed")
    )
    started = time.monotonic()
    page.click("#estop")
    expect(page.locator("#estop-bar")).to_have_attribute("data-outcome", "confirmed", timeout=3000)
    page.click("#stop")
    control_outcome(page, "confirmed", "STOP confirmed by the bot", timeout=3000)
    assert time.monotonic() - started < 6
    wait_for(lambda: releases(stack) == 2, "estop and stop must each send firmware X")
    wait_for(lambda: bot_state(stack) == "stopped", "bot must be stopped")
    expect(page.locator("#screenshot-panel")).to_have_attribute(
        "data-outcome", "failed", timeout=15_000
    )
    expect(page.locator("#screenshot-img")).to_be_hidden()


def test_resume_refused_while_a_safety_rule_is_active_is_red(low_hp_stack, browser_page):
    stack = low_hp_stack
    page = browser_page
    login(page, stack)
    wait_for(lambda: bot_state(stack) == "paused", "low_hp must trip the safety pause", 20)
    page.click("#resume")
    control_outcome(page, "failed", "RESUME REFUSED by the bot: safety rule active")
    expect(page.locator("#control-retry")).to_have_text("Retry RESUME")
    assert bot_state(stack) == "paused"
    before = releases(stack)
    page.click("#stop")
    control_outcome(page, "confirmed", "STOP confirmed by the bot")
    wait_for(lambda: releases(stack) == before + 1, "stop must send firmware X while paused")
    wait_for(lambda: bot_state(stack) == "stopped", "bot must be stopped")


def test_stop_with_the_arduino_lost_is_shown_as_failed(firmware_stack, browser_page):
    stack = firmware_stack
    page = browser_page
    login(page, stack)
    arduino = subprocess.run(  # noqa: S603 - fixed argv, the path is this test's own temp dir
        ["/usr/bin/pgrep", "-f", "--", f"--log={stack.firmware_log}"],
        capture_output=True,
        text=True,
        check=True,
    ).stdout.split()
    assert arduino
    for pid in arduino:
        subprocess.run(["/bin/kill", f"-{signal.SIGKILL.value}", pid], check=True)  # noqa: S603 - fixed argv, pid from pgrep above
    page.click("#stop")
    expect(page.locator("#control-bar")).to_have_attribute("data-outcome", "failed", timeout=20_000)
    expect(page.locator("#control-status")).to_contain_text("STOP")
    expect(page.locator("#control-status")).not_to_contain_text("confirmed")
    expect(page.locator("#control-retry")).to_be_visible()


@pytest.mark.parametrize("cmd", ["pause", "stop"])
def test_retry_after_a_timeout_resends_the_same_command_and_releases(
    firmware_stack, browser_page, cmd
):
    stack = firmware_stack
    page = browser_page
    login(page, stack)
    held = []
    page.route("**/command", lambda route: held.append(route))
    page.click(f"#{cmd}")
    control_outcome(page, "failed", f"{cmd.upper()} FAILED (timeout)", timeout=8000)
    assert releases(stack) == 0
    page.unroute("**/command")
    bodies = []
    page.on("request", lambda r: bodies.append(r.post_data_json) if r.method == "POST" else None)
    page.click("#control-retry")
    control_outcome(page, "confirmed", f"{cmd.upper()} confirmed by the bot")
    assert bodies == [{"cmd": cmd}]
    wait_for(lambda: releases(stack) == 1, f"retried {cmd} must send firmware X")


def test_dashboard_sources_hold_no_live_mode_and_only_command_posts():
    sources = {p.name: p.read_text() for p in DASHBOARD.iterdir() if p.suffix in (".js", ".html")}
    for name, text in sources.items():
        assert "live_mode" not in text.replace("(snap.bot.live_mode) :", "").replace(
            "<dt>live_mode</dt>", ""
        ), name
        assert "/v1/" not in text, name
    fetches = {name: re.findall(r"fetch\(", text) for name, text in sources.items()}
    assert {n for n, f in fetches.items() if f} <= {"agent_request.js", "estop.js", "app.js"}
    commands = set(re.findall(r'cmd: "(\w+)"', sources["estop.js"]))
    commands |= set(re.findall(r"(\w+): \"[A-Z]+\"", sources["controls.js"]))
    assert commands == {"estop", "pause", "resume", "stop"}
    assert "innerHTML" not in sources["logs.js"]
    assert "innerHTML" not in sources["screenshot.js"]
