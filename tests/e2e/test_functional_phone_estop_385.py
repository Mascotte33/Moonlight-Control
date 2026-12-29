import time

import pytest
from e2e.conftest import firmware_stack  # noqa: F401 - pytest fixture
from e2e.test_dashboard_controls import wait_for
from e2e.test_dashboard_estop import bot_state, released, wait_released
from e2e.test_phone_app import (  # noqa: F401 - pytest fixtures
    WAIT_MS,
    WITHOUT_SW,
    connect,
    connect_without_sw,
    count_posts,
    forget_relay_errors,
    open_with_estop_script_held,
    phone_hub,
    phone_page,
)
from playwright.sync_api import expect

WORKER = "app/worker.html?worker=bot%2Fa%20%26%20b"
RECORD_STATUS = """
window.__bar = [];
new MutationObserver(() => {
  const status = document.getElementById("estop-status");
  if (status && __bar.at(-1) !== status.textContent) __bar.push(status.textContent);
}).observe(document, { childList: true, subtree: true, characterData: true });
"""
NOT_LOADED = "the app did not load, nothing was sent"
BAD_REPLIES = {
    "404": {"status": 404, "body": "missing"},
    "500": {"status": 500, "body": "broken"},
    "syntax error": {"status": 200, "content_type": "text/javascript", "body": "function ("},
    "empty": {"status": 200, "content_type": "text/javascript", "body": ""},
}


@WITHOUT_SW
@pytest.mark.parametrize("reply", BAD_REPLIES)
def test_a_relay_that_answers_badly_is_never_ready_and_sends_nothing(
    phone_hub,  # noqa: F811
    phone_page,  # noqa: F811
    reply,
):
    connect_without_sw(phone_page, phone_hub)
    phone_page.route("**/app/relay.js", lambda route: route.fulfill(**BAD_REPLIES[reply]))
    sent = count_posts(phone_page)
    before = len(released(phone_hub.bots))
    phone_page.goto(f"{phone_hub.url}/{WORKER}")
    status = phone_page.locator("#estop-status")
    expect(status).to_contain_text(NOT_LOADED, timeout=WAIT_MS)
    phone_page.tap("#estop")
    expect(status).to_contain_text(NOT_LOADED)
    expect(phone_page.locator("#estop-bar")).to_have_attribute("data-outcome", "failed")
    assert sent == []
    assert len(released(phone_hub.bots)) == before
    if reply == "syntax error":
        phone_page.problems[:] = [p for p in phone_page.problems if "workerName" in p]
    forget_relay_errors(phone_page)


@WITHOUT_SW
@pytest.mark.parametrize("early", ["loaded", "missing"])
def test_a_tap_while_the_relay_is_slow_goes_through_the_relay_once(
    phone_hub,  # noqa: F811
    phone_page,  # noqa: F811
    early,
):
    connect_without_sw(phone_page, phone_hub)
    held = []
    phone_page.route("**/app/relay.js", lambda route: held.append(route))
    if early == "missing":
        phone_page.route("**/app/shared/early_estop.js", lambda route: route.abort())
    sent = count_posts(phone_page)
    before = len(released(phone_hub.bots))
    phone_page.goto(f"{phone_hub.url}/{WORKER}", wait_until="commit")
    expect(phone_page.locator("#estop")).to_be_visible(timeout=WAIT_MS)
    deadline = time.monotonic() + WAIT_MS / 1000
    while not held:
        assert time.monotonic() < deadline, "relay.js was never requested"
        phone_page.wait_for_timeout(50)
    expect(phone_page.locator("#estop-status")).to_have_text("Loading")
    for _ in range(3):
        phone_page.tap("#estop", no_wait_after=True)
    unsent = phone_page.locator("#estop-unsent")
    if early == "missing":
        expect(unsent).to_be_visible()
    else:
        expect(phone_page.locator("#estop-status")).to_contain_text("not sent yet")
        expect(unsent).to_be_hidden()
    assert sent == []
    held[0].continue_()
    expect(phone_page.locator("#estop-bar")).to_have_attribute(
        "data-outcome", "confirmed", timeout=WAIT_MS
    )
    phone_page.wait_for_load_state("load")
    expect(unsent).to_have_count(0)
    wait_released(phone_hub.bots, before + 1)
    assert len(sent) == 1
    assert "/api/worker/command?worker=" in sent[0]
    wait_for(lambda: bot_state(phone_hub.bots) == "stopped", "the bot never stopped")


