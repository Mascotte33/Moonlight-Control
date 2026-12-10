import json
import time

import httpx
import pytest
from playwright.sync_api import expect

LIVE_MS = 10_000
BOT_TIMEOUT_MS = 15_000
CONTROLS = {"pause": "PAUSE", "resume": "RESUME", "stop": "STOP"}


def login(page, stack):
    page.goto(f"{stack.url}/dashboard/")
    page.fill("#token", stack.token)
    page.click("button[type=submit]")
    expect(page.locator("#bot-status")).to_have_text("ok", timeout=LIVE_MS)


def posts(page):
    sent = []
    page.on("request", lambda r: sent.append(r) if r.method != "GET" else None)
    return sent


def released(stack):
    if not stack.firmware_log.exists():
        return []
    return [line for line in stack.firmware_log.read_text().splitlines() if line == "X -> OK"]


def wait_for(check, what):
    deadline = time.monotonic() + LIVE_MS / 1000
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


def expect_confirmed(page, label):
    expect(page.locator("#control-bar")).to_have_attribute(
        "data-outcome", "confirmed", timeout=LIVE_MS
    )
    expect(page.locator("#control-status")).to_contain_text(f"{label} confirmed by the bot")
    expect(page.locator("#control-retry")).to_be_hidden()


def expect_failed(page, text):
    expect(page.locator("#control-bar")).to_have_attribute(
        "data-outcome", "failed", timeout=BOT_TIMEOUT_MS
    )
    expect(page.locator("#control-status")).to_contain_text(text)
    expect(page.locator("#control-retry")).to_be_visible()
    expect(page.locator("#control-bar")).to_have_css("background-color", "rgb(164, 22, 26)")


def test_stop_posts_stop_releases_all_inputs_and_confirms(firmware_stack, browser_page):
    page = browser_page
    login(page, firmware_stack)
    sent = posts(page)
    assert released(firmware_stack) == []
    page.click("#stop")
    expect_confirmed(page, "STOP")
    wait_for(lambda: len(released(firmware_stack)) == 1, "stop never released all inputs")
    assert [(r.url, json.loads(r.post_data)) for r in sent] == [
        (f"{firmware_stack.url}/command", {"cmd": "stop"})
    ]
    assert sent[0].headers["authorization"] == f"Bearer {firmware_stack.token}"
    wait_for(lambda: bot_state(firmware_stack) == "stopped", "bot never reached stopped")


def test_pause_releases_all_inputs_and_resume_runs_again(firmware_stack, browser_page):
    page = browser_page
    login(page, firmware_stack)
    sent = posts(page)
    page.click("#pause")
    expect_confirmed(page, "PAUSE")
    wait_for(lambda: len(released(firmware_stack)) == 1, "pause never released all inputs")
    wait_for(lambda: bot_state(firmware_stack) == "paused", "bot never paused")
    page.click("#resume")
    expect_confirmed(page, "RESUME")
    wait_for(lambda: bot_state(firmware_stack) == "running", "bot never resumed")
    assert len(released(firmware_stack)) == 1
    assert [json.loads(r.post_data) for r in sent] == [{"cmd": "pause"}, {"cmd": "resume"}]


@pytest.mark.parametrize("cmd", list(CONTROLS))
def test_each_control_shows_401_from_the_agent_in_red(firmware_stack, browser_page, cmd):
    page = browser_page
    login(page, firmware_stack)
    page.evaluate("sessionStorage.setItem('mlc.token', 'not-the-token')")
    page.click(f"#{cmd}")
    expect_failed(page, f"{CONTROLS[cmd]} FAILED (401): no valid token")
    expect(page.locator("#control-retry")).to_have_text(f"Retry {CONTROLS[cmd]}")
    assert released(firmware_stack) == []


