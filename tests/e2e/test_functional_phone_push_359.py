import json

import pytest
from e2e import test_phone_alerts as kit
from playwright.sync_api import expect

alerts = kit.alerts
phone = kit.phone

HANGING_UNSUBSCRIBE = """() => {
    const real = PushManager.prototype.getSubscription;
    PushManager.prototype.getSubscription = async function () {
        const found = await real.call(this);
        return found && Object.assign(found, { unsubscribe: () => new Promise(() => {}) });
    };
}"""


def endpoints(alerts):
    return [item["endpoint"] for item in json.loads(alerts.stored.read_text())]


def refuse_token(page):
    page.route("**/api/fleet", lambda route: route.fulfill(status=401, json={}))
    expect(page.locator("#login")).to_be_visible(timeout=kit.WAIT_MS)


def test_a_new_vapid_key_drops_the_phone_until_its_app_opens_again(alerts, phone):
    browser = alerts.push.subscription("browser")["endpoint"]
    kit.login(phone, alerts)
    kit.turn_on(phone, alerts)
    old_key = phone.evaluate("localStorage.getItem('fake-push')")
    phone.goto("about:blank")
    alerts.hub.stop()
    alerts.hub.start(alerts.push.subscription("other"))
    alerts.secret = (alerts.stored.parent / kit.ALERT_SECRET).read_text()
    assert browser not in endpoints(alerts)

    before = len(alerts.push.messages)
    alerts.tell()
    assert len(alerts.push.messages) == before + 1

    phone.goto(f"{alerts.url}/app/")
    expect(kit.status(phone)).to_have_text("Alerts are on for this phone.", timeout=kit.WAIT_MS)
    assert browser in endpoints(alerts)
    assert phone.evaluate("localStorage.getItem('fake-push')") != old_key
    alerts.tell(status="resolved")
    assert len(alerts.push.messages) == before + 3


@pytest.mark.parametrize("leave", ["forget", "refused"])
def test_a_hanging_unsubscribe_warns_and_never_says_off(alerts, phone, leave):
    kit.login(phone, alerts)
    kit.turn_on(phone, alerts)
    phone.evaluate(HANGING_UNSUBSCRIBE)
    if leave == "forget":
        phone.tap("#forget")
    else:
        refuse_token(phone)
    error = phone.locator("#error")
    expect(error).to_contain_text("Alerts may still arrive on this phone.", timeout=kit.WAIT_MS)
    assert "now off" not in error.text_content()
    assert alerts.hub.token not in phone.evaluate("JSON.stringify(localStorage)")
    assert phone.evaluate("localStorage.getItem('fake-push')") is not None


def test_a_refused_phone_without_alerts_is_told_only_about_the_token(alerts, phone):
    kit.login(phone, alerts)
    refuse_token(phone)
    phone.wait_for_timeout(3500)
    expect(phone.locator("#error")).to_have_text(
        "The hub refused this token (401). Check it and enter it again."
    )


def test_a_refused_phone_can_log_in_and_turn_alerts_on_again(alerts, phone):
    kit.login(phone, alerts)
    kit.turn_on(phone, alerts)
    refuse_token(phone)
    expect(phone.locator("#error")).to_contain_text("now off", timeout=kit.WAIT_MS)
    phone.unroute("**/api/fleet")
    kit.login(phone, alerts)
    kit.turn_on(phone, alerts)
    before = len(alerts.push.messages)
    alerts.tell()
    assert len(alerts.push.messages) == before + 2