@WITHOUT_SW
def test_a_tap_after_ready_is_sent_once_when_the_early_script_is_missing(
    phone_hub,  # noqa: F811
    phone_page,  # noqa: F811
):
    held = open_with_estop_script_held(phone_page, phone_hub, ["shared/early_estop.js"])
    held[0].continue_()
    expect(phone_page.locator("#estop-status")).to_have_text("Ready", timeout=WAIT_MS)
    sent = count_posts(phone_page)
    phone_page.tap("#estop")
    expect(phone_page.locator("#estop-bar")).to_have_attribute(
        "data-outcome", "confirmed", timeout=WAIT_MS
    )
    assert len(sent) == 1
    assert "/api/worker/command?worker=" in sent[0]


@WITHOUT_SW
def test_a_sent_early_tap_that_the_hub_cannot_take_says_failed_with_a_retry(
    phone_hub,  # noqa: F811
    phone_page,  # noqa: F811
):
    held = open_with_estop_script_held(phone_page, phone_hub, ["shared/early_estop.js"])
    phone_page.route("**/api/worker/command?*", lambda route: route.abort())
    phone_page.tap("#estop", no_wait_after=True)
    held[0].continue_()
    bar = phone_page.locator("#estop-bar")
    expect(bar).to_have_attribute("data-outcome", "failed", timeout=WAIT_MS)
    expect(phone_page.locator("#estop-retry")).to_be_visible()
    before = len(released(phone_hub.bots))
    phone_page.unroute("**/api/worker/command?*")
    phone_page.tap("#estop-retry")
    expect(bar).to_have_attribute("data-outcome", "confirmed", timeout=WAIT_MS)
    wait_released(phone_hub.bots, before + 1)


def test_the_installed_app_serves_every_estop_script_from_its_cache(
    phone_hub,  # noqa: F811
    phone_page,  # noqa: F811
):
    connect(phone_page, phone_hub)
    phone_page.evaluate("navigator.serviceWorker.ready.then(() => true)")
    phone_page.wait_for_function("navigator.serviceWorker.controller !== null", timeout=WAIT_MS)
    blocked = []
    for name in ("shared/early_estop.js", "relay.js", "shared/estop.js"):
        phone_page.context.route(
            f"**/app/{name}", lambda route: (blocked.append(route.request.url), route.abort())
        )
    before = len(released(phone_hub.bots))
    phone_page.goto(f"{phone_hub.url}/{WORKER}")
    expect(phone_page.locator("#estop-status")).to_have_text("Ready", timeout=WAIT_MS)
    assert len(blocked) >= 3
    phone_page.tap("#estop")
    expect(phone_page.locator("#estop-bar")).to_have_attribute(
        "data-outcome", "confirmed", timeout=WAIT_MS
    )
    wait_released(phone_hub.bots, before + 1)


@WITHOUT_SW
@pytest.mark.parametrize("missing", [[], ["shared/early_estop.js"]])
def test_the_bar_turns_ready_only_once_estop_js_ran_in_the_whole_load(
    phone_hub,  # noqa: F811
    phone_page,  # noqa: F811
    missing,
):
    phone_page.add_init_script(RECORD_STATUS)
    held = open_with_estop_script_held(phone_page, phone_hub, missing)
    expect(phone_page.locator("#estop-status")).to_have_text("Loading")
    assert phone_page.evaluate("window.__bar") == ["Loading"]
    held[0].continue_()
    phone_page.wait_for_load_state("load")
    expect(phone_page.locator("#estop-status")).to_have_text("Ready", timeout=WAIT_MS)
    assert phone_page.evaluate("window.__bar") == ["Loading", "Ready"]


