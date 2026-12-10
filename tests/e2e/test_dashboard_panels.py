import re
import struct
import zlib

import pytest
from playwright.sync_api import expect

LIVE_MS = 10_000
MAX_BYTES = 8 * 1024 * 1024


def png(width, height):
    def chunk(kind, data):
        crc = struct.pack(">I", zlib.crc32(kind + data))
        return struct.pack(">I", len(data)) + kind + data + crc

    rows = b"".join(b"\x00" + b"\xc1\x12\x1f" * width for _ in range(height))
    header = struct.pack(">IIBBBBB", width, height, 8, 2, 0, 0, 0)
    return (
        b"\x89PNG\r\n\x1a\n"
        + chunk(b"IHDR", header)
        + chunk(b"IDAT", zlib.compress(rows))
        + chunk(b"IEND", b"")
    )


def login(page, stack):
    page.goto(f"{stack.url}/dashboard/")
    page.fill("#token", stack.token)
    page.click("button[type=submit]")
    expect(page.locator("#bot-status")).to_have_text("ok", timeout=LIVE_MS)


def gets(page, path):
    seen = []
    page.on("request", lambda r: seen.append(r) if path in r.url else None)
    return seen


def expect_panel(page, panel, outcome, text):
    expect(page.locator(f"#{panel}-panel")).to_have_attribute(
        "data-outcome", outcome, timeout=LIVE_MS
    )
    expect(page.locator(f"#{panel}-status")).to_contain_text(text)


def test_screenshot_loads_on_demand_with_the_token_and_renders(dashboard_stack, browser_page):
    page = browser_page
    login(page, dashboard_stack)
    seen = gets(page, "/screenshot")
    page.wait_for_timeout(500)
    assert seen == []
    page.route(
        "**/screenshot", lambda r: r.fulfill(status=200, body=png(64, 48), content_type="image/png")
    )
    page.click("#screenshot-refresh")
    expect_panel(page, "screenshot", "ok", "Screenshot taken at")
    image = page.locator("#screenshot-img")
    expect(image).to_be_visible()
    expect(image).to_have_attribute("src", re.compile(r"^blob:"))
    assert image.evaluate("i => [i.complete, i.naturalWidth, i.naturalHeight]") == [True, 64, 48]
    assert [r.method for r in seen] == ["GET"]
    assert seen[0].headers["authorization"] == f"Bearer {dashboard_stack.token}"
    first = image.get_attribute("src")
    page.click("#screenshot-refresh")
    expect(image).not_to_have_attribute("src", first)
    expect_panel(page, "screenshot", "ok", "Screenshot taken at")
    assert len(seen) == 2


def test_screenshot_is_size_bounded_on_screen_and_in_bytes(dashboard_stack, browser_page):
    page = browser_page
    page.set_viewport_size({"width": 800, "height": 600})
    login(page, dashboard_stack)
    page.route(
        "**/screenshot",
        lambda r: r.fulfill(status=200, body=png(3840, 2160), content_type="image/png"),
    )
    page.click("#screenshot-refresh")
    expect_panel(page, "screenshot", "ok", "Screenshot taken at")
    box = page.locator("#screenshot-img").bounding_box()
    assert box["width"] <= 800
    assert box["height"] <= 600 * 0.7 + 2
    huge = b"\x89PNG\r\n\x1a\n" + b"\x00" * MAX_BYTES
    page.unroute("**/screenshot")
    page.route(
        "**/screenshot", lambda r: r.fulfill(status=200, body=huge, content_type="image/png")
    )
    page.click("#screenshot-refresh")
    expect_panel(page, "screenshot", "failed", "Screenshot refused: larger than 8 MiB")
    expect(page.locator("#screenshot-img")).to_be_hidden()


def test_screenshot_that_is_not_a_png_is_not_shown(dashboard_stack, browser_page):
    page = browser_page
    login(page, dashboard_stack)
    page.route(
        "**/screenshot",
        lambda r: r.fulfill(status=200, body="<svg onload=alert(1)>", content_type="text/html"),
    )
    page.click("#screenshot-refresh")
    expect_panel(page, "screenshot", "failed", "the agent did not send a PNG")
    expect(page.locator("#screenshot-img")).to_be_hidden()


def test_screenshot_shows_the_agents_own_503_without_a_display(dashboard_stack, browser_page):
    page = browser_page
    login(page, dashboard_stack)
    page.click("#screenshot-refresh")
    expect_panel(page, "screenshot", "failed", "Screenshot failed (503): no display")


def test_screenshot_401_from_the_agent_hides_the_old_image(dashboard_stack, browser_page):
    page = browser_page
    login(page, dashboard_stack)
    page.route(
        "**/screenshot", lambda r: r.fulfill(status=200, body=png(4, 4), content_type="image/png")
    )
    page.click("#screenshot-refresh")
    expect_panel(page, "screenshot", "ok", "Screenshot taken at")
    page.unroute("**/screenshot")
    page.evaluate("sessionStorage.setItem('mlc.token', 'not-the-token')")
    page.click("#screenshot-refresh")
    expect_panel(page, "screenshot", "failed", "Screenshot failed (401): no valid token")
    expect(page.locator("#screenshot-img")).to_be_hidden()


