import base64

import pytest
from e2e import test_phone_alerts as kit
from e2e.conftest import firmware_stack  # noqa: F401 - pytest fixture
from e2e.test_dashboard_controls import wait_for
from e2e.test_dashboard_estop import bot_state, released, wait_released
from e2e.test_phone_app import (  # noqa: F401 - pytest fixtures
    MISS_STORAGE_EVENTS,
    SAVED,
    connect,
    open_worker,
    phone_hub,
    phone_page,
)
from e2e.test_phone_push_leave import COUNT_LEAVES, HANG, KEPT, OLD_KEY, leave, log_in_again
from playwright.sync_api import expect

alerts = kit.alerts
phone = kit.phone

ON = "Alerts are on for this phone."
OFF = "Alerts are off for this phone."
STUCK = "Alerts may not arrive: the browser is still turning alerts off"
OTHER_KEY = base64.urlsafe_b64encode(bytes([1] * 65)).decode()


def hang_a_turn_off(page, alerts):
    kit.login(page, alerts)
    kit.turn_on(page, alerts)
    page.evaluate(HANG["unsubscribe"])
    page.tap("#alerts")
    expect(kit.status(page)).to_contain_text("Alerts may still be on:", timeout=kit.WAIT_MS)


def test_a_late_turn_off_with_a_dead_hub_says_the_hub_was_not_told(alerts, phone):
    hang_a_turn_off(phone, alerts)
    alerts.hub.stop()
    phone.evaluate("window.release()")
    expect(kit.status(phone)).to_contain_text("This phone is off, but the hub", timeout=kit.WAIT_MS)
    expect(phone.locator("#alerts")).to_have_text("Turn alerts on")
    assert phone.evaluate(KEPT) is None


def test_a_second_tap_on_a_hung_turn_off_ends_off_and_the_hub_knows(alerts, phone):
    hang_a_turn_off(phone, alerts)
    phone.tap("#alerts")
    expect(phone.locator("#alerts")).to_be_disabled()
    phone.evaluate("window.release()")
    expect(kit.status(phone)).to_have_text(OFF, timeout=kit.WAIT_MS)
    wait_for(lambda: not alerts.subscribed(), "the hub still has the subscription")
    expect(phone.locator("#alerts")).to_be_enabled()
    kit.turn_on(phone, alerts)


def test_a_late_turn_off_after_a_new_login_tells_the_hub_but_not_the_new_status(alerts, phone):
    hang_a_turn_off(phone, alerts)
    leave(phone, "forget")
    log_in_again(phone, alerts)
    expect(kit.status(phone)).to_contain_text(STUCK, timeout=kit.WAIT_MS)
    assert alerts.subscribed()
    phone.evaluate("window.release()")
    wait_for(lambda: not alerts.subscribed(), "the hub still has the subscription")
    expect(kit.status(phone)).to_contain_text(STUCK)
    kit.turn_on(phone, alerts)


def test_a_key_change_that_hangs_while_turning_on_ends_with_the_new_key(alerts, phone):
    kit.login(phone, alerts)
    phone.evaluate("key => localStorage.setItem('fake-push', key)", OLD_KEY)
    phone.evaluate(HANG["unsubscribe"])
    phone.tap("#alerts")
    expect(kit.status(phone)).to_have_text(
        "Alerts are not on: the browser did not answer.", timeout=kit.WAIT_MS
    )
    phone.tap("#alerts")
    expect(kit.status(phone)).to_contain_text(
        "Alerts are not on: the browser is still turning alerts off", timeout=kit.WAIT_MS
    )
    phone.evaluate("window.release()")
    phone.wait_for_function(f"{KEPT} === null")
    kit.turn_on(phone, alerts)
    assert phone.evaluate(KEPT) not in (None, OLD_KEY)


