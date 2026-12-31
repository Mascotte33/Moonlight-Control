import pytest
from e2e import test_phone_alerts as kit
from e2e.conftest import firmware_stack  # noqa: F401 - pytest fixture
from e2e.test_dashboard_controls import wait_for
from e2e.test_dashboard_estop import bot_state, released, wait_released
from e2e.test_phone_app import (  # noqa: F401 - pytest fixtures
    MISS_STORAGE_EVENTS,
    open_worker,
    phone_hub,
    phone_page,
)
from e2e.test_phone_push_leave import COUNT_LEAVES, OLD_KEY
from e2e.test_phone_push_turn import (
    HOLD_SUBSCRIBE,
    KEPT,
    OFF,
    ON,
    end_the_turn,
    log_in,
    tap_on_and_hold_the_browser,
)
from playwright.sync_api import expect

alerts = kit.alerts
phone = kit.phone

RETURN = "document.dispatchEvent(new Event('visibilitychange'))"
SESSION = "sessionStorage.getItem('mlc.token')"
RECORD_STATUS = """() => {
    const node = document.getElementById("alerts-status");
    window.said = [];
    new MutationObserver(() => window.said.push(node.textContent))
        .observe(node, { childList: true, characterData: true, subtree: true });
}"""


def hold_hub_subscribe(page):
    held = []
    page.route(
        "**/api/push/subscribe",
        lambda route: route.continue_() if held else held.append(route),
    )
    return held


def assert_dropped(page):
    page.wait_for_function(f"() => {KEPT} === null && window.leaves > 0")
    page.wait_for_timeout(500)
    assert page.evaluate(KEPT) is None
    assert ON not in page.evaluate("window.said")


@pytest.mark.parametrize("how", ["forget", "refused"])
def test_a_real_hub_that_accepts_late_never_turns_alerts_on(alerts, phone, how):
    kit.login(phone, alerts)
    held = hold_hub_subscribe(phone)
    phone.evaluate(COUNT_LEAVES)
    phone.evaluate(RECORD_STATUS)
    with phone.expect_request("**/api/push/subscribe"):
        phone.tap("#alerts")
    end_the_turn(phone, how)
    with phone.expect_response("**/api/push/subscribe") as reply:
        held[0].continue_()
    assert reply.value.status == 201
    assert_dropped(phone)


def test_a_reload_check_still_running_when_the_token_is_forgotten_leaves_no_alerts(alerts, phone):
    kit.login(phone, alerts)
    kit.turn_on(phone, alerts)
    held = hold_hub_subscribe(phone)
    with phone.expect_request("**/api/push/subscribe"):
        phone.reload()
    phone.evaluate(COUNT_LEAVES)
    phone.evaluate(RECORD_STATUS)
    end_the_turn(phone, "forget")
    with phone.expect_response("**/api/push/subscribe"):
        held[0].fulfill(status=204, body="")
    assert_dropped(phone)


@pytest.mark.parametrize("how", ["forget", "refused"])
def test_a_key_change_that_subscribes_after_the_token_is_gone_is_dropped(alerts, phone, how):
    kit.login(phone, alerts)
    kit.turn_on(phone, alerts)
    phone.evaluate("key => localStorage.setItem('fake-push', key)", OLD_KEY)
    phone.add_init_script(f"({HOLD_SUBSCRIBE})()")
    phone.reload()
    phone.wait_for_function("() => window.asked === 1")
    assert phone.evaluate(KEPT) is None
    end_the_turn(phone, how)
    phone.evaluate(COUNT_LEAVES)
    phone.evaluate(RECORD_STATUS)
    phone.evaluate("window.release()")
    assert_dropped(phone)


@pytest.mark.parametrize("answer", [204, 500])
def test_a_late_hub_answer_never_removes_the_alerts_of_a_new_login(alerts, phone, answer):
    kit.login(phone, alerts)
    held = hold_hub_subscribe(phone)
    with phone.expect_request("**/api/push/subscribe"):
        phone.tap("#alerts")
    end_the_turn(phone, "forget")
    log_in(phone, alerts)
    expect(kit.status(phone)).to_have_text("Checking alerts.")
    held[0].fulfill(status=answer, body="" if answer == 204 else "{}")
    expect(kit.status(phone)).to_have_text(OFF, timeout=kit.WAIT_MS)
    kit.turn_on(phone, alerts)
    phone.wait_for_timeout(500)
    assert phone.evaluate(KEPT) is not None
    expect(kit.status(phone)).to_have_text(ON)


def test_a_failed_subscribe_in_its_own_turn_says_why_and_can_be_retried(alerts, phone):
    kit.login(phone, alerts)
    tap_on_and_hold_the_browser(phone)
    phone.evaluate("window.fail(new Error('no push service'))")
    expect(kit.status(phone)).to_have_text(
        "Alerts are not on: no push service.", timeout=kit.WAIT_MS
    )
    expect(phone.locator("#alerts")).to_be_enabled()
    kit.turn_on(phone, alerts)


def hold_polls(page):
    page.route("**/api/fleet", lambda route: None)
    with page.expect_request("**/api/fleet"):
        pass


def test_a_worker_page_that_returns_after_a_forget_elsewhere_drops_the_token(
    phone_hub,  # noqa: F811
    phone_page,  # noqa: F811
):
    phone_page.add_init_script(MISS_STORAGE_EVENTS)
    open_worker(phone_page, phone_hub)
    hold_polls(phone_page)
    phone_page.evaluate("localStorage.removeItem('mlc.token')")
    assert phone_page.evaluate(SESSION) == phone_hub.token
    phone_page.evaluate(RETURN)
    assert phone_page.evaluate(SESSION) is None


def test_a_return_with_the_same_token_keeps_estop_working(phone_hub, phone_page):  # noqa: F811
    open_worker(phone_page, phone_hub)
    hold_polls(phone_page)
    for _ in range(3):
        phone_page.evaluate(RETURN)
    assert phone_page.evaluate(SESSION) == phone_hub.token
    before = len(released(phone_hub.bots))
    phone_page.tap("#estop")
    expect(phone_page.locator("#estop-bar")).to_have_attribute(
        "data-outcome", "confirmed", timeout=kit.WAIT_MS
    )
    wait_released(phone_hub.bots, before + 1)
    wait_for(lambda: bot_state(phone_hub.bots) == "stopped", "the bot never stopped")
