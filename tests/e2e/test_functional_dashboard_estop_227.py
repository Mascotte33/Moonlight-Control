import os
import re
import signal
import time
from pathlib import Path

from playwright.sync_api import expect

LIVE_S = 10_000
BOT_TIMEOUT_S = 15_000
DASHBOARD = Path(__file__).parents[2] / "src" / "mlc" / "agent" / "dashboard"


def login(page, stack):
    page.goto(f"{stack.url}/dashboard/")
    page.fill("#token", stack.token)
    page.click("button[type=submit]")
    expect(page.locator("#bot-status")).to_have_text("ok", timeout=LIVE_S)


def firmware_lines(stack):
    if not stack.firmware_log.exists():
        return []
    return stack.firmware_log.read_text().splitlines()


def wait_x(stack, count):
    deadline = time.monotonic() + LIVE_S / 1000
    while time.monotonic() < deadline:
        if firmware_lines(stack).count("X -> OK") >= count:
            return
        time.sleep(0.05)
    raise AssertionError(f"firmware got fewer than {count} X: {firmware_lines(stack)}")


def arduino_pid(stack):
    marker = f"--log={stack.firmware_log}".encode()
    for proc in Path("/proc").iterdir():
        if not proc.name.isdigit():
            continue
        try:
            argv = (proc / "cmdline").read_bytes().split(b"\0")
        except OSError:
            continue
        if marker in argv:
            return int(proc.name)
    raise AssertionError("fake arduino process not found")


def expect_failed(page):
    expect(page.locator("#estop-bar")).to_have_attribute(
        "data-outcome", "failed", timeout=BOT_TIMEOUT_S
    )
    expect(page.locator("#estop-retry")).to_be_visible()
    expect(page.locator("#estop-status")).not_to_contain_text("confirmed")


def expect_confirmed(page):
    expect(page.locator("#estop-bar")).to_have_attribute(
        "data-outcome", "confirmed", timeout=LIVE_S
    )
    expect(page.locator("#estop-retry")).to_be_hidden()


def test_arduino_lost_is_never_shown_as_confirmed(firmware_stack, browser_page):
    page = browser_page
    login(page, firmware_stack)
    pid = arduino_pid(firmware_stack)
    os.kill(pid, signal.SIGKILL)
    page.click("#estop")
    expect_failed(page)
    expect(page.locator("#estop-bar")).to_have_css("background-color", "rgb(164, 22, 26)")
    page.click("#estop-retry")
    expect_failed(page)
    assert "X -> OK" not in firmware_lines(firmware_stack)


def test_hung_bot_times_out_red_and_retry_releases_after_it_recovers(firmware_stack, browser_page):
    page = browser_page
    login(page, firmware_stack)
    bot = firmware_stack.bot.pid
    os.kill(bot, signal.SIGSTOP)
    try:
        page.click("#estop")
        expect_failed(page)
        expect(page.locator("#estop-status")).to_contain_text(re.compile("504|timeout"))
        assert firmware_lines(firmware_stack) == []
    finally:
        os.kill(bot, signal.SIGCONT)
    page.click("#estop-retry")
    expect_confirmed(page)
    wait_x(firmware_stack, 1)


def test_estop_without_token_then_login_and_retry_releases(firmware_stack, browser_page):
    page = browser_page
    page.goto(f"{firmware_stack.url}/dashboard/")
    page.click("#estop")
    expect_failed(page)
    page.fill("#token", firmware_stack.token)
    page.click("button[type=submit]")
    expect(page.locator("#bot-status")).to_have_text("ok", timeout=LIVE_S)
    expect(page.locator("#estop-retry")).to_be_visible()
    page.click("#estop-retry")
    expect_confirmed(page)
    wait_x(firmware_stack, 1)


def test_repeated_estop_releases_every_time(firmware_stack, browser_page):
    page = browser_page
    login(page, firmware_stack)
    page.click("#estop")
    expect_confirmed(page)
    wait_x(firmware_stack, 1)
    page.click("#estop")
    expect_confirmed(page)
    wait_x(firmware_stack, 2)


def test_estop_script_only_sends_estop_to_the_command_endpoint():
    source = (DASHBOARD / "estop.js").read_text()
    assert re.findall(r"fetch\(\s*\"([^\"]+)\"", source) == ["/command"]
    assert re.findall(r"cmd:\s*\"([^\"]+)\"", source) == ["estop"]
    assert "confirm(" not in source
    assert "alert(" not in source


def test_estop_bar_is_outside_the_login_and_board_sections():
    html = (DASHBOARD / "index.html").read_text()
    bar = html.index('<aside id="estop-bar"')
    assert bar < html.index("<main>")
    assert html.index("</aside>") < html.index("<main>")
    assert 'id="estop" type="button"' in html