@WITHOUT_SW
def test_a_missing_relay_is_reported_before_estop_js_runs_and_stays_failed(
    phone_hub,  # noqa: F811
    phone_page,  # noqa: F811
):
    held = open_with_estop_script_held(phone_page, phone_hub, ["relay.js"])
    sent = count_posts(phone_page)
    before = len(released(phone_hub.bots))
    status = phone_page.locator("#estop-status")
    expect(status).to_contain_text("did not load, nothing was sent", timeout=WAIT_MS)
    phone_page.tap("#estop", no_wait_after=True)
    expect(status).to_contain_text("did not load, nothing was sent")
    expect(phone_page.locator("#estop-unsent")).to_be_hidden()
    held[0].continue_()
    phone_page.wait_for_load_state("load")
    expect(phone_page.locator("#estop-unsent")).to_have_count(0)
    expect(status).to_contain_text(NOT_LOADED)
    expect(phone_page.locator("#estop-bar")).to_have_attribute("data-outcome", "failed")
    assert sent == []
    assert len(released(phone_hub.bots)) == before
    forget_relay_errors(phone_page)


@WITHOUT_SW
@pytest.mark.parametrize("missing", [[], ["shared/early_estop.js"]])
@pytest.mark.parametrize("key", ["Enter", "Space"])
def test_an_early_key_press_on_the_phone_page_is_sent_once(
    phone_hub,  # noqa: F811
    phone_page,  # noqa: F811
    missing,
    key,
):
    held = open_with_estop_script_held(phone_page, phone_hub, missing)
    sent = count_posts(phone_page)
    before = len(released(phone_hub.bots))
    phone_page.locator("#estop").press(key, no_wait_after=True)
    if missing:
        expect(phone_page.locator("#estop-unsent")).to_be_visible()
    else:
        expect(phone_page.locator("#estop-status")).to_contain_text("not sent yet")
    assert sent == []
    held[0].continue_()
    expect(phone_page.locator("#estop-bar")).to_have_attribute(
        "data-outcome", "confirmed", timeout=WAIT_MS
    )
    wait_released(phone_hub.bots, before + 1)
    assert len(sent) == 1


@pytest.mark.parametrize("missing", ["relay.js", "shared/early_estop.js"])
def test_a_script_the_service_worker_cannot_get_leaves_a_truthful_bar(
    phone_hub,  # noqa: F811
    phone_page,  # noqa: F811
    missing,
):
    connect(phone_page, phone_hub)
    phone_page.evaluate("navigator.serviceWorker.ready.then(() => true)")
    phone_page.wait_for_function("navigator.serviceWorker.controller !== null", timeout=WAIT_MS)
    aborted = []
    phone_page.context.route(
        f"**/app/{missing}", lambda route: (aborted.append(route.request.url), route.abort())
    )
    assert phone_page.evaluate(
        "(path) => caches.open('mlc-phone-shell').then((cache) => cache.delete(path))",
        f"/app/{missing}",
    )
    sent = count_posts(phone_page)
    before = len(released(phone_hub.bots))
    phone_page.goto(f"{phone_hub.url}/{WORKER}")
    assert phone_page.evaluate("navigator.serviceWorker.controller !== null")
    assert aborted
    status = phone_page.locator("#estop-status")
    bar = phone_page.locator("#estop-bar")
    if missing == "relay.js":
        expect(status).to_contain_text(NOT_LOADED, timeout=WAIT_MS)
        phone_page.tap("#estop")
        expect(status).to_contain_text(NOT_LOADED)
        expect(bar).to_have_attribute("data-outcome", "failed")
        assert sent == []
        assert len(released(phone_hub.bots)) == before
        forget_relay_errors(phone_page)
    else:
        expect(status).to_have_text("Ready", timeout=WAIT_MS)
        phone_page.tap("#estop")
        expect(bar).to_have_attribute("data-outcome", "confirmed", timeout=WAIT_MS)
        wait_released(phone_hub.bots, before + 1)
        assert len(sent) == 1
