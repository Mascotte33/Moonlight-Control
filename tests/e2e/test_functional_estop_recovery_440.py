import json

import pytest
from e2e.test_dashboard_controls import wait_for
from e2e.test_dashboard_estop import (
    LIVE_S,
    bot_state,
    estop_requests,
    expect_confirmed,
    expect_failed,
    login,
    released,
    wait_released,
)
from e2e.test_early_estop import RECORD_STATUS
from e2e.test_estop_script_recovery import (
    DROPPED,
    SETTLE_MS,
    WORKER,
    Network,
    expect_failed_not_sent,
    never_said_sent,
    open_dashboard,
)
from e2e.test_phone_app import (  # noqa: F401 - pytest fixtures
    WAIT_MS,
    WITHOUT_SW,
    connect,
    connect_without_sw,
    count_posts,
    phone_hub,
    phone_page,
)
from playwright.sync_api import expect

CONTROLLED = "navigator.serviceWorker.controller !== null"
RAN = {
    "estop.js": "document.getElementById('estop-bar').dataset.armed === 'true'",
    "relay.js": "typeof relayPath === 'function'",
    "token.js": "typeof phoneToken === 'object'",
}
ORDERS = [
    ["estop.js", "relay.js", "token.js"],
    ["relay.js", "token.js", "estop.js"],
    ["token.js", "estop.js", "relay.js"],
]


def drop_once_then(page, pattern, later):
    asked = []

    def answer(route):
        asked.append(route)
        if len(asked) == 1:
            route.abort(DROPPED)
        else:
            later(route)

    page.route(pattern, answer)
    return asked


def expect_phone_confirmed(page):
    expect(page.locator("#estop-bar")).to_have_attribute(
        "data-outcome", "confirmed", timeout=WAIT_MS
    )


def test_a_browser_that_is_really_offline_recovers_when_it_is_back(firmware_stack, browser_page):
    page = browser_page
    login(page, firmware_stack)
    held = []
    page.route(
        "**/dashboard/estop.js",
        lambda route: route.continue_() if held else held.append(route),
    )
    page.goto(f"{firmware_stack.url}/dashboard/", wait_until="commit")
    wait_for(lambda: page.wait_for_timeout(50) or held, "estop.js was never requested")
    failures = []
    page.on("requestfailed", lambda r: failures.append(r.url) if "/estop.js" in r.url else None)
    page.context.set_offline(True)
    held[0].abort(DROPPED)
    expect_failed_not_sent(page)
    page.click("#estop")
    sent = estop_requests(page)
    page.wait_for_timeout(SETTLE_MS)
    assert len(failures) >= 2
    assert sent == []
    assert released(firmware_stack) == []
    page.context.set_offline(False)
    expect_confirmed(page)
    wait_released(firmware_stack, 1)
    page.wait_for_timeout(SETTLE_MS)
    assert [json.loads(r.post_data) for r in sent] == [{"cmd": "estop"}]
    assert released(firmware_stack) == ["X -> OK"]
    wait_for(lambda: bot_state(firmware_stack) == "stopped", "the bot never stopped")


@pytest.mark.parametrize("key", ["Enter", "Space"])
def test_a_key_press_during_the_loss_is_sent_once(firmware_stack, browser_page, key):
    page = browser_page
    network = open_dashboard(page, firmware_stack, ["estop.js"])
    expect_failed_not_sent(page)
    sent = estop_requests(page)
    page.locator("#estop").press(key)
    expect(page.locator("#estop-status")).to_contain_text("this tap is sent once")
    assert sent == []
    network.down = False
    expect_confirmed(page)
    wait_released(firmware_stack, 1)
    page.wait_for_timeout(SETTLE_MS)
    assert len(sent) == 1


@pytest.mark.parametrize("status", [404, 500, 503])
def test_an_error_answer_is_asked_again_like_a_lost_one(firmware_stack, browser_page, status):
    page = browser_page
    login(page, firmware_stack)
    good = []

    def answer(route):
        if good:
            route.continue_()
        else:
            route.fulfill(status=status, json={"detail": "no"})

    page.route("**/dashboard/estop.js", answer)
    page.goto(f"{firmware_stack.url}/dashboard/")
    expect_failed_not_sent(page)
    good.append(True)
    expect(page.locator("#estop-status")).to_have_text("Ready", timeout=LIVE_S)
    page.click("#estop")
    expect_confirmed(page)
    wait_released(firmware_stack, 1)


