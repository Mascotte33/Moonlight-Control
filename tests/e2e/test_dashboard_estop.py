import json
import time

import httpx
import pytest
from playwright.sync_api import expect

LIVE_S = 10_000
BOT_TIMEOUT_S = 15_000
VIEWPORTS = [
    {"width": 1920, "height": 1080},
    {"width": 1280, "height": 720},
    {"width": 360, "height": 640},
]


def open_page(page, stack):
    page.goto(f"{stack.url}/dashboard/")


def login(page, stack):
    open_page(page, stack)
    page.fill("#token", stack.token)
    page.click("button[type=submit]")
    expect(page.locator("#bot-status")).to_have_text("ok", timeout=LIVE_S)


def estop_requests(page):
    sent = []
    page.on("request", lambda r: sent.append(r) if r.method != "GET" else None)
    return sent


def released(stack):
    if not stack.firmware_log.exists():
        return []
    return [line for line in stack.firmware_log.read_text().splitlines() if line == "X -> OK"]


def wait_held(page, held):
    deadline = time.monotonic() + LIVE_S / 1000
    while not held:
        assert time.monotonic() < deadline, "the first /command request was never held"
        page.wait_for_timeout(50)


def wait_released(stack, count):
    deadline = time.monotonic() + LIVE_S / 1000
    while time.monotonic() < deadline:
        if len(released(stack)) >= count:
            return
        time.sleep(0.05)
    raise AssertionError("firmware never released all inputs")


def bot_state(stack):
    reply = httpx.get(
        f"{stack.url}/state", headers={"Authorization": f"Bearer {stack.token}"}, timeout=5
    )
    return reply.json()["snapshot"]["bot"]["state"]


def expect_failed(page, text):
    expect(page.locator("#estop-bar")).to_have_attribute(
        "data-outcome", "failed", timeout=BOT_TIMEOUT_S
    )
    expect(page.locator("#estop-status")).to_contain_text(text)
    expect(page.locator("#estop-retry")).to_be_visible()


def expect_confirmed(page):
    expect(page.locator("#estop-bar")).to_have_attribute(
        "data-outcome", "confirmed", timeout=LIVE_S
    )
    expect(page.locator("#estop-status")).to_contain_text("E-STOP confirmed")
    expect(page.locator("#estop-retry")).to_be_hidden()


@pytest.mark.parametrize("viewport", VIEWPORTS, ids=lambda v: f"{v['width']}x{v['height']}")
def test_estop_is_visible_on_every_screen_and_state(firmware_stack, browser_page, viewport):
    page = browser_page
    page.set_viewport_size(viewport)
    open_page(page, firmware_stack)
    expect(page.locator("#estop")).to_be_in_viewport(ratio=1)
    login(page, firmware_stack)
    expect(page.locator("#estop")).to_be_in_viewport(ratio=1)
    page.evaluate("document.body.style.minHeight = '5000px'")
    page.mouse.wheel(0, 4000)
    expect(page.locator("#estop")).to_be_in_viewport(ratio=1)
    page.click("#logout")
    expect(page.locator("#estop")).to_be_in_viewport(ratio=1)
    expect(page.locator("#estop-bar")).to_have_css("z-index", "2147483647")


def test_one_click_posts_estop_and_firmware_releases_all(firmware_stack, browser_page):
    page = browser_page
    dialogs = []
    page.on("dialog", lambda d: dialogs.append(d.message))
    login(page, firmware_stack)
    sent = estop_requests(page)
    assert released(firmware_stack) == []
    page.click("#estop")
    expect_confirmed(page)
    wait_released(firmware_stack, 1)
    assert dialogs == []
    assert len(sent) == 1
    assert sent[0].method == "POST"
    assert sent[0].url == f"{firmware_stack.url}/command"
    assert json.loads(sent[0].post_data) == {"cmd": "estop"}
    assert sent[0].headers["authorization"] == f"Bearer {firmware_stack.token}"
    deadline = time.monotonic() + LIVE_S / 1000
    while bot_state(firmware_stack) != "stopped" and time.monotonic() < deadline:
        time.sleep(0.05)
    assert bot_state(firmware_stack) == "stopped"


