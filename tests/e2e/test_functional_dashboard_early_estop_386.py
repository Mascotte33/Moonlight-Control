import json
import os
import signal
import time

import httpx
import pytest
from playwright.sync_api import expect

LIVE_S = 10_000
BOT_TIMEOUT_S = 15_000
RECORD_STATUS = """
window.__bar = [];
document.addEventListener("load", (event) => {
  const { tagName, src } = event.target;
  if (tagName === "SCRIPT" && src.endsWith("/estop.js")) __bar.push("RAN");
}, true);
new MutationObserver(() => {
  const status = document.getElementById("estop-status");
  if (status && __bar.at(-1) !== status.textContent) __bar.push(status.textContent);
}).observe(document, { childList: true, subtree: true, characterData: true });
"""


def login(page, stack):
    page.goto(f"{stack.url}/dashboard/")
    page.fill("#token", stack.token)
    page.click("button[type=submit]")
    expect(page.locator("#bot-status")).to_have_text("ok", timeout=LIVE_S)


def reload_held(page, stack, script):
    held = []
    page.route(f"**/dashboard/{script}", lambda route: held.append(route))
    page.goto(f"{stack.url}/dashboard/", wait_until="commit")
    deadline = time.monotonic() + LIVE_S / 1000
    while not held:
        assert time.monotonic() < deadline, f"{script} was never requested"
        page.wait_for_timeout(50)
    return held


def record_posts(page):
    sent = []
    page.on("request", lambda r: sent.append(r) if r.method != "GET" else None)
    return sent


def releases(stack):
    if not stack.firmware_log.exists():
        return 0
    return stack.firmware_log.read_text().splitlines().count("X -> OK")


def wait_released(stack, count):
    deadline = time.monotonic() + LIVE_S / 1000
    while releases(stack) < count:
        assert time.monotonic() < deadline, "firmware never released all inputs"
        time.sleep(0.05)


def expect_outcome(page, outcome):
    expect(page.locator("#estop-bar")).to_have_attribute(
        "data-outcome", outcome, timeout=BOT_TIMEOUT_S
    )


def test_early_tap_stops_the_bot_and_live_mode_stays_off(firmware_stack, browser_page):
    page = browser_page
    login(page, firmware_stack)
    held = reload_held(page, firmware_stack, "estop.js")
    page.click("#estop", no_wait_after=True)
    assert releases(firmware_stack) == 0
    held[0].continue_()
    expect_outcome(page, "confirmed")
    wait_released(firmware_stack, 1)
    headers = {"Authorization": f"Bearer {firmware_stack.token}"}
    deadline = time.monotonic() + LIVE_S / 1000
    while True:
        reply = httpx.get(f"{firmware_stack.url}/state", headers=headers, timeout=5)
        bot = reply.json()["snapshot"]["bot"]
        if bot["state"] == "stopped":
            break
        assert time.monotonic() < deadline, bot
        time.sleep(0.05)
    assert bot["live_mode"] is False


@pytest.mark.parametrize("key", ["Enter", "Space"])
def test_early_keyboard_press_is_kept_and_sent_once(firmware_stack, browser_page, key):
    page = browser_page
    login(page, firmware_stack)
    held = reload_held(page, firmware_stack, "estop.js")
    sent = record_posts(page)
    page.locator("#estop").press(key, no_wait_after=True)
    expect(page.locator("#estop-status")).to_contain_text("not sent yet")
    held[0].continue_()
    expect_outcome(page, "confirmed")
    wait_released(firmware_stack, 1)
    page.wait_for_timeout(500)
    assert [json.loads(r.post_data) for r in sent] == [{"cmd": "estop"}]
    assert releases(firmware_stack) == 1


@pytest.mark.parametrize("earlier_script", ["staleness.js", "agent_request.js", "command.js"])
@pytest.mark.parametrize("loads", [True, False])
def test_tap_survives_a_slow_or_broken_script_before_estop(
    firmware_stack, browser_page, earlier_script, loads
):
    page = browser_page
    login(page, firmware_stack)
    held = reload_held(page, firmware_stack, earlier_script)
    sent = record_posts(page)
    expect(page.locator("#estop-status")).to_have_text("Loading")
    page.click("#estop", no_wait_after=True)
    expect(page.locator("#estop-status")).to_contain_text("not sent yet")
    assert sent == []
    if loads:
        held[0].continue_()
    else:
        held[0].abort()
    expect_outcome(page, "confirmed")
    wait_released(firmware_stack, 1)
    assert len([r for r in sent if r.url.endswith("/command")]) == 1


def test_ready_is_never_shown_before_estop_js_ran_in_the_whole_load(firmware_stack, browser_page):
    page = browser_page
    page.add_init_script(RECORD_STATUS)
    held = reload_held(page, firmware_stack, "estop.js")
    held[0].continue_()
    expect(page.locator("#estop-status")).to_have_text("Ready")
    assert page.evaluate("window.__bar") == ["Loading", "RAN", "Ready"]


def test_no_estop_button_is_offered_before_the_early_listener_exists(firmware_stack, browser_page):
    page = browser_page
    held = reload_held(page, firmware_stack, "early_estop.js")
    page.wait_for_timeout(300)
    assert page.locator("#estop").count() == 0
    held[0].continue_()
    expect(page.locator("#estop-status")).to_have_text("Ready", timeout=LIVE_S)


def test_a_script_that_cannot_load_sends_nothing_and_a_reload_recovers(
    firmware_stack, browser_page
):
    page = browser_page
    login(page, firmware_stack)
    held = reload_held(page, firmware_stack, "estop.js")
    sent = record_posts(page)
    page.click("#estop", no_wait_after=True)
    held[0].abort()
    expect_outcome(page, "failed")
    expect(page.locator("#estop-status")).to_contain_text("E-STOP FAILED")
    page.click("#estop")
    page.wait_for_timeout(300)
    assert sent == []
    page.unroute("**/dashboard/estop.js")
    page.reload()
    expect(page.locator("#estop-status")).to_have_text("Ready")
    page.click("#estop")
    expect_outcome(page, "confirmed")
    wait_released(firmware_stack, 1)


def test_early_tap_with_a_hung_bot_turns_red_and_retry_releases(firmware_stack, browser_page):
    page = browser_page
    login(page, firmware_stack)
    held = reload_held(page, firmware_stack, "estop.js")
    page.click("#estop", no_wait_after=True)
    os.kill(firmware_stack.bot.pid, signal.SIGSTOP)
    try:
        held[0].continue_()
        expect_outcome(page, "failed")
        expect(page.locator("#estop-retry")).to_be_visible()
    finally:
        os.kill(firmware_stack.bot.pid, signal.SIGCONT)
    before = releases(firmware_stack)
    page.click("#estop-retry")
    expect_outcome(page, "confirmed")
    wait_released(firmware_stack, before + 1)
