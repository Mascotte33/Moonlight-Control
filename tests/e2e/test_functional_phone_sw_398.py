import signal

import pytest
from e2e.test_dashboard_controls import bot_state, wait_for
from e2e.test_dashboard_estop import released, wait_released
from e2e.test_phone_app import (  # noqa: F401 - pytest fixtures
    WAIT_MS,
    WITHOUT_SW,
    connect,
    open_with_estop_script_held,
    open_worker,
    phone_hub,
    phone_page,
)
from playwright.sync_api import expect

WORKER_PAGE = "/app/worker.html?worker=bot%2Fa%20%26%20b"
READY = "navigator.serviceWorker.ready.then(() => null)"
CONTROLLED = "navigator.serviceWorker.controller !== null"
DROP_SCRIPT = "caches.open('mlc-phone-shell').then((c) => c.delete('/app/shared/estop.js'))"


def estop_is(page, outcome):
    expect(page.locator("#estop-bar")).to_have_attribute("data-outcome", outcome, timeout=WAIT_MS)


def test_the_service_worker_hides_the_estop_script_from_page_route(phone_hub, phone_page):  # noqa: F811
    aborted = []
    phone_page.route("**/sw.js", lambda route: (aborted.append(route), route.abort()))
    connect(phone_page, phone_hub)
    phone_page.evaluate(READY)
    held = []
    phone_page.route("**/shared/estop.js", lambda route: held.append(route))
    phone_page.goto(f"{phone_hub.url}{WORKER_PAGE}")
    assert phone_page.evaluate(CONTROLLED)
    expect(phone_page.locator("#estop-status")).to_have_text("Ready", timeout=WAIT_MS)
    assert aborted == []
    assert held == []
    before = len(released(phone_hub.bots))
    phone_page.tap("#estop")
    estop_is(phone_page, "confirmed")
    wait_released(phone_hub.bots, before + 1)


def test_the_held_script_helper_refuses_a_page_with_a_service_worker(phone_hub, phone_page):  # noqa: F811
    connect(phone_page, phone_hub)
    phone_page.evaluate(READY)
    phone_page.evaluate("localStorage.clear()")
    with pytest.raises(AssertionError, match="a service worker can fetch scripts"):
        open_with_estop_script_held(phone_page, phone_hub)


@WITHOUT_SW
def test_the_held_script_helper_always_sees_the_request_when_blocked(phone_hub, phone_page):  # noqa: F811
    held = open_with_estop_script_held(phone_page, phone_hub)
    assert [route.request.url for route in held] == [f"{phone_hub.url}/app/shared/estop.js"]
    assert not phone_page.evaluate(CONTROLLED)
    held[0].continue_()
    expect(phone_page.locator("#estop-status")).to_have_text("Ready", timeout=WAIT_MS)


@pytest.mark.parametrize("hub_returns", [True, False])
def test_an_early_tap_behind_the_service_worker_is_sent_once_or_failed(
    phone_hub,  # noqa: F811
    phone_page,  # noqa: F811
    hub_returns,
):
    stack = phone_hub.bots
    open_worker(phone_page, phone_hub)
    phone_page.evaluate(READY)
    phone_page.reload()
    assert phone_page.evaluate(CONTROLLED)
    assert phone_page.evaluate(DROP_SCRIPT)
    session = phone_page.context.new_cdp_session(phone_page)
    session.send("Network.enable")
    session.send("Network.setCacheDisabled", {"cacheDisabled": True})
    sent = []
    phone_page.on("request", lambda r: sent.append(r.url) if r.method == "POST" else None)
    before = len(released(stack))
    phone_hub.hub.send_signal(signal.SIGSTOP)
    try:
        phone_page.reload(wait_until="commit")
        expect(phone_page.locator("#estop-status")).to_have_text("Loading", timeout=WAIT_MS)
        phone_page.tap("#estop", no_wait_after=True)
        expect(phone_page.locator("#estop-status")).to_contain_text("not sent yet")
        assert sent == []
        assert len(released(stack)) == before
        if not hub_returns:
            phone_hub.hub.kill()
            phone_hub.hub.wait()
    finally:
        phone_hub.hub.send_signal(signal.SIGCONT)
    if hub_returns:
        estop_is(phone_page, "confirmed")
        wait_released(stack, before + 1)
        wait_for(lambda: bot_state(stack) == "stopped", "bot never reached stopped")
        assert len(sent) == 1
    else:
        estop_is(phone_page, "failed")
        expect(phone_page.locator("#estop-status")).to_contain_text("nothing was sent")
        assert sent == []
        assert len(released(stack)) == before
        assert bot_state(stack) == "running"