def test_estop_works_when_the_state_stream_is_down_and_stale(firmware_stack, browser_page):
    page = browser_page
    page.route_web_socket("**/ws/state", lambda ws: ws.close())
    open_page(page, firmware_stack)
    page.fill("#token", firmware_stack.token)
    page.click("button[type=submit]")
    expect(page.locator("#updated")).not_to_have_text("never", timeout=LIVE_S)
    page.route("**/state", lambda route: route.abort())
    expect(page.locator("#bot-status")).to_have_text("disconnected", timeout=LIVE_S)
    expect(page.locator("#freshness")).to_have_text("DISCONNECTED")
    stale = page.text_content("#updated")
    page.wait_for_timeout(1500)
    expect(page.locator("#updated")).to_have_text(stale)
    page.click("#estop")
    expect_confirmed(page)
    wait_released(firmware_stack, 1)


def test_504_when_the_bot_is_down_is_red_and_retry_keeps_being_offered(
    firmware_stack, browser_page
):
    page = browser_page
    login(page, firmware_stack)
    firmware_stack.bot.kill()
    firmware_stack.bot.wait(5)
    sent = estop_requests(page)
    page.click("#estop")
    expect_failed(page, "504")
    expect(page.locator("#estop-bar")).to_have_css("background-color", "rgb(164, 22, 26)")
    page.click("#estop-retry")
    expect(page.locator("#estop-bar")).to_have_attribute("data-outcome", "sending")
    expect_failed(page, "504")
    page.click("#estop-retry")
    expect_failed(page, "504")
    assert [json.loads(r.post_data) for r in sent] == [{"cmd": "estop"}] * 3
    assert released(firmware_stack) == []


def test_502_is_red_and_a_retry_that_succeeds_clears_it(firmware_stack, browser_page):
    page = browser_page
    login(page, firmware_stack)
    bad = {"detail": "reply breaks command.v1"}
    page.route("**/command", lambda r: r.fulfill(status=502, json=bad))
    page.click("#estop")
    expect_failed(page, "502")
    page.click("#estop-retry")
    expect_failed(page, "502")
    assert released(firmware_stack) == []
    page.unroute("**/command")
    page.click("#estop-retry")
    expect_confirmed(page)
    wait_released(firmware_stack, 1)


def test_no_answer_times_out_in_red_with_retry(firmware_stack, browser_page):
    page = browser_page
    login(page, firmware_stack)
    page.route("**/command", lambda route: None)
    page.click("#estop")
    expect(page.locator("#estop-status")).to_contain_text("E-STOP sent")
    expect_failed(page, "timeout")
    page.unroute("**/command")
    page.click("#estop-retry")
    expect_confirmed(page)


def test_agent_unreachable_is_red_with_retry(firmware_stack, browser_page):
    page = browser_page
    login(page, firmware_stack)
    page.route("**/command", lambda route: route.abort())
    page.click("#estop")
    expect_failed(page, "agent unreachable")


def test_bot_refusal_is_red_with_retry(firmware_stack, browser_page):
    page = browser_page
    login(page, firmware_stack)
    refused = {"schema_version": 1, "id": "x", "ok": False, "error": "release all failed"}
    page.route("**/command", lambda r: r.fulfill(status=200, json=refused))
    page.click("#estop")
    expect_failed(page, "REFUSED by the bot: release all failed")


def test_estop_without_a_token_says_so_loudly(firmware_stack, browser_page):
    page = browser_page
    open_page(page, firmware_stack)
    page.click("#estop")
    expect_failed(page, "401")
    assert released(firmware_stack) == []


def test_a_late_failure_does_not_hide_a_newer_confirmation(firmware_stack, browser_page):
    page = browser_page
    page.add_init_script(
        """
        const send = window.fetch.bind(window);
        let delayed = false;
        window.fetch = (input, init) => {
          if (delayed || input !== "/command") return send(input, init);
          delayed = true;
          return new Promise(r => setTimeout(r, 500)).then(() => send(input, init));
        };
        """
    )
    login(page, firmware_stack)
    held = []
    page.route("**/command", lambda route: route.continue_() if held else held.append(route))
    page.click("#estop")
    expect(page.locator("#estop-status")).to_contain_text("E-STOP sent")
    wait_held(page, held)
    assert len(held) == 1
    page.click("#estop")
    expect_confirmed(page)
    held[0].fulfill(status=502, json={"detail": "late"})
    page.wait_for_timeout(500)
    expect_confirmed(page)