@pytest.mark.parametrize("cmd", list(CONTROLS))
def test_each_control_shows_502_and_a_retry_that_succeeds_clears_it(
    firmware_stack, browser_page, cmd
):
    page = browser_page
    login(page, firmware_stack)
    sent = posts(page)
    page.route(
        "**/command", lambda r: r.fulfill(status=502, json={"detail": "reply breaks command.v1"})
    )
    page.click(f"#{cmd}")
    expect_failed(page, f"{CONTROLS[cmd]} FAILED (502): bad reply from the bot")
    expect(page.locator("#control-status")).to_contain_text("reply breaks command.v1")
    page.unroute("**/command")
    page.click("#control-retry")
    expect_confirmed(page, CONTROLS[cmd])
    assert [json.loads(r.post_data) for r in sent] == [{"cmd": cmd}] * 2


def test_each_control_shows_504_when_the_bot_is_down(firmware_stack, browser_page):
    page = browser_page
    login(page, firmware_stack)
    firmware_stack.bot.terminate()
    firmware_stack.bot.wait(5)
    for cmd, label in CONTROLS.items():
        page.click(f"#{cmd}")
        expect(page.locator("#control-status")).to_contain_text(f"{label} sent")
        expect_failed(page, f"{label} FAILED (504 timeout): the bot did not answer")
    assert released(firmware_stack) == []


def test_refusal_no_answer_and_unreachable_are_red(firmware_stack, browser_page):
    page = browser_page
    login(page, firmware_stack)
    refused = {"schema_version": 1, "id": "x", "ok": False, "error": "release all failed"}
    page.route("**/command", lambda r: r.fulfill(status=200, json=refused))
    page.click("#stop")
    expect_failed(page, "STOP REFUSED by the bot: release all failed")
    page.unroute("**/command")
    page.route("**/command", lambda route: None)
    page.click("#pause")
    expect_failed(page, "PAUSE FAILED (timeout): no answer within 5 s")
    page.unroute("**/command")
    page.route("**/command", lambda route: route.abort())
    page.click("#resume")
    expect_failed(page, "RESUME FAILED: agent unreachable")


def test_a_late_failure_does_not_hide_a_newer_confirmation(firmware_stack, browser_page):
    page = browser_page
    login(page, firmware_stack)
    held = []
    page.route("**/command", lambda route: route.continue_() if held else held.append(route))
    page.click("#pause")
    expect(page.locator("#control-status")).to_contain_text("PAUSE sent")
    page.click("#stop")
    expect_confirmed(page, "STOP")
    held[0].fulfill(status=502, json={"detail": "late"})
    page.wait_for_timeout(500)
    expect_confirmed(page, "STOP")


def test_controls_do_not_touch_the_estop_bar_and_estop_still_works(firmware_stack, browser_page):
    page = browser_page
    login(page, firmware_stack)
    page.route("**/command", lambda r: r.fulfill(status=502, json={"detail": "x"}))
    page.click("#pause")
    expect_failed(page, "PAUSE FAILED (502)")
    expect(page.locator("#estop-bar")).to_have_attribute("data-outcome", "idle")
    page.unroute("**/command")
    page.click("#estop")
    expect(page.locator("#estop-bar")).to_have_attribute(
        "data-outcome", "confirmed", timeout=LIVE_MS
    )
    expect(page.locator("#estop-status")).to_contain_text("E-STOP confirmed by the bot")
    expect(page.locator("#control-bar")).to_have_attribute("data-outcome", "failed")
    wait_for(lambda: len(released(firmware_stack)) == 1, "estop never released all inputs")


def test_no_live_mode_control_and_only_known_commands(firmware_stack, browser_page):
    page = browser_page
    login(page, firmware_stack)
    controls = page.locator("button, input, select, textarea, [contenteditable]")
    names = " ".join(
        f"{controls.nth(i).get_attribute('id')} {controls.nth(i).text_content()}"
        for i in range(controls.count())
    ).lower()
    assert "live" not in names
    sources = "".join(
        httpx.get(f"{firmware_stack.url}/dashboard/{name}", timeout=5).text
        for name in ("controls.js", "command.js", "estop.js", "app.js")
    )
    assert "live_mode" not in sources.replace("snap.bot.live_mode", "")
