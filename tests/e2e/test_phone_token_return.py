from urllib.parse import quote

from e2e.conftest import firmware_stack  # noqa: F401 - pytest fixture
from e2e.test_dashboard_controls import wait_for
from e2e.test_dashboard_estop import bot_state, released, wait_released
from e2e.test_phone_app import (  # noqa: F401 - pytest fixtures
    MISS_STORAGE_EVENTS,
    NAME,
    WAIT_MS,
    connect,
    open_worker,
    phone_hub,
    phone_page,
)
from playwright.sync_api import expect

OLD = "x" * 43
SESSION = "sessionStorage.getItem('mlc.token')"


def return_with_an_old_token_and_no_poll(page):
    held = []
    page.route("**/api/fleet", lambda route: held.append(route))
    with page.expect_request("**/api/fleet"):
        pass
    page.evaluate("old => sessionStorage.setItem('mlc.token', old)", OLD)
    page.wait_for_timeout(500)
    assert page.evaluate(SESSION) == OLD
    page.evaluate("document.dispatchEvent(new Event('visibilitychange'))")


def assert_the_bot_stops(phone_hub, before):  # noqa: F811
    wait_released(phone_hub.bots, before + 1)
    wait_for(lambda: bot_state(phone_hub.bots) == "stopped", "the bot never stopped")


def test_estop_right_after_the_page_returns_sends_the_saved_token(phone_hub, phone_page):  # noqa: F811
    phone_page.add_init_script(MISS_STORAGE_EVENTS)
    open_worker(phone_page, phone_hub)
    return_with_an_old_token_and_no_poll(phone_page)
    before = len(released(phone_hub.bots))
    phone_page.tap("#estop")
    expect(phone_page.locator("#estop-bar")).to_have_attribute(
        "data-outcome", "confirmed", timeout=WAIT_MS
    )
    assert_the_bot_stops(phone_hub, before)


def test_stop_all_right_after_the_page_returns_sends_the_saved_token(phone_hub, phone_page):  # noqa: F811
    phone_page.add_init_script(MISS_STORAGE_EVENTS)
    connect(phone_page, phone_hub)
    return_with_an_old_token_and_no_poll(phone_page)
    before = len(released(phone_hub.bots))
    with phone_page.expect_response(
        lambda r: r.url.endswith(f"?worker={quote(NAME, safe='')}")
    ) as reply:
        phone_page.tap("#stop-all")
    assert reply.value.status == 200
    assert_the_bot_stops(phone_hub, before)


def test_a_page_that_goes_away_keeps_its_token(phone_hub, phone_page):  # noqa: F811
    phone_page.add_init_script(MISS_STORAGE_EVENTS)
    connect(phone_page, phone_hub)
    phone_page.evaluate("Object.defineProperty(document, 'hidden', { get: () => true })")
    return_with_an_old_token_and_no_poll(phone_page)
    assert phone_page.evaluate(SESSION) == OLD
