import json
import urllib.request
from pathlib import Path

import pytest
from e2e.tls_proxy import https_front
from hub_push_kit import row, start_hub
from own_port import closed_port
from playwright.sync_api import expect, sync_playwright

from mlc.observability.alert_stack import ALERT_SECRET
from mlc.observability.fake_push import FakePush
from mlc.observability.hub_process import HubProcess

WAIT_MS = 15_000
FAKE_MANAGER = (Path(__file__).parent / "fake_push_manager.js").read_text()


class Alerts:
    def __init__(self, work, push, hub, url):
        self.push, self.hub, self.url = push, hub, url
        self.stored = work / "hub_subscriptions.json"
        self.secret = (work / ALERT_SECRET).read_text()

    def tell(self, **changes):
        request = urllib.request.Request(  # noqa: S310 - fixed loopback URL
            f"http://127.0.0.1:{self.hub.port}/api/alertmanager",
            data=json.dumps({"alerts": [row(**changes)]}).encode(),
            headers={"Authorization": f"Bearer {self.secret}"},
        )
        with urllib.request.urlopen(request, timeout=10) as reply:  # noqa: S310 - fixed loopback URL
            assert reply.status == 200

    def subscribed(self):
        return self.push.subscription("browser")["endpoint"] in self.stored.read_text()


@pytest.fixture
def alerts(tmp_path):
    push = FakePush()
    push.start()
    with closed_port() as agent_port:
        hub = HubProcess(tmp_path, 0, agent=(agent_port, "a" * 40), push_origin=push.origin)
        try:
            start_hub(hub, push.subscription("other"))
            with https_front(hub.port, tmp_path) as url:
                yield Alerts(tmp_path, push, hub, url)
        finally:
            hub.stop()
            push.stop()


@pytest.fixture
def phone(alerts):
    with sync_playwright() as pw:
        browser = pw.chromium.launch(channel="chromium", args=["--ignore-certificate-errors"])
        context = browser.new_context(
            viewport={"width": 375, "height": 812}, is_mobile=True, has_touch=True
        )
        subscription = json.dumps(alerts.push.subscription("browser"))
        context.add_init_script(f"({FAKE_MANAGER})({subscription})")
        page = context.new_page()
        problems = []
        page.on("pageerror", lambda error: problems.append(str(error)))
        try:
            yield page
            assert problems == []
        finally:
            context.close()
            browser.close()


def login(page, alerts, *, allow=True):
    if allow:
        page.context.grant_permissions(["notifications"], origin=alerts.url)
    page.goto(f"{alerts.url}/app/")
    page.fill("#token", alerts.hub.token)
    page.tap("#login button")
    expect(status(page)).to_have_text("Alerts are off for this phone.", timeout=WAIT_MS)


def status(page):
    return page.locator("#alerts-status")


def turn_on(page, alerts):
    page.tap("#alerts")
    expect(status(page)).to_have_text("Alerts are on for this phone.", timeout=WAIT_MS)
    assert alerts.subscribed()


# Chromium drops a notification from its list when getNotifications runs while it is being shown.
COUNT_SHOWN = """() => {
    const real = self.registration.showNotification;
    self.shownCount = 0;
    self.registration.showNotification = async function (...args) {
        await real.apply(this, args);
        self.shownCount += 1;
    };
}"""


def deliver(page, alerts, payload):
    page.context.service_workers[0].evaluate(COUNT_SHOWN)
    session = page.context.new_cdp_session(page)
    found = []
    session.on(
        "ServiceWorker.workerRegistrationUpdated",
        lambda event: found.extend(event["registrations"]),
    )
    session.send("ServiceWorker.enable")
    while not found:
        page.wait_for_timeout(50)
    session.send(
        "ServiceWorker.deliverPushMessage",
        {"origin": alerts.url, "registrationId": found[-1]["registrationId"], "data": payload},
    )


def shown(page, count):
    script = """async () => (await (await navigator.serviceWorker.ready).getNotifications())
        .map((n) => [n.title, n.body])"""
    worker = page.context.service_workers[0]
    for _ in range(100):
        titles = page.evaluate(script) if worker.evaluate("self.shownCount") >= count else []
        if len(titles) >= count:
            return titles
        page.wait_for_timeout(50)
    raise AssertionError(f"saw {titles}")


def test_a_phone_turns_alerts_on_and_shows_the_worker_and_alert(alerts, phone):
    login(phone, alerts)
    turn_on(phone, alerts)
    alerts.tell()
    payload = alerts.push.messages[-1]
    assert (payload["worker"], payload["alert"]) == ("worker-1", "MlcNoBot")
    deliver(phone, alerts, json.dumps(payload))
    assert shown(phone, 1) == [["Firing: MlcNoBot", "worker-1: No bot is running"]]
    assert phone.evaluate("document.documentElement.scrollWidth") <= 375


def test_a_push_that_is_not_an_alert_still_shows_a_notification(alerts, phone):
    login(phone, alerts)
    turn_on(phone, alerts)
    deliver(phone, alerts, "not json")
    assert shown(phone, 1) == [["Moonlight Control alert", "Open the app to see the fleet."]]


