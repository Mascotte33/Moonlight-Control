import base64
import json

import pytest
from e2e import test_phone_alerts as kit
from playwright.sync_api import expect

alerts = kit.alerts
phone = kit.phone

HANG = {
    "getRegistration": """() => {
        const real = navigator.serviceWorker.getRegistration.bind(navigator.serviceWorker);
        const gate = new Promise((resolve) => { window.release = resolve; });
        navigator.serviceWorker.getRegistration = () => gate.then(() => real());
    }""",
    "getSubscription": """() => {
        const real = PushManager.prototype.getSubscription;
        const gate = new Promise((resolve) => { window.release = resolve; });
        PushManager.prototype.getSubscription = function () {
            return gate.then(() => real.call(this));
        };
    }""",
    "unsubscribe": """() => {
        const real = PushManager.prototype.getSubscription;
        const gate = new Promise((resolve) => { window.release = resolve; });
        PushManager.prototype.getSubscription = async function () {
            const found = await real.call(this);
            if (!found) return found;
            const leave = found.unsubscribe;
            return Object.assign(found, { unsubscribe: () => gate.then(leave) });
        };
    }""",
}
REFUSED = "the hub refused the token (401), go back to the fleet and enter it again"
OLD_KEY = json.dumps([1] * 65)
COUNT_LEAVES = """() => {
    const real = Storage.prototype.removeItem;
    window.leaves = 0;
    Storage.prototype.removeItem = function (key) {
        if (key === "fake-push") window.leaves += 1;
        return real.call(this, key);
    };
}"""
KEPT = "localStorage.getItem('fake-push')"


def leave(page, how):
    if how == "forget":
        page.tap("#forget")
    else:
        page.route("**/api/fleet", lambda route: route.fulfill(status=401, json={}))
    expect(page.locator("#error")).to_contain_text(
        "Alerts may still arrive on this phone.", timeout=kit.WAIT_MS
    )
    page.unroute("**/api/fleet")


def log_in_again(page, alerts):
    page.fill("#token", alerts.hub.token)
    page.tap("#login button")
    expect(kit.status(page)).to_have_text("Checking alerts.")
    expect(page.locator("#alerts")).to_be_disabled()


@pytest.mark.parametrize("how", ["forget", "refused"])
@pytest.mark.parametrize("call", HANG)
def test_a_hung_browser_call_does_not_freeze_the_next_login(alerts, phone, call, how):
    kit.login(phone, alerts)
    kit.turn_on(phone, alerts)
    phone.evaluate(HANG[call])
    leave(phone, how)
    log_in_again(phone, alerts)
    expect(kit.status(phone)).to_contain_text(
        "Alerts may not arrive: the browser is still turning alerts off", timeout=kit.WAIT_MS
    )
    expect(phone.locator("#alerts")).to_be_enabled()


@pytest.mark.parametrize("call", HANG)
def test_a_late_unsubscribe_never_removes_a_new_subscription(alerts, phone, call):
    kit.login(phone, alerts)
    kit.turn_on(phone, alerts)
    phone.evaluate(HANG[call])
    leave(phone, "refused")
    log_in_again(phone, alerts)
    expect(phone.locator("#alerts")).to_be_enabled(timeout=kit.WAIT_MS)
    phone.tap("#alerts")
    expect(kit.status(phone)).to_contain_text("Alerts are not on:", timeout=kit.WAIT_MS)
    phone.evaluate("window.release()")
    phone.wait_for_function(f"{KEPT} === null")
    kit.turn_on(phone, alerts)
    assert phone.evaluate(KEPT) is not None


def test_a_hang_after_the_leave_is_done_does_not_freeze_the_check(alerts, phone):
    kit.login(phone, alerts)
    phone.tap("#forget")
    expect(phone.locator("#login")).to_be_visible(timeout=kit.WAIT_MS)
    phone.evaluate(HANG["getSubscription"])
    log_in_again(phone, alerts)
    expect(kit.status(phone)).to_have_text(
        "Alerts may not arrive: the browser did not answer.", timeout=kit.WAIT_MS
    )
    expect(phone.locator("#alerts")).to_be_enabled()


def test_a_hung_turn_off_gives_the_button_back(alerts, phone):
    kit.login(phone, alerts)
    kit.turn_on(phone, alerts)
    phone.evaluate(HANG["unsubscribe"])
    phone.tap("#alerts")
    expect(kit.status(phone)).to_have_text(
        "Alerts may still be on: the browser did not answer.", timeout=kit.WAIT_MS
    )
    expect(phone.locator("#alerts")).to_have_text("Turn alerts off")
    expect(phone.locator("#alerts")).to_be_enabled()


def test_a_turn_off_that_ends_late_still_tells_the_hub(alerts, phone):
    kit.login(phone, alerts)
    kit.turn_on(phone, alerts)
    phone.evaluate(HANG["unsubscribe"])
    phone.tap("#alerts")
    expect(kit.status(phone)).to_contain_text("Alerts may still be on:", timeout=kit.WAIT_MS)
    assert alerts.subscribed()
    with phone.expect_response("**/api/push/unsubscribe") as reply:
        phone.evaluate("window.release()")
    assert reply.value.status == 204
    expect(kit.status(phone)).to_have_text("Alerts are off for this phone.")
    expect(phone.locator("#alerts")).to_have_text("Turn alerts on")
    assert not alerts.subscribed()


