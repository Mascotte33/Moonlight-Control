import secrets
import signal
import time

from playwright.sync_api import expect

LIVE_S = 10_000
BOT_TIMEOUT_S = 15_000
VIEWPORTS = [(1280, 800), (375, 667)]


def login(page, stack):
    page.goto(f"{stack.url}/dashboard/")
    page.fill("#token", stack.token)
    page.click("button[type=submit]")
    expect_level(page, "LIVE")


def expect_level(page, level, timeout=LIVE_S):
    expect(page.locator("#freshness")).to_have_text(level, timeout=timeout)
    expect(page.locator("#board")).to_have_attribute("data-freshness", level.lower())


def estop_is_on_top(page):
    return page.evaluate(
        """() => {
            const box = document.getElementById("estop").getBoundingClientRect();
            const hit = document.elementFromPoint(box.x + box.width / 2, box.y + box.height / 2);
            return hit && hit.id === "estop" && box.top >= 0 && box.bottom <= innerHeight;
        }"""
    )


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


def expect_outcome(page, outcome, timeout=BOT_TIMEOUT_S):
    expect(page.locator("#estop-bar")).to_have_attribute("data-outcome", outcome, timeout=timeout)


def test_estop_stays_on_top_and_clickable_at_every_freshness_level(dashboard_stack, browser_page):
    page = browser_page
    bot, agent = dashboard_stack.procs[0], dashboard_stack.procs[1]
    login(page, dashboard_stack)
    checked = []
    for width, height in VIEWPORTS:
        page.set_viewport_size({"width": width, "height": height})
        page.mouse.wheel(0, 2000)
        assert estop_is_on_top(page), ("LIVE", width)
        checked.append(("LIVE", width))
    bot.send_signal(signal.SIGSTOP)
    try:
        expect_level(page, "STALE")
        for width, height in VIEWPORTS:
            page.set_viewport_size({"width": width, "height": height})
            assert estop_is_on_top(page), ("STALE", width)
            checked.append(("STALE", width))
    finally:
        bot.send_signal(signal.SIGCONT)
    agent.kill()
    agent.wait(5)
    expect_level(page, "DISCONNECTED")
    for width, height in VIEWPORTS:
        page.set_viewport_size({"width": width, "height": height})
        assert estop_is_on_top(page), ("DISCONNECTED", width)
        checked.append(("DISCONNECTED", width))
    assert len(checked) == 6


def test_stale_snapshot_of_a_dead_bot_never_makes_estop_look_confirmed(
    firmware_stack, browser_page
):
    page = browser_page
    login(page, firmware_stack)
    firmware_stack.bot.kill()
    firmware_stack.bot.wait(5)
    expect_level(page, "STALE")
    page.click("#estop")
    expect_outcome(page, "failed")
    expect(page.locator("#estop-retry")).to_be_visible()
    expect(page.locator("#estop-status")).not_to_contain_text("confirmed")
    expect(page.locator("#estop-bar")).to_have_css("background-color", "rgb(164, 22, 26)")
    assert "X -> OK" not in firmware_lines(firmware_stack)


def test_agent_down_estop_is_red_then_retry_after_restart_releases(firmware_stack, browser_page):
    page = browser_page
    agent = firmware_stack.procs[1]
    login(page, firmware_stack)
    agent.kill()
    agent.wait(5)
    expect_level(page, "DISCONNECTED")
    page.click("#estop")
    expect_outcome(page, "failed")
    expect(page.locator("#estop-status")).to_contain_text("unreachable")
    assert firmware_lines(firmware_stack) == []
    firmware_stack.relaunch_agent()
    expect_level(page, "LIVE")
    expect(page.locator("#estop-retry")).to_be_visible()
    page.click("#estop-retry")
    expect_outcome(page, "confirmed", timeout=LIVE_S)
    expect(page.locator("#estop-retry")).to_be_hidden()
    wait_x(firmware_stack, 1)


def test_estop_after_token_rotation_reports_401_not_confirmed(firmware_stack, browser_page):
    page = browser_page
    agent = firmware_stack.procs[1]
    login(page, firmware_stack)
    agent.kill()
    agent.wait(5)
    expect_level(page, "DISCONNECTED")
    firmware_stack.relaunch_agent(secrets.token_hex(32))
    expect(page.locator("#error")).to_contain_text("Wrong token", timeout=LIVE_S)
    page.click("#estop")
    expect_outcome(page, "failed")
    expect(page.locator("#estop-status")).to_contain_text("401")
    assert firmware_lines(firmware_stack) == []