def reload_with_estop_script_held(page, stack):
    held = []
    page.route("**/dashboard/estop.js", lambda route: held.append(route))
    page.goto(f"{stack.url}/dashboard/", wait_until="commit")
    expect(page.locator("#estop")).to_be_visible(timeout=LIVE_S)
    wait_held(page, held)
    return held


def test_an_early_tap_is_kept_and_sent_once(firmware_stack, browser_page):
    page = browser_page
    login(page, firmware_stack)
    held = reload_with_estop_script_held(page, firmware_stack)
    sent = estop_requests(page)
    expect(page.locator("#estop-status")).to_have_text("Loading")
    page.click("#estop", no_wait_after=True)
    page.click("#estop", no_wait_after=True)
    expect(page.locator("#estop-bar")).to_have_attribute("data-outcome", "sending")
    expect(page.locator("#estop-status")).to_contain_text("not sent yet")
    assert sent == []
    assert released(firmware_stack) == []
    held[0].continue_()
    expect_confirmed(page)
    wait_released(firmware_stack, 1)
    page.wait_for_timeout(500)
    assert [json.loads(r.post_data) for r in sent] == [{"cmd": "estop"}]
    assert released(firmware_stack) == ["X -> OK"]
    page.click("#estop")
    wait_released(firmware_stack, 2)
    page.wait_for_timeout(500)
    assert len(sent) == 2


def test_an_early_tap_without_a_token_fails_loudly(firmware_stack, browser_page):
    page = browser_page
    held = reload_with_estop_script_held(page, firmware_stack)
    page.click("#estop", no_wait_after=True)
    held[0].continue_()
    expect_failed(page, "401")
    assert released(firmware_stack) == []


def test_an_early_tap_with_the_bot_down_fails_and_offers_retry(firmware_stack, browser_page):
    page = browser_page
    login(page, firmware_stack)
    held = reload_with_estop_script_held(page, firmware_stack)
    firmware_stack.bot.kill()
    firmware_stack.bot.wait(5)
    page.click("#estop", no_wait_after=True)
    held[0].continue_()
    expect_failed(page, "504")


def test_the_bar_says_ready_only_once_the_estop_script_ran(firmware_stack, browser_page):
    page = browser_page
    held = reload_with_estop_script_held(page, firmware_stack)
    page.wait_for_timeout(500)
    expect(page.locator("#estop-status")).to_have_text("Loading")
    sent = estop_requests(page)
    held[0].continue_()
    expect(page.locator("#estop-status")).to_have_text("Ready")
    page.wait_for_timeout(500)
    assert sent == []


def test_the_bar_never_says_ready_without_the_early_script(firmware_stack, browser_page):
    page = browser_page
    login(page, firmware_stack)
    page.route("**/dashboard/early_estop.js", lambda route: route.abort())
    open_page(page, firmware_stack)
    expect(page.locator("#estop-status")).to_have_text("Loading")
    page.click("#estop")
    expect_confirmed(page)
    wait_released(firmware_stack, 1)


@pytest.mark.parametrize("tap_first", [True, False])
@pytest.mark.parametrize("fault", ["unreachable", "404"])
def test_the_bar_says_failed_when_the_estop_script_cannot_load(
    firmware_stack, browser_page, tap_first, fault
):
    page = browser_page
    held = reload_with_estop_script_held(page, firmware_stack)
    if tap_first:
        page.click("#estop", no_wait_after=True)
    if fault == "404":
        held[0].fulfill(status=404, json={"detail": "Not Found"})
    else:
        held[0].abort()
    bar = page.locator("#estop-bar")
    expect(bar).to_have_attribute("data-outcome", "failed", timeout=LIVE_S)
    expect(page.locator("#estop-status")).to_contain_text("E-STOP FAILED")
    page.click("#estop")
    expect(bar).to_have_attribute("data-outcome", "failed")
    expect(page.locator("#estop-status")).to_contain_text("nothing was sent")
    assert released(firmware_stack) == []
