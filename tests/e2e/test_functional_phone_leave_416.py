import pytest
from e2e import test_phone_alerts as kit
from e2e.conftest import firmware_stack  # noqa: F401 - pytest fixture
from e2e.test_dashboard_controls import wait_for
from e2e.test_dashboard_estop import bot_state, released, wait_released
from e2e.test_phone_app import (  # noqa: F401 - pytest fixtures
    WITHOUT_SW,
    open_worker,
    phone_hub,
    phone_page,
)
from e2e.test_phone_push_leave import HANG, KEPT, REFUSED, leave, log_in_again, reason
from playwright.sync_api import expect

alerts = kit.alerts
phone = kit.phone

STUCK = "Alerts may not arrive: the browser is still turning alerts off"
OFF = "Alerts are off for this phone."


def refuse_fleet(page):
    page.route("**/api/fleet", lambda route: route.fulfill(status=401, json={}))


def open_refused_worker(page, alerts):
    refuse_fleet(page)
    page.goto(f"{alerts.url}/app/worker.html?worker=worker-1")
    expect(reason(page)).to_contain_text(REFUSED, timeout=kit.WAIT_MS)


@pytest.mark.parametrize("call", HANG)
def test_a_reload_recovers_while_the_old_call_is_still_hung(alerts, phone, call):
    kit.login(phone, alerts)
    kit.turn_on(phone, alerts)
    phone.evaluate(HANG[call])
    leave(phone, "refused")
    log_in_again(phone, alerts)
    expect(kit.status(phone)).to_contain_text(STUCK, timeout=kit.WAIT_MS)
    phone.reload()
    expect(kit.status(phone)).to_have_text("Alerts are on for this phone.", timeout=kit.WAIT_MS)
    assert alerts.subscribed()
    phone.tap("#alerts")
    expect(kit.status(phone)).to_have_text(OFF, timeout=kit.WAIT_MS)
    kit.turn_on(phone, alerts)


def test_a_slow_leave_that_ends_in_time_leaves_a_working_button(alerts, phone):
    kit.login(phone, alerts)
    kit.turn_on(phone, alerts)
    phone.evaluate(HANG["unsubscribe"])
    leave(phone, "forget")
    log_in_again(phone, alerts)
    phone.evaluate("window.release()")
    expect(kit.status(phone)).to_have_text(OFF, timeout=4000)
    kit.turn_on(phone, alerts)


def test_a_second_forget_and_login_during_the_hang_never_sticks_on_checking(alerts, phone):
    kit.login(phone, alerts)
    kit.turn_on(phone, alerts)
    phone.evaluate(HANG["getRegistration"])
    leave(phone, "forget")
    log_in_again(phone, alerts)
    leave(phone, "forget")
    log_in_again(phone, alerts)
    expect(kit.status(phone)).to_contain_text(STUCK, timeout=kit.WAIT_MS)
    phone.wait_for_timeout(5500)
    expect(kit.status(phone)).to_contain_text(STUCK)
    expect(phone.locator("#alerts")).to_be_enabled()


def test_a_hung_turn_off_also_blocks_a_new_subscription_until_it_ends(alerts, phone):
    kit.login(phone, alerts)
    kit.turn_on(phone, alerts)
    phone.evaluate(HANG["getRegistration"])
    phone.tap("#alerts")
    expect(kit.status(phone)).to_contain_text("Alerts may still be on:", timeout=kit.WAIT_MS)
    leave(phone, "forget")
    log_in_again(phone, alerts)
    expect(kit.status(phone)).to_contain_text(STUCK, timeout=kit.WAIT_MS)
    phone.evaluate("window.release()")
    phone.wait_for_function(f"{KEPT} === null")
    kit.turn_on(phone, alerts)
    phone.wait_for_timeout(500)
    assert phone.evaluate(KEPT) is not None