def test_alerts_stay_on_after_a_reload_and_can_be_turned_off(alerts, phone):
    login(phone, alerts)
    turn_on(phone, alerts)
    phone.reload()
    expect(status(phone)).to_have_text("Alerts are on for this phone.", timeout=WAIT_MS)
    with phone.expect_response("**/api/push/unsubscribe") as reply:
        phone.tap("#alerts")
    assert reply.value.status == 204
    expect(status(phone)).to_have_text("Alerts are off for this phone.", timeout=WAIT_MS)
    assert not alerts.subscribed()


def test_a_changed_hub_key_subscribes_the_phone_again(alerts, phone):
    login(phone, alerts)
    turn_on(phone, alerts)
    phone.evaluate("localStorage.setItem('fake-push', JSON.stringify(Array(65).fill(1)))")
    phone.reload()
    expect(status(phone)).to_have_text("Alerts are on for this phone.", timeout=WAIT_MS)
    assert json.loads(phone.evaluate("localStorage.getItem('fake-push')")) != [1] * 65


def test_blocked_notifications_say_what_to_do(alerts, phone):
    login(phone, alerts, allow=False)
    phone.evaluate("Notification.requestPermission = async () => 'denied'")
    phone.tap("#alerts")
    expect(status(phone)).to_contain_text("Alerts are blocked. Allow notifications")
    assert not alerts.subscribed()


def test_a_dead_hub_is_not_reported_as_on(alerts, phone):
    login(phone, alerts)
    alerts.hub.stop()
    phone.tap("#alerts")
    expect(status(phone)).to_contain_text("Alerts are not on:", timeout=WAIT_MS)
    expect(phone.locator("#alerts")).to_have_text("Turn alerts on")


def test_forgetting_the_token_also_stops_alerts(alerts, phone):
    login(phone, alerts)
    turn_on(phone, alerts)
    phone.tap("#forget")
    expect(phone.locator("#login")).to_be_visible(timeout=WAIT_MS)
    assert not alerts.subscribed()


def test_a_hanging_hub_cannot_keep_the_token_on_the_phone(alerts, phone):
    login(phone, alerts)
    turn_on(phone, alerts)
    phone.route("**/api/push/unsubscribe", lambda route: None)
    phone.tap("#forget")
    expect(phone.locator("#login")).to_be_visible(timeout=5000)
    assert alerts.hub.token not in phone.evaluate("JSON.stringify(localStorage)")


STUCK = {
    "fails": "PushManager.prototype.getSubscription = async () => { throw new Error('broken'); }",
    "hangs": "PushManager.prototype.getSubscription = () => new Promise(() => {})",
    "kept": """{
        const real = PushManager.prototype.getSubscription;
        PushManager.prototype.getSubscription = async function () {
            const found = await real.call(this);
            return found && Object.assign(found, { unsubscribe: async () => false });
        };
    }""",
}


@pytest.mark.parametrize("how", STUCK)
def test_forgetting_warns_when_alerts_could_not_be_turned_off(alerts, phone, how):
    login(phone, alerts)
    turn_on(phone, alerts)
    phone.evaluate(f"() => {{ {STUCK[how]} }}")
    phone.tap("#forget")
    expect(phone.locator("#login")).to_be_visible(timeout=5000)
    expect(phone.locator("#error")).to_contain_text("Alerts may still arrive on this phone.")
    assert alerts.hub.token not in phone.evaluate("JSON.stringify(localStorage)")


@pytest.mark.parametrize("how", ["fails", "kept"])
def test_a_failed_turn_off_is_not_reported_as_off(alerts, phone, how):
    login(phone, alerts)
    turn_on(phone, alerts)
    phone.evaluate(f"() => {{ {STUCK[how]} }}")
    phone.tap("#alerts")
    expect(status(phone)).to_contain_text("Alerts may still be on:")
    expect(phone.locator("#alerts")).to_have_text("Turn alerts off")
    assert alerts.subscribed()


def test_a_dead_hub_still_lets_the_phone_turn_alerts_off(alerts, phone):
    login(phone, alerts)
    turn_on(phone, alerts)
    alerts.hub.stop()
    phone.tap("#alerts")
    expect(status(phone)).to_contain_text("This phone is off, but", timeout=WAIT_MS)
    assert phone.evaluate("localStorage.getItem('fake-push')") is None


def test_a_refused_token_turns_alerts_off_on_the_phone(alerts, phone):
    login(phone, alerts)
    turn_on(phone, alerts)
    phone.route("**/api/fleet", lambda route: route.fulfill(status=401, json={}))
    error = phone.locator("#error")
    expect(error).to_contain_text("Alerts are now off for this phone.", timeout=WAIT_MS)
    assert "refused this token (401)" in error.text_content()
    assert phone.evaluate("localStorage.getItem('fake-push')") is None
    phone.unroute("**/api/fleet")
    phone.fill("#token", alerts.hub.token)
    phone.tap("#login button")
    expect(status(phone)).to_have_text("Alerts are off for this phone.", timeout=WAIT_MS)