def test_a_second_request_that_hangs_is_not_repeated_and_keeps_the_tap(
    firmware_stack, browser_page
):
    page = browser_page
    login(page, firmware_stack)
    page.add_init_script(RECORD_STATUS)
    asked = drop_once_then(page, "**/dashboard/estop.js", lambda route: None)
    page.goto(f"{firmware_stack.url}/dashboard/")
    expect_failed_not_sent(page)
    wait_for(lambda: page.wait_for_timeout(50) or len(asked) == 2, "estop.js was not asked again")
    sent = estop_requests(page)
    for _ in range(3):
        page.click("#estop")
    page.wait_for_timeout(SETTLE_MS)
    assert len(asked) == 2
    expect_failed_not_sent(page)
    never_said_sent(page)
    assert sent == []
    asked[1].continue_()
    expect_confirmed(page)
    wait_released(firmware_stack, 1)
    page.wait_for_timeout(SETTLE_MS)
    assert len(sent) == 1


def test_a_second_answer_that_does_not_run_never_claims_the_tap_will_be_sent(
    firmware_stack, browser_page
):
    page = browser_page
    login(page, firmware_stack)
    page.add_init_script(RECORD_STATUS)
    asked = drop_once_then(
        page,
        "**/dashboard/estop.js",
        lambda route: route.fulfill(status=200, content_type="text/javascript", body="function ("),
    )
    page.goto(f"{firmware_stack.url}/dashboard/")
    expect_failed_not_sent(page)
    sent = estop_requests(page)
    page.click("#estop")
    wait_for(lambda: page.wait_for_timeout(50) or len(asked) == 2, "estop.js was not asked again")
    expect(page.locator("#estop-status")).not_to_contain_text("sent once", timeout=LIVE_S)
    page.click("#estop")
    page.wait_for_timeout(SETTLE_MS)
    expect_failed_not_sent(page)
    expect(page.locator("#estop-status")).not_to_contain_text("sent once")
    assert len(asked) == 2
    assert sent == []
    assert released(firmware_stack) == []
    assert "Ready" not in page.evaluate("window.__bar")


def test_a_kept_tap_the_bot_cannot_take_fails_and_offers_retry(firmware_stack, browser_page):
    page = browser_page
    network = open_dashboard(page, firmware_stack, ["estop.js"])
    expect_failed_not_sent(page)
    page.click("#estop")
    firmware_stack.bot.kill()
    firmware_stack.bot.wait(5)
    sent = estop_requests(page)
    network.down = False
    expect_failed(page, "504")
    assert len(sent) == 1
    assert released(firmware_stack) == []
    page.click("#estop-retry")
    expect(page.locator("#estop-bar")).to_have_attribute("data-outcome", "sending")
    expect_failed(page, "504")
    assert len(sent) == 2


def test_a_kept_tap_without_a_token_fails_loudly(firmware_stack, browser_page):
    page = browser_page
    network = Network(page, ["estop.js"])
    page.goto(f"{firmware_stack.url}/dashboard/")
    expect_failed_not_sent(page)
    page.click("#estop")
    network.down = False
    expect_failed(page, "401")
    assert released(firmware_stack) == []


@WITHOUT_SW
@pytest.mark.parametrize("order", ORDERS, ids="-".join)
def test_a_phone_tap_waits_for_the_last_script_in_any_order(
    phone_hub,  # noqa: F811
    phone_page,  # noqa: F811
    order,
):
    connect_without_sw(phone_page, phone_hub)
    tab = phone_page.context.new_page()
    tab.add_init_script(RECORD_STATUS)
    networks = {name: Network(tab, [name]) for name in order}
    tab.goto(f"{phone_hub.url}{WORKER}")
    expect_failed_not_sent(tab)
    sent = count_posts(tab)
    before = len(released(phone_hub.bots))
    tab.tap("#estop")
    for name in order[:-1]:
        networks[name].down = False
        wait_for(lambda name=name: tab.evaluate(RAN[name]), f"{name} never ran")
        tab.tap("#estop")
        expect_failed_not_sent(tab)
        assert "Ready" not in tab.evaluate("window.__bar")
        never_said_sent(tab)
        assert sent == []
        assert len(released(phone_hub.bots)) == before
    networks[order[-1]].down = False
    expect_phone_confirmed(tab)
    wait_released(phone_hub.bots, before + 1)
    tab.wait_for_timeout(SETTLE_MS)
    assert len(sent) == 1
    assert "/api/worker/command?worker=" in sent[0]
    assert len(released(phone_hub.bots)) == before + 1