def test_going_back_from_a_refused_worker_page_asks_for_the_token_and_alerts_work(alerts, phone):
    kit.login(phone, alerts)
    kit.turn_on(phone, alerts)
    open_refused_worker(phone, alerts)
    expect(reason(phone)).to_contain_text("Alerts are now off", timeout=kit.WAIT_MS)
    assert phone.evaluate(KEPT) is None
    phone.unroute("**/api/fleet")
    phone.go_back()
    expect(phone.locator("#login")).to_be_visible(timeout=kit.WAIT_MS)
    phone.fill("#token", alerts.hub.token)
    phone.tap("#login button")
    expect(kit.status(phone)).to_have_text(OFF, timeout=kit.WAIT_MS)
    kit.turn_on(phone, alerts)


def test_a_refused_worker_page_logs_out_an_open_fleet_tab(alerts, phone):
    kit.login(phone, alerts)
    worker = phone.context.new_page()
    open_refused_worker(worker, alerts)
    expect(phone.locator("#login")).to_be_visible(timeout=kit.WAIT_MS)
    assert phone.evaluate("[localStorage.length, sessionStorage.length]") == [0, 0]


@pytest.mark.parametrize("code", [500, 403, 503])
def test_only_a_401_forgets_the_token_on_the_worker_page(alerts, phone, code):
    kit.login(phone, alerts)
    kit.turn_on(phone, alerts)
    phone.route("**/api/fleet", lambda route: route.fulfill(status=code, json={}))
    phone.goto(f"{alerts.url}/app/worker.html?worker=worker-1")
    expect(phone.locator("#hub-status")).to_contain_text(str(code), timeout=kit.WAIT_MS)
    assert phone.evaluate("localStorage.getItem('mlc.token')") == alerts.hub.token
    assert phone.evaluate(KEPT) is not None


@WITHOUT_SW
def test_an_estop_in_flight_when_the_token_is_refused_still_stops_the_bot(
    phone_hub,  # noqa: F811
    phone_page,  # noqa: F811
):
    open_worker(phone_page, phone_hub)
    before = len(released(phone_hub.bots))
    held = []
    phone_page.route("**/api/worker/command?*", lambda route: held.append(route))
    phone_page.tap("#estop")
    expect(phone_page.locator("#estop-bar")).to_have_attribute("data-outcome", "sending")
    refuse_fleet(phone_page)
    expect(reason(phone_page)).to_contain_text(REFUSED, timeout=kit.WAIT_MS)
    assert len(held) == 1
    held[0].continue_()
    bar = phone_page.locator("#estop-bar")
    expect(bar).to_have_attribute("data-outcome", "confirmed", timeout=kit.WAIT_MS)
    wait_released(phone_hub.bots, before + 1)
    wait_for(lambda: bot_state(phone_hub.bots) == "stopped", "the bot never stopped")
    phone_page.wait_for_timeout(3500)
    expect(bar).to_have_attribute("data-outcome", "confirmed")


@WITHOUT_SW
def test_an_estop_after_a_refusal_fails_loudly_and_works_after_a_new_login(
    phone_hub,  # noqa: F811
    phone_page,  # noqa: F811
):
    open_worker(phone_page, phone_hub)
    before = len(released(phone_hub.bots))
    refuse_fleet(phone_page)
    expect(reason(phone_page)).to_contain_text(REFUSED, timeout=kit.WAIT_MS)
    phone_page.tap("#estop")
    bar = phone_page.locator("#estop-bar")
    expect(bar).to_have_attribute("data-outcome", "failed", timeout=kit.WAIT_MS)
    expect(phone_page.locator("#estop-status")).to_contain_text("E-STOP FAILED (401)")
    assert len(released(phone_hub.bots)) == before
    phone_page.unroute("**/api/fleet")
    open_worker(phone_page, phone_hub)
    phone_page.tap("#estop")
    expect(bar).to_have_attribute("data-outcome", "confirmed", timeout=kit.WAIT_MS)
    wait_released(phone_hub.bots, before + 1)
