import re
import secrets
import signal

import httpx
from playwright.sync_api import expect

LIVE_S = 10_000
DOWN_S = 25_000


def login(page, stack):
    page.goto(f"{stack.url}/dashboard/")
    page.fill("#token", stack.token)
    page.click("button[type=submit]")
    expect(page.locator("#freshness")).to_have_text("LIVE", timeout=LIVE_S)


def expect_level(page, level, timeout=LIVE_S):
    expect(page.locator("#freshness")).to_have_text(level, timeout=timeout)
    expect(page.locator("#board")).to_have_attribute("data-freshness", level.lower())


def age_s(page):
    return int(page.text_content("#age").split()[0])


def test_fresh_state_shows_live_with_bot_fields(dashboard_stack, browser_page):
    page = browser_page
    login(page, dashboard_stack)
    expect(page.locator("#bot-state")).to_have_text(
        re.compile("^(starting|running|paused|stopping|stopped|error)$")
    )
    expect(page.locator("#uptime")).to_have_text(re.compile(r"^\d+:\d\d:\d\d$"))
    expect(page.locator("#live-mode")).to_have_text("false")
    expect(page.locator("#version")).not_to_have_text("-")
    expect(page.locator("#age")).to_have_text(re.compile(r"^[0-4] s$"))
    expect(page.locator("#fields")).to_have_css("opacity", "1")
    controls = "input:not(#token), button:not([type=submit]):not(#logout)"
    allowed = ("estop", "estop-retry", "pause", "resume", "stop", "control-retry")
    allowed += ("screenshot-refresh", "logs-refresh")
    assert page.locator(controls + "".join(f":not(#{a})" for a in allowed)).count() == 0


def test_paused_bot_goes_stale_then_live_again(dashboard_stack, browser_page):
    page = browser_page
    bot = dashboard_stack.procs[0]
    login(page, dashboard_stack)
    bot.send_signal(signal.SIGSTOP)
    try:
        expect_level(page, "STALE")
        assert age_s(page) >= 5
        expect(page.locator("#freshness-reason")).to_have_text("no new state")
        expect(page.locator("#fields")).not_to_have_css("opacity", "1")
    finally:
        bot.send_signal(signal.SIGCONT)
    expect_level(page, "LIVE")


def test_bot_down_with_state_file_gone_is_disconnected(dashboard_stack, browser_page):
    page = browser_page
    login(page, dashboard_stack)
    dashboard_stack.procs[0].kill()
    dashboard_stack.procs[0].wait(5)
    dashboard_stack.state_file.unlink()
    expect_level(page, "DISCONNECTED")
    expect(page.locator("#freshness-reason")).to_have_text("bot down")
    expect(page.locator("#bot-state")).to_have_text("-")
    expect(page.locator("#age")).to_have_text("no data")


def test_bot_killed_leaving_its_state_file_goes_stale_then_disconnected(
    dashboard_stack, browser_page
):
    page = browser_page
    login(page, dashboard_stack)
    dashboard_stack.procs[0].kill()
    expect_level(page, "STALE")
    expect_level(page, "DISCONNECTED", timeout=DOWN_S)
    expect(page.locator("#freshness-reason")).to_have_text("bot down")
    assert age_s(page) >= 15


def test_agent_down_is_disconnected_and_never_live(dashboard_stack, browser_page):
    page = browser_page
    login(page, dashboard_stack)
    dashboard_stack.procs[1].kill()
    expect_level(page, "DISCONNECTED")
    expect(page.locator("#freshness-reason")).to_have_text("agent unreachable")
    expect(page.locator("#bot-status")).to_have_text("disconnected")
    expect(page.locator("#fields")).not_to_have_css("opacity", "1")
    page.wait_for_timeout(2000)
    expect(page.locator("#freshness")).to_have_text("DISCONNECTED")
    expect(page.locator("#board")).to_be_visible()
    assert page.evaluate("sessionStorage.getItem('mlc.token')") == dashboard_stack.token


def test_agent_restart_reconnects_to_live(dashboard_stack, browser_page):
    page = browser_page
    login(page, dashboard_stack)
    dashboard_stack.procs[1].kill()
    dashboard_stack.procs[1].wait(5)
    expect_level(page, "DISCONNECTED")
    with page.expect_websocket(timeout=LIVE_S) as reopened:
        dashboard_stack.relaunch_agent()
        expect_level(page, "LIVE")
    reopened.value.wait_for_event("framereceived", timeout=LIVE_S)
    expect(page.locator("#bot-status")).to_have_text("ok")
    expect_level(page, "LIVE")
    assert not reopened.value.is_closed()


def test_stream_drop_without_agent_loss_reconnects(dashboard_stack, browser_page):
    page = browser_page
    sockets = []
    page.on("websocket", lambda ws: sockets.append(ws))
    with page.expect_websocket(timeout=LIVE_S) as first:
        login(page, dashboard_stack)
    first.value.wait_for_event("framereceived", timeout=LIVE_S)
    with page.expect_websocket(timeout=LIVE_S) as reopened:
        page.evaluate("socket.close()")
    expect(page.locator("#bot-status")).to_have_text("ok", timeout=LIVE_S)
    expect_level(page, "LIVE")
    assert len(sockets) == 2
    assert not reopened.value.is_closed()
    assert httpx.get(f"{dashboard_stack.url}/health", timeout=2).json()["agent"] == "ok"


def test_forget_token_stops_reconnecting(dashboard_stack, browser_page):
    page = browser_page
    requests = []
    login(page, dashboard_stack)
    dashboard_stack.procs[1].kill()
    expect_level(page, "DISCONNECTED")
    page.click("#logout")
    page.on("request", lambda r: requests.append(r.url))
    page.wait_for_timeout(2500)
    assert requests == []
    expect(page.locator("#token")).to_be_visible()


def test_reconnect_to_an_agent_with_a_new_token_forgets_the_old_one(dashboard_stack, browser_page):
    page = browser_page
    login(page, dashboard_stack)
    dashboard_stack.procs[1].kill()
    dashboard_stack.procs[1].wait(5)
    expect_level(page, "DISCONNECTED")
    dashboard_stack.relaunch_agent(secrets.token_hex(32))
    expect(page.locator("#error")).to_contain_text("Wrong token", timeout=LIVE_S)
    expect(page.locator("#board")).to_be_hidden()
    assert page.evaluate("sessionStorage.length") == 0