@pytest.mark.parametrize("tap_first", [True, False])
@pytest.mark.parametrize("name", ["shared/estop.js", "relay.js"])
def test_the_installed_app_recovers_through_its_service_worker(
    phone_hub,  # noqa: F811
    phone_page,  # noqa: F811
    name,
    tap_first,
):
    connect(phone_page, phone_hub)
    wait_for(lambda: phone_page.evaluate(CONTROLLED), "no service worker took control")
    tab = phone_page.context.new_page()
    dropped = []
    down = [True]

    def answer(route):
        if down[0]:
            dropped.append(route.request.url)
            route.abort(DROPPED)
        else:
            route.continue_()

    phone_page.context.route(f"**/app/{name}", answer)
    assert phone_page.evaluate(
        "(path) => caches.open('mlc-phone-shell').then((cache) => cache.delete(path))",
        f"/app/{name}",
    )
    tab.goto(f"{phone_hub.url}{WORKER}")
    assert tab.evaluate(CONTROLLED)
    expect_failed_not_sent(tab)
    sent = count_posts(tab)
    before = len(released(phone_hub.bots))
    if tap_first:
        tab.tap("#estop")
    tab.wait_for_timeout(SETTLE_MS)
    assert len(dropped) >= 2
    expect_failed_not_sent(tab)
    assert sent == []
    down[0] = False
    if not tap_first:
        expect(tab.locator("#estop-status")).to_have_text("Ready", timeout=WAIT_MS)
        tab.tap("#estop")
    expect_phone_confirmed(tab)
    wait_released(phone_hub.bots, before + 1)
    tab.wait_for_timeout(SETTLE_MS)
    assert len(sent) == 1


@WITHOUT_SW
def test_a_saved_token_the_hub_refuses_is_still_forgotten_after_a_lost_token_script(
    phone_hub,  # noqa: F811
    phone_page,  # noqa: F811
):
    connect_without_sw(phone_page, phone_hub)
    phone_page.goto("about:blank")
    tab = phone_page.context.new_page()
    tab.route("**/app/no-token", lambda route: route.fulfill(content_type="text/html", body="x"))
    tab.goto(f"{phone_hub.url}/app/no-token")
    tab.evaluate("localStorage.setItem('mlc.token', 'w'.repeat(64))")
    network = Network(tab, ["token.js"])
    asked = []

    def fleet(route):
        asked.append(route)
        if len(asked) > 1:
            route.continue_()

    tab.route("**/api/fleet", fleet)
    tab.goto(f"{phone_hub.url}{WORKER}")
    expect_failed_not_sent(tab)
    network.down = False
    expect(tab.locator("#estop-status")).to_have_text("Ready", timeout=WAIT_MS)
    asked[0].fulfill(status=401, json={"detail": "no token"})
    expect(tab.locator("#card")).to_contain_text("the hub refused the token (401)", timeout=WAIT_MS)
    assert tab.evaluate("localStorage.getItem('mlc.token')") is None
    tab.wait_for_timeout(SETTLE_MS)
    assert len(asked) == 2


def state_answers(page, down):
    asked = []

    def answer(route):
        asked.append(route.request.headers.get("authorization"))
        if down[0] == "dropped":
            route.abort(DROPPED)
        elif down[0]:
            route.fulfill(status=down[0], json={"detail": "no"})
        else:
            route.continue_()

    page.route("**/state", answer)
    return asked


def test_a_saved_token_refused_after_the_agent_is_back_is_forgotten_and_not_asked_again(
    firmware_stack, browser_page
):
    page = browser_page
    login(page, firmware_stack)
    down = ["dropped"]
    asked = state_answers(page, down)
    page.reload()
    expect(page.locator("#error")).to_contain_text("Trying again with the saved token")
    wait_for(lambda: page.wait_for_timeout(50) or len(asked) >= 2, "the page never asked again")
    assert page.evaluate("sessionStorage.getItem('mlc.token')") == firmware_stack.token
    down[0] = 401
    expect(page.locator("#error")).to_contain_text("Wrong token", timeout=LIVE_S)
    expect(page.locator("#board")).to_be_hidden()
    assert page.evaluate("sessionStorage.getItem('mlc.token')") is None
    count = len(asked)
    page.wait_for_timeout(SETTLE_MS)
    assert len(asked) == count