def test_a_hung_key_change_blocks_a_new_subscription_until_it_ends(alerts, phone):
    kit.login(phone, alerts)
    kit.turn_on(phone, alerts)
    phone.evaluate(f"localStorage.setItem('fake-push', '{OLD_KEY}')")
    phone.add_init_script(f"({HANG['unsubscribe']})()")
    phone.reload()
    expect(kit.status(phone)).to_have_text(
        "Alerts may not arrive: the browser did not answer.", timeout=kit.WAIT_MS
    )
    phone.tap("#alerts")
    expect(kit.status(phone)).to_contain_text(
        "Alerts are not on: the browser is still turning alerts off", timeout=kit.WAIT_MS
    )
    assert phone.evaluate(KEPT) == OLD_KEY
    phone.evaluate("window.release()")
    phone.wait_for_function(f"{KEPT} === null")
    kit.turn_on(phone, alerts)
    assert phone.evaluate(KEPT) not in (None, OLD_KEY)


def test_a_key_check_from_before_forget_never_removes_a_new_subscription(alerts, phone):
    kit.login(phone, alerts)
    kit.turn_on(phone, alerts)
    held = []
    phone.route("**/api/push/key", lambda route: held.append(route), times=1)
    with phone.expect_request("**/api/push/key"):
        phone.reload()
    phone.tap("#forget")
    expect(phone.locator("#login")).to_be_visible(timeout=kit.WAIT_MS)
    phone.fill("#token", alerts.hub.token)
    phone.tap("#login button")
    expect(kit.status(phone)).to_have_text("Alerts are off for this phone.", timeout=kit.WAIT_MS)
    kit.turn_on(phone, alerts)
    subscribed = phone.evaluate(KEPT)
    phone.evaluate(COUNT_LEAVES)
    with phone.expect_response("**/api/push/key"):
        held[0].fulfill(json={"key": base64.urlsafe_b64encode(bytes([1] * 65)).decode()})
    phone.wait_for_timeout(500)
    assert phone.evaluate("window.leaves") == 0
    assert phone.evaluate(KEPT) == subscribed
    expect(kit.status(phone)).to_have_text("Alerts are on for this phone.")


def open_worker_with_a_refused_token(page, alerts):
    page.evaluate("localStorage.setItem('mlc.token', 'x'.repeat(43))")
    page.goto(f"{alerts.url}/app/worker.html?worker=worker-1")


def reason(page):
    return page.locator('#card [data-field="reason"]')


def test_a_refused_token_on_the_worker_page_is_forgotten_and_turns_alerts_off(alerts, phone):
    kit.login(phone, alerts)
    kit.turn_on(phone, alerts)
    open_worker_with_a_refused_token(phone, alerts)
    expect(reason(phone)).to_have_text(
        f"{REFUSED}. Alerts are now off for this phone.", timeout=kit.WAIT_MS
    )
    assert phone.evaluate("[localStorage.length, sessionStorage.length]") == [0, 0]
    assert "/app/worker.html" in phone.url
    expect(phone.locator("#estop")).to_be_enabled()
    assert phone.evaluate("document.documentElement.scrollWidth") <= 375


def test_a_refused_worker_page_without_alerts_speaks_only_of_the_token(alerts, phone):
    kit.login(phone, alerts)
    open_worker_with_a_refused_token(phone, alerts)
    expect(reason(phone)).to_have_text(REFUSED, timeout=kit.WAIT_MS)
    phone.wait_for_timeout(3500)
    expect(reason(phone)).to_have_text(REFUSED)
    assert phone.evaluate("localStorage.length") == 0


def test_a_hang_on_the_refused_worker_page_warns_and_still_drops_the_token(alerts, phone):
    kit.login(phone, alerts)
    kit.turn_on(phone, alerts)
    phone.context.add_init_script(f"({HANG['unsubscribe']})()")
    open_worker_with_a_refused_token(phone, alerts)
    expect(reason(phone)).to_contain_text(
        "Alerts may still arrive on this phone.", timeout=kit.WAIT_MS
    )
    assert phone.evaluate("localStorage.getItem('mlc.token')") is None
    assert phone.evaluate(KEPT) is not None


def test_an_estop_result_stays_after_a_refused_worker_page_turns_alerts_off(alerts, phone):
    kit.login(phone, alerts)
    kit.turn_on(phone, alerts)
    phone.context.add_init_script(f"({HANG['unsubscribe']})()")
    open_worker_with_a_refused_token(phone, alerts)
    expect(reason(phone)).to_contain_text(REFUSED, timeout=kit.WAIT_MS)
    phone.tap("#estop")
    result = phone.locator("#estop-status")
    expect(result).to_contain_text("E-STOP FAILED (401)", timeout=kit.WAIT_MS)
    assert phone.evaluate(KEPT) is not None
    phone.evaluate("window.release()")
    phone.wait_for_function(f"{KEPT} === null")
    expect(reason(phone)).to_contain_text(f"{REFUSED}. Alerts", timeout=kit.WAIT_MS)
    expect(result).to_contain_text("E-STOP FAILED (401)")
    expect(result).to_be_visible()
    expect(phone.locator("#estop-bar")).to_have_attribute("data-outcome", "failed")
