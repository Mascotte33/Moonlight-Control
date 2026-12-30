import json
import re
from pathlib import Path

import httpx
import pytest
from e2e.test_dashboard_estop import (
    LIVE_S,
    estop_requests,
    expect_confirmed,
    login,
    released,
    reload_with_estop_script_held,
    wait_released,
)
from e2e.test_early_estop import APP_NOT_LOADED, RECORD_STATUS, answer, expect_nothing_sent
from e2e.test_phone_app import (  # noqa: F401 - pytest fixtures
    WAIT_MS,
    WITHOUT_SW,
    count_posts,
    open_with_estop_script_held,
    phone_hub,
    phone_page,
)
from playwright.sync_api import expect

ROOT = Path(__file__).resolve().parents[2]
ESTOP_JS = (ROOT / "src/mlc/agent/dashboard/estop.js").read_text()
CLICK = '  node("estop").addEventListener("click", send);\n'
ARMED = '  node("estop-bar").dataset.armed = "true";\n'
BOOM = '  throw new Error("estop.js broke");\n'


def broken_at(anchor, before):
    assert ESTOP_JS.count(anchor) == 1
    return ESTOP_JS.replace(anchor, BOOM + anchor if before else anchor + BOOM)


def live_mode(stack):
    headers = {"Authorization": f"Bearer {stack.token}"}
    reply = httpx.get(f"{stack.url}/state", headers=headers, timeout=5)
    return reply.json()["snapshot"]["bot"]["live_mode"]


@pytest.mark.parametrize("key", [None, "Enter", "Space"])
def test_the_real_script_that_throws_just_before_its_handler_is_failed(
    firmware_stack, browser_page, key
):
    page = browser_page
    login(page, firmware_stack)
    page.add_init_script(RECORD_STATUS)
    held = reload_with_estop_script_held(page, firmware_stack)
    sent = estop_requests(page)
    if key:
        page.locator("#estop").press(key, no_wait_after=True)
        expect(page.locator("#estop-status")).to_contain_text("not sent yet")
    answer(held[0], broken_at(CLICK, before=True))
    expect_nothing_sent(page)
    page.locator("#estop").press(key or "Enter")
    page.wait_for_timeout(500)
    expect_nothing_sent(page)
    assert "Ready" not in page.evaluate("window.__bar")
    assert sent == []
    assert released(firmware_stack) == []
    assert live_mode(firmware_stack) is False


@pytest.mark.parametrize("tap_first", [True, False])
def test_a_script_that_throws_after_it_is_armed_still_sends_the_estop_once(
    firmware_stack, browser_page, tap_first
):
    page = browser_page
    login(page, firmware_stack)
    held = reload_with_estop_script_held(page, firmware_stack)
    sent = estop_requests(page)
    if tap_first:
        page.click("#estop", no_wait_after=True)
    answer(held[0], broken_at(ARMED, before=False))
    if not tap_first:
        expect(page.locator("#estop-status")).to_have_text("Ready", timeout=LIVE_S)
        page.click("#estop")
    expect_confirmed(page)
    wait_released(firmware_stack, 1)
    page.wait_for_timeout(500)
    assert [json.loads(r.post_data) for r in sent] == [{"cmd": "estop"}]
    assert released(firmware_stack) == ["X -> OK"]


def test_an_old_cached_estop_script_without_the_mark_never_blocks_a_tap(
    firmware_stack, browser_page
):
    page = browser_page
    login(page, firmware_stack)
    held = reload_with_estop_script_held(page, firmware_stack)
    assert ESTOP_JS.count(ARMED) == 1
    answer(held[0], ESTOP_JS.replace(ARMED, ""))
    expect_nothing_sent(page)
    page.click("#estop")
    expect_confirmed(page)
    wait_released(firmware_stack, 1)


@WITHOUT_SW
@pytest.mark.parametrize("tap_first", [True, False])
@pytest.mark.parametrize("body", ["", "function ("], ids=["empty", "syntax error"])
def test_the_phone_bar_is_failed_when_the_relay_script_does_not_run(
    phone_hub,  # noqa: F811
    phone_page,  # noqa: F811
    body,
    tap_first,
):
    phone_page.add_init_script(RECORD_STATUS)
    phone_page.route("**/app/relay.js", lambda route: answer(route, body))
    held = open_with_estop_script_held(phone_page, phone_hub)
    sent = count_posts(phone_page)
    before = len(released(phone_hub.bots))
    if tap_first:
        phone_page.tap("#estop", no_wait_after=True)
    held[0].continue_()
    expect_nothing_sent(phone_page, APP_NOT_LOADED)
    phone_page.tap("#estop")
    phone_page.wait_for_timeout(500)
    expect_nothing_sent(phone_page, APP_NOT_LOADED)
    assert "Ready" not in phone_page.evaluate("window.__bar")
    assert sent == []
    assert len(released(phone_hub.bots)) == before
    phone_page.problems.clear()


@WITHOUT_SW
def test_the_phone_recovers_after_a_reload_and_releases_all_inputs(
    phone_hub,  # noqa: F811
    phone_page,  # noqa: F811
):
    held = open_with_estop_script_held(phone_page, phone_hub)
    before = len(released(phone_hub.bots))
    answer(held[0], "")
    expect_nothing_sent(phone_page, APP_NOT_LOADED)
    phone_page.unroute("**/shared/estop.js")
    phone_page.reload()
    expect(phone_page.locator("#estop-status")).to_have_text("Ready", timeout=WAIT_MS)
    phone_page.tap("#estop")
    expect(phone_page.locator("#estop-bar")).to_have_attribute(
        "data-outcome", "confirmed", timeout=WAIT_MS
    )
    wait_released(phone_hub.bots, before + 1)


def test_the_feature_map_names_the_right_test_for_each_estop_entry():
    text = (ROOT / "verify/features/dashboard.md").read_text()
    entries = dict(re.findall(r"^- `(dashboard-[\w-]+)`:(.*?)(?=^- |^#)", text, re.M | re.S))
    late = "test_a_late_failure_does_not_hide_a_newer_confirmation"
    assert late in entries["dashboard-estop"]
    assert late not in entries["dashboard-estop-loading"]
    assert "tests/e2e/test_early_estop.py" in entries["dashboard-estop-loading"]
    named = re.findall(r"::(test_\w+)", entries["dashboard-estop-loading"])
    source = (ROOT / "tests/e2e/test_dashboard_estop.py").read_text()
    assert named
    assert all(f"def {name}(" in source for name in named)