def test_a_token_typed_while_the_page_retries_ends_the_retry_and_connects(
    firmware_stack, browser_page
):
    page = browser_page
    login(page, firmware_stack)
    old = "w" * 64
    page.evaluate("old => sessionStorage.setItem('mlc.token', old)", old)
    asked = []

    def answer(route):
        asked.append(route.request.headers.get("authorization"))
        if asked[-1] == f"Bearer {old}":
            route.fulfill(status=503, json={"detail": "no"})
        else:
            route.continue_()

    page.route("**/state", answer)
    page.reload()
    expect(page.locator("#error")).to_contain_text("Trying again with the saved token")
    page.fill("#token", firmware_stack.token)
    page.click("button[type=submit]")
    expect(page.locator("#bot-status")).to_have_text("ok", timeout=LIVE_S)
    count = len(asked)
    page.wait_for_timeout(SETTLE_MS)
    assert asked[count - 1 :] == [f"Bearer {firmware_stack.token}"]
    assert page.evaluate("sessionStorage.getItem('mlc.token')") == firmware_stack.token
    page.click("#estop")
    expect_confirmed(page)
    wait_released(firmware_stack, 1)


def open_worker_without_token_script(page, phone, session, stored):
    connect_without_sw(page, phone)
    page.goto("about:blank")
    tab = page.context.new_page()
    errors = []
    tab.on("pageerror", lambda error: errors.append(str(error)))
    tab.route("**/app/no-token", lambda route: route.fulfill(content_type="text/html", body="x"))
    tab.goto(f"{phone.url}/app/no-token")
    tab.evaluate(
        """([session, stored]) => {
            sessionStorage.setItem('mlc.token', session);
            localStorage.setItem('mlc.token', stored);
        }""",
        [session, stored],
    )
    network = Network(tab, ["token.js"])
    tab.goto(f"{phone.url}{WORKER}")
    return tab, network, errors


@WITHOUT_SW
@pytest.mark.parametrize("newer", [True, False], ids=["newer-token-saved", "token-really-refused"])
def test_the_card_judges_a_refusal_only_once_the_token_script_is_back(
    phone_hub,  # noqa: F811
    phone_page,  # noqa: F811
    newer,
):
    old = "w" * 64
    tab, network, errors = open_worker_without_token_script(
        phone_page, phone_hub, old, phone_hub.token if newer else old
    )
    expect(tab.locator("#hub-status")).to_contain_text(
        "the app is still loading its token", timeout=WAIT_MS
    )
    expect(tab.locator("#card")).to_have_attribute("data-kind", "stale")
    tab.wait_for_timeout(SETTLE_MS)
    assert tab.evaluate("localStorage.getItem('mlc.token')") == (phone_hub.token if newer else old)
    network.down = False
    if newer:
        expect(tab.locator("#card")).to_have_attribute("data-kind", "running", timeout=WAIT_MS)
        expect(tab.locator("#hub-status")).to_be_hidden()
        assert tab.evaluate("localStorage.getItem('mlc.token')") == phone_hub.token
        before = len(released(phone_hub.bots))
        tab.tap("#estop")
        expect_phone_confirmed(tab)
        wait_released(phone_hub.bots, before + 1)
    else:
        expect(tab.locator("#card")).to_contain_text(
            "the hub refused the token (401)", timeout=WAIT_MS
        )
        assert tab.evaluate("localStorage.getItem('mlc.token')") is None
    assert errors == []


@WITHOUT_SW
@pytest.mark.parametrize(
    ("fault", "text"),
    [("dropped", "the hub is unreachable"), (503, "bad reply from the hub (503)")],
)
def test_the_card_names_a_hub_fault_and_recovers_while_the_token_script_is_lost(
    phone_hub,  # noqa: F811
    phone_page,  # noqa: F811
    fault,
    text,
):
    tab, network, errors = open_worker_without_token_script(
        phone_page, phone_hub, phone_hub.token, phone_hub.token
    )
    expect(tab.locator("#card")).to_have_attribute("data-kind", "running", timeout=WAIT_MS)
    down = [True]

    def fleet(route):
        if not down[0]:
            route.continue_()
        elif fault == "dropped":
            route.abort(DROPPED)
        else:
            route.fulfill(status=fault, json={"detail": "no"})

    tab.route("**/api/fleet", fleet)
    expect(tab.locator("#hub-status")).to_contain_text(text, timeout=WAIT_MS)
    down[0] = False
    expect(tab.locator("#hub-status")).to_be_hidden(timeout=WAIT_MS)
    expect(tab.locator("#card")).to_have_attribute("data-kind", "running")
    assert network.dropped
    assert tab.evaluate("typeof phoneToken") == "undefined"
    assert errors == []