@pytest.mark.parametrize("how", ["forget", "refused"])
def test_a_turn_on_from_before_a_logout_never_touches_the_next_login(alerts, phone, how):
    kit.login(phone, alerts)
    held = []
    phone.route("**/api/push/key", lambda route: route.continue_() if held else held.append(route))
    with phone.expect_request("**/api/push/key"):
        phone.tap("#alerts")
    if how == "forget":
        phone.tap("#forget")
    else:
        phone.route("**/api/fleet", lambda route: route.fulfill(status=401, json={}))
    expect(phone.locator("#login")).to_be_visible(timeout=kit.WAIT_MS)
    phone.unroute("**/api/fleet")
    phone.fill("#token", alerts.hub.token)
    phone.tap("#login button")
    expect(kit.status(phone)).to_have_text(OFF, timeout=kit.WAIT_MS)
    kit.turn_on(phone, alerts)
    subscribed = phone.evaluate(KEPT)
    phone.evaluate(COUNT_LEAVES)
    assert len(held) == 1
    with phone.expect_response("**/api/push/key"):
        held[0].fulfill(json={"key": OTHER_KEY})
    phone.wait_for_timeout(500)
    assert phone.evaluate("window.leaves") == 0
    assert phone.evaluate(KEPT) == subscribed
    expect(kit.status(phone)).to_have_text(ON)


def hold_first_fleet(page, phone_hub, old):  # noqa: F811
    connect(page, phone_hub)
    page.goto(f"{phone_hub.url}/app/manifest.webmanifest")
    page.evaluate("old => localStorage.setItem('mlc.token', old)", old)
    held, asked = [], []

    def hold_old(route):
        token = route.request.headers["authorization"].removeprefix("Bearer ")
        asked.append(token)
        if token == old and not held:
            held.append(route)
        else:
            route.continue_()

    page.route("**/api/fleet", hold_old)
    with page.expect_request("**/api/fleet"):
        page.goto(f"{phone_hub.url}/app/")
    other = page.context.new_page()
    other.goto(f"{phone_hub.url}/app/manifest.webmanifest")
    return held, asked, other


def test_a_newer_token_that_is_also_wrong_is_asked_once_and_forgotten(
    phone_hub,  # noqa: F811
    phone_page,  # noqa: F811
):
    old, newer = "x" * 43, "y" * 43
    held, asked, other = hold_first_fleet(phone_page, phone_hub, old)
    other.evaluate("token => localStorage.setItem('mlc.token', token)", newer)
    held[0].fulfill(status=401, json={})
    expect(phone_page.locator("#error")).to_contain_text(
        "refused this token (401)", timeout=kit.WAIT_MS
    )
    phone_page.wait_for_timeout(2500)
    assert asked == [old, newer]
    assert phone_page.evaluate("[localStorage.length, sessionStorage.length]") == [0, 0]


def test_a_late_401_after_another_tab_forgot_the_token_shows_the_login(
    phone_hub,  # noqa: F811
    phone_page,  # noqa: F811
):
    held, asked, other = hold_first_fleet(phone_page, phone_hub, "x" * 43)
    other.evaluate("localStorage.removeItem('mlc.token')")
    held[0].fulfill(status=401, json={})
    expect(phone_page.locator("#login")).to_be_visible(timeout=kit.WAIT_MS)
    phone_page.wait_for_timeout(2500)
    assert asked == ["x" * 43]
    assert phone_page.evaluate("[localStorage.length, sessionStorage.length]") == [0, 0]


def test_a_tab_that_missed_the_new_token_uses_it_for_estop_after_the_next_poll(
    phone_hub,  # noqa: F811
    phone_page,  # noqa: F811
):
    phone_page.add_init_script(MISS_STORAGE_EVENTS)
    open_worker(phone_page, phone_hub)
    phone_page.evaluate("sessionStorage.setItem('mlc.token', 'x'.repeat(43))")
    phone_page.wait_for_function(f"() => sessionStorage.getItem('mlc.token') === {SAVED}")
    before = len(released(phone_hub.bots))
    phone_page.tap("#estop")
    expect(phone_page.locator("#estop-bar")).to_have_attribute(
        "data-outcome", "confirmed", timeout=kit.WAIT_MS
    )
    wait_released(phone_hub.bots, before + 1)
    wait_for(lambda: bot_state(phone_hub.bots) == "stopped", "the bot never stopped")
    assert phone_page.evaluate(SAVED) == phone_hub.token
