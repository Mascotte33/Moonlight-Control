import re

import pytest
from e2e.test_dashboard_estop import (
    LIVE_S,
    estop_requests,
    login,
    released,
    reload_with_estop_script_held,
    wait_released,
)
from e2e.test_phone_app import (  # noqa: F401 - pytest fixtures
    WAIT_MS,
    WITHOUT_SW,
    count_posts,
    open_with_estop_script_held,
    phone_hub,
    phone_page,
)
from playwright.sync_api import expect

DOES_NOT_RUN = {
    "syntax error": "function (",
    "throws": '"use strict"; throw new Error("estop.js broke");',
    "empty": "",
}
RECORD_STATUS = """
window.__bar = [];
new MutationObserver(() => {
  const status = document.getElementById("estop-status");
  if (status && __bar.at(-1) !== status.textContent) __bar.push(status.textContent);
}).observe(document, { childList: true, subtree: true, characterData: true });
"""
PAGE_NOT_LOADED = re.compile("^E-STOP FAILED: the page did not load, nothing was sent")
APP_NOT_LOADED = re.compile("^E-STOP FAILED: the (page|app) did not load, nothing was sent")


def answer(route, body):
    route.fulfill(status=200, content_type="text/javascript", body=body)


def expect_nothing_sent(page, wording=PAGE_NOT_LOADED):
    expect(page.locator("#estop-status")).to_contain_text(wording, timeout=WAIT_MS)
    expect(page.locator("#estop-bar")).to_have_attribute("data-outcome", "failed")


@pytest.mark.parametrize("tap_first", [True, False])
@pytest.mark.parametrize("fault", DOES_NOT_RUN)
def test_an_estop_script_that_loads_but_does_not_run_is_failed_never_ready(
    firmware_stack, browser_page, fault, tap_first
):
    page = browser_page
    login(page, firmware_stack)
    page.add_init_script(RECORD_STATUS)
    held = reload_with_estop_script_held(page, firmware_stack)
    sent = estop_requests(page)
    if tap_first:
        page.click("#estop", no_wait_after=True)
        expect(page.locator("#estop-status")).to_contain_text("not sent yet")
    answer(held[0], DOES_NOT_RUN[fault])
    expect_nothing_sent(page)
    page.click("#estop")
    expect_nothing_sent(page)
    assert "Ready" not in page.evaluate("window.__bar")
    assert sent == []
    assert released(firmware_stack) == []


def test_a_reload_recovers_from_an_estop_script_that_did_not_run(firmware_stack, browser_page):
    page = browser_page
    login(page, firmware_stack)
    held = reload_with_estop_script_held(page, firmware_stack)
    answer(held[0], DOES_NOT_RUN["throws"])
    expect_nothing_sent(page)
    page.unroute("**/dashboard/estop.js")
    page.reload()
    expect(page.locator("#estop-status")).to_have_text("Ready", timeout=LIVE_S)
    page.click("#estop")
    expect(page.locator("#estop-bar")).to_have_attribute(
        "data-outcome", "confirmed", timeout=WAIT_MS
    )
    wait_released(firmware_stack, 1)


@WITHOUT_SW
@pytest.mark.parametrize("tap_first", [True, False])
@pytest.mark.parametrize("fault", DOES_NOT_RUN)
def test_the_phone_bar_is_failed_when_the_estop_script_does_not_run(
    phone_hub,  # noqa: F811
    phone_page,  # noqa: F811
    fault,
    tap_first,
):
    held = open_with_estop_script_held(phone_page, phone_hub)
    sent = count_posts(phone_page)
    before = len(released(phone_hub.bots))
    if tap_first:
        phone_page.tap("#estop", no_wait_after=True)
        expect(phone_page.locator("#estop-status")).to_contain_text("not sent yet")
    answer(held[0], DOES_NOT_RUN[fault])
    expect_nothing_sent(phone_page, APP_NOT_LOADED)
    phone_page.tap("#estop")
    expect_nothing_sent(phone_page, APP_NOT_LOADED)
    assert sent == []
    assert len(released(phone_hub.bots)) == before
    expected_errors = 0 if fault == "empty" else 1
    assert len(phone_page.problems) == expected_errors, phone_page.problems
    phone_page.problems.clear()
