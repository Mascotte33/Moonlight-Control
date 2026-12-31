import signal
import time
from urllib.parse import urlsplit

from playwright.sync_api import expect

LIVE_S = 10_000
DOWN_S = 25_000
RECORD = """() => {
  window.levels = [];
  setInterval(() => window.levels.push(document.getElementById("freshness").textContent), 50);
}"""


def login(page, stack):
    page.goto(f"{stack.url}/dashboard/")
    page.fill("#token", stack.token)
    page.click("button[type=submit]")
    expect(page.locator("#freshness")).to_have_text("LIVE", timeout=LIVE_S)


def expect_level(page, level, timeout=LIVE_S):
    expect(page.locator("#freshness")).to_have_text(level, timeout=timeout)
    expect(page.locator("#board")).to_have_attribute("data-freshness", level.lower())


def levels(page):
    return page.evaluate("window.levels")


def test_hung_agent_with_an_open_socket_is_never_shown_live(dashboard_stack, browser_page):
    page = browser_page
    agent = dashboard_stack.procs[1]
    login(page, dashboard_stack)
    agent.send_signal(signal.SIGSTOP)
    try:
        page.evaluate(RECORD)
        expect_level(page, "STALE")
        expect_level(page, "DISCONNECTED", timeout=DOWN_S)
        seen = levels(page)
        after = seen[seen.index("STALE") :]
        assert "LIVE" not in after, after
        expect(page.locator("#fields")).not_to_have_css("opacity", "1")
    finally:
        agent.send_signal(signal.SIGCONT)
    expect_level(page, "LIVE", timeout=DOWN_S)


def test_agent_restart_while_the_bot_is_dead_never_shows_the_old_snapshot_live(
    dashboard_stack, browser_page
):
    page = browser_page
    login(page, dashboard_stack)
    dashboard_stack.procs[0].kill()
    dashboard_stack.procs[0].wait(5)
    killed = time.monotonic()
    dashboard_stack.procs[1].kill()
    dashboard_stack.procs[1].wait(5)
    expect_level(page, "DISCONNECTED")
    expect(page.locator("#freshness-reason")).to_have_text("agent unreachable")
    time.sleep(max(0.0, 6 - (time.monotonic() - killed)))
    page.evaluate(RECORD)
    with page.expect_websocket(timeout=LIVE_S):
        dashboard_stack.relaunch_agent()
    expect(page.locator("#bot-status")).to_have_text("stale", timeout=LIVE_S)
    expect_level(page, "DISCONNECTED", timeout=DOWN_S)
    expect(page.locator("#freshness-reason")).to_have_text("bot down")
    assert "LIVE" not in levels(page), levels(page)
    assert int(page.text_content("#age").split()[0]) >= 15


def test_page_only_reads_from_the_agent_through_a_whole_walk(dashboard_stack, browser_page):
    page = browser_page
    requests = []
    sockets = []
    sent_frames = []
    page.on("request", lambda r: requests.append((r.method, urlsplit(r.url).path)))

    def watch(ws):
        sockets.append(urlsplit(ws.url).path)
        ws.on("framesent", lambda f: sent_frames.append(f))

    page.on("websocket", watch)
    login(page, dashboard_stack)
    bot = dashboard_stack.procs[0]
    bot.send_signal(signal.SIGSTOP)
    try:
        expect_level(page, "STALE")
    finally:
        bot.send_signal(signal.SIGCONT)
    expect_level(page, "LIVE")
    with page.expect_websocket(timeout=LIVE_S):
        page.evaluate("socket.close()")
    expect_level(page, "LIVE")
    dashboard_stack.procs[1].kill()
    dashboard_stack.procs[1].wait(5)
    expect_level(page, "DISCONNECTED")
    dashboard_stack.relaunch_agent()
    expect_level(page, "LIVE")
    expect(page.locator("#live-mode")).to_have_text("false")
    assert {m for m, _ in requests} == {"GET"}, requests
    paths = {p for _, p in requests}
    assert "/state" in paths
    assert all(p == "/state" or p.startswith("/dashboard/") for p in paths), paths
    assert len(sockets) >= 3
    assert set(sockets) == {"/ws/state"}, sockets
    assert sent_frames == []