@pytest.mark.parametrize("status", [502, 504])
def test_screenshot_gateway_errors_are_shown(dashboard_stack, browser_page, status):
    page = browser_page
    login(page, dashboard_stack)
    page.route("**/screenshot", lambda r: r.fulfill(status=status, json={"detail": "upstream"}))
    page.click("#screenshot-refresh")
    expect_panel(page, "screenshot", "failed", f"Screenshot failed ({status}): upstream")


def test_screenshot_that_never_answers_times_out(dashboard_stack, browser_page):
    page = browser_page
    login(page, dashboard_stack)
    page.route("**/screenshot", lambda route: None)
    page.click("#screenshot-refresh")
    expect_panel(page, "screenshot", "loading", "Capturing screenshot")
    expect(page.locator("#screenshot-panel")).to_have_attribute(
        "data-outcome", "failed", timeout=20_000
    )
    expect(page.locator("#screenshot-status")).to_contain_text("no answer within 15 s")


def test_log_tail_shows_the_last_lines_as_text(dashboard_stack, browser_page):
    page = browser_page
    lines = [f"line {i}" for i in range(250)] + ["<img src=x onerror=alert(1)>"]
    dashboard_stack.log_file.write_text("\n".join(lines) + "\n")
    login(page, dashboard_stack)
    seen = gets(page, "/logs")
    page.click("#logs-refresh")
    expect_panel(page, "logs", "ok", "Last 200 lines at")
    shown = page.locator("#log-lines").text_content().split("\n")
    assert shown == lines[-200:]
    assert page.locator("#log-lines img").count() == 0
    assert [r.url for r in seen] == [f"{dashboard_stack.url}/logs?lines=200"]
    assert seen[0].headers["authorization"] == f"Bearer {dashboard_stack.token}"
    with dashboard_stack.log_file.open("a") as handle:
        handle.write("newest line\n")
    page.click("#logs-refresh")
    expect(page.locator("#log-lines")).to_contain_text("newest line")


def test_log_tail_shows_the_agents_404_and_401(dashboard_stack, browser_page):
    page = browser_page
    login(page, dashboard_stack)
    page.click("#logs-refresh")
    expect_panel(page, "logs", "failed", "Logs failed (404): log file not found")
    dashboard_stack.log_file.write_text("hello\n")
    page.evaluate("sessionStorage.setItem('mlc.token', 'not-the-token')")
    page.click("#logs-refresh")
    expect_panel(page, "logs", "failed", "Logs failed (401): no valid token")
    expect(page.locator("#log-lines")).to_have_text("")


@pytest.mark.parametrize("status", [502, 504])
def test_log_tail_gateway_errors_clear_old_lines(dashboard_stack, browser_page, status):
    page = browser_page
    dashboard_stack.log_file.write_text("old\n")
    login(page, dashboard_stack)
    page.click("#logs-refresh")
    expect(page.locator("#log-lines")).to_have_text("old", timeout=LIVE_MS)
    page.route("**/logs*", lambda r: r.fulfill(status=status, json={"detail": "upstream"}))
    page.click("#logs-refresh")
    expect_panel(page, "logs", "failed", f"Logs failed ({status}): upstream")
    expect(page.locator("#log-lines")).to_have_text("")


def test_log_tail_rejects_a_malformed_reply(dashboard_stack, browser_page):
    page = browser_page
    login(page, dashboard_stack)
    page.route("**/logs*", lambda r: r.fulfill(status=200, json={"lines": [1, {"a": 2}]}))
    page.click("#logs-refresh")
    expect_panel(page, "logs", "failed", "Logs failed: bad reply from the agent")


def test_a_hung_screenshot_does_not_block_estop_or_stop(firmware_stack, browser_page):
    page = browser_page
    login(page, firmware_stack)
    hung = []
    page.route("**/screenshot", lambda route: hung.append(route))
    page.click("#screenshot-refresh")
    page.click("#screenshot-refresh")
    expect_panel(page, "screenshot", "loading", "Capturing screenshot")
    page.click("#stop")
    expect(page.locator("#control-bar")).to_have_attribute(
        "data-outcome", "confirmed", timeout=LIVE_MS
    )
    page.click("#estop")
    expect(page.locator("#estop-bar")).to_have_attribute(
        "data-outcome", "confirmed", timeout=LIVE_MS
    )
    assert len(hung) == 2
    lines = firmware_stack.firmware_log.read_text().splitlines()
    assert lines.count("X -> OK") == 2


@pytest.mark.parametrize("panel", ["screenshot", "logs"])
def test_a_redirect_elsewhere_never_gets_the_token(dashboard_stack, browser_page, panel):
    page = browser_page
    login(page, dashboard_stack)
    elsewhere = []
    page.route("http://127.0.0.2:*/**", lambda r: (elsewhere.append(r.request), r.abort()))
    page.route(
        f"{dashboard_stack.url}/{panel}*",
        lambda r: r.fulfill(status=302, headers={"Location": "http://127.0.0.2:9/steal"}),
    )
    page.click(f"#{panel}-refresh")
    expect(page.locator(f"#{panel}-panel")).to_have_attribute(
        "data-outcome", "failed", timeout=LIVE_MS
    )
    assert all("authorization" not in r.headers for r in elsewhere)
    assert dashboard_stack.token not in page.content()
