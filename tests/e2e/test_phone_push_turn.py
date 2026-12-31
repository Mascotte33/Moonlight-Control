import pytest
from e2e import test_phone_alerts as kit
from playwright.sync_api import expect

alerts = kit.alerts
phone = kit.phone

KEPT = "localStorage.getItem('fake-push')"
OFF = "Alerts are off for this phone."
ON = "Alerts are on for this phone."
HOLD_SUBSCRIBE = """() => {
    const real = PushManager.prototype.subscribe;
    const gate = new Promise((resolve, reject) => {
        window.release = resolve;
        window.fail = reject;
    });
    window.asked = 0;
    PushManager.prototype.subscribe = async function (options) {
        window.asked += 1;
        if (window.asked === 1) await gate;
        return real.call(this, options);
    };
}"""


def end_the_turn(page, how):
    if how == "forget":
        page.tap("#forget")
    else:
        page.route("**/api/fleet", lambda route: route.fulfill(status=401, json={}))
    expect(page.locator("#login")).to_be_visible(timeout=kit.WAIT_MS)
    if how == "refused":
        page.unroute("**/api/fleet")


def tap_on_and_hold_the_browser(page):
    page.evaluate(HOLD_SUBSCRIBE)
    page.tap("#alerts")
    page.wait_for_function("() => window.asked === 1")


def log_in(page, alerts):
    page.fill("#token", alerts.hub.token)
    page.tap("#login button")


@pytest.mark.parametrize("how", ["forget", "refused"])
def test_a_subscription_made_after_the_token_is_gone_is_dropped(alerts, phone, how):
    kit.login(phone, alerts)
    told = []
    phone.on("request", lambda r: told.append(r.url) if "/push/subscribe" in r.url else None)
    tap_on_and_hold_the_browser(phone)
    end_the_turn(phone, how)
    phone.evaluate(f"""() => {{
        const real = Storage.prototype.removeItem;
        Storage.prototype.removeItem = function (key) {{
            if (key === "fake-push" && {KEPT} !== null) window.dropped = true;
            return real.call(this, key);
        }};
        window.release();
    }}""")
    phone.wait_for_function("() => window.dropped === true")
    assert phone.evaluate(KEPT) is None
    expect(kit.status(phone)).not_to_have_text(ON)
    assert told == []
    assert not alerts.subscribed()


@pytest.mark.parametrize("answer", [204, 401, 500])
def test_a_hub_answer_after_forget_never_says_alerts_are_on(alerts, phone, answer):
    kit.login(phone, alerts)
    held = []
    phone.route("**/api/push/subscribe", lambda route: held.append(route))
    with phone.expect_request("**/api/push/subscribe"):
        phone.tap("#alerts")
    end_the_turn(phone, "forget")
    before = kit.status(phone).text_content()
    with phone.expect_response("**/api/push/subscribe"):
        held[0].fulfill(status=answer, body="" if answer == 204 else "{}")
    phone.wait_for_timeout(500)
    assert kit.status(phone).text_content() == before
    assert phone.evaluate(KEPT) is None


def test_a_browser_that_refuses_after_a_new_login_does_not_change_its_status(alerts, phone):
    kit.login(phone, alerts)
    tap_on_and_hold_the_browser(phone)
    end_the_turn(phone, "forget")
    log_in(phone, alerts)
    expect(kit.status(phone)).to_have_text("Checking alerts.")
    phone.evaluate("window.fail(new Error('too late'))")
    expect(kit.status(phone)).to_have_text(OFF, timeout=kit.WAIT_MS)
    phone.wait_for_timeout(500)
    expect(kit.status(phone)).to_have_text(OFF)


def test_a_late_subscription_never_removes_the_one_of_a_new_login(alerts, phone):
    kit.login(phone, alerts)
    tap_on_and_hold_the_browser(phone)
    end_the_turn(phone, "forget")
    log_in(phone, alerts)
    expect(kit.status(phone)).to_contain_text(
        "the browser is still turning alerts off", timeout=kit.WAIT_MS
    )
    phone.tap("#alerts")
    expect(kit.status(phone)).to_contain_text("Alerts are not on:", timeout=kit.WAIT_MS)
    assert phone.evaluate("window.asked") == 1
    phone.evaluate("window.release()")
    kit.turn_on(phone, alerts)
    phone.wait_for_timeout(500)
    assert phone.evaluate("window.asked") == 2
    assert phone.evaluate(KEPT) is not None
    expect(kit.status(phone)).to_have_text(ON)
