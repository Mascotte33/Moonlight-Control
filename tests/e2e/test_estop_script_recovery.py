import json

import pytest
from e2e.test_dashboard_estop import (
    LIVE_S,
    estop_requests,
    expect_confirmed,
    login,
    released,
    wait_released,
)
from e2e.test_early_estop import RECORD_STATUS
from e2e.test_phone_app import (  # noqa: F401 - pytest fixtures
    WAIT_MS,
    WITHOUT_SW,
    connect_without_sw,
    count_posts,
    phone_hub,
    phone_page,
)
from playwright.sync_api import expect

WORKER = "/app/worker.html?worker=bot%2Fa%20%26%20b"
DROPPED = "internetdisconnected"
EARLY = "early_estop.js"
PHONE_SETS = [
    ["estop.js"],
    ["relay.js"],
    ["relay.js", "estop.js"],
    ["token.js", "relay.js", "estop.js"],
]
SETTLE_MS = 2500


class Network:
    def __init__(self, page, names):
        self.down = True
        self.dropped = []
        for name in names:
            page.route(f"**/{name}", self.answer)

    def answer(self, route):
        if self.down:
            self.dropped.append(route.request.url)
            route.abort(DROPPED)
        else:
            route.continue_()


def expect_failed_not_sent(page):
    expect(page.locator("#estop-bar")).to_have_attribute("data-outcome", "failed", timeout=WAIT_MS)
    expect(page.locator("#estop-status")).to_contain_text("nothing was sent")


def open_dashboard(page, stack, names):
    login(page, stack)
    page.add_init_script(RECORD_STATUS)
    network = Network(page, names)
    page.goto(f"{stack.url}/dashboard/")
    return network


def open_phone(page, phone, names):
    connect_without_sw(page, phone)
    page.add_init_script(RECORD_STATUS)
    network = Network(page, names)
    page.goto(f"{phone.url}{WORKER}")
    return network


def never_said_sent(page):
    assert not [line for line in page.evaluate("window.__bar") if line.startswith("E-STOP sent")]


def test_the_dashboard_gets_estop_back_without_a_reload(firmware_stack, browser_page):
    page = browser_page
    network = open_dashboard(page, firmware_stack, ["estop.js"])
    expect_failed_not_sent(page)
    page.wait_for_timeout(SETTLE_MS)
    assert len(network.dropped) >= 2
    network.down = False
    expect(page.locator("#estop-status")).to_have_text("Ready", timeout=LIVE_S)
    sent = estop_requests(page)
    page.click("#estop")
    expect_confirmed(page)
    wait_released(firmware_stack, 1)
    assert len(sent) == 1


def test_dashboard_taps_during_the_loss_are_sent_once(firmware_stack, browser_page):
    page = browser_page
    network = open_dashboard(page, firmware_stack, ["estop.js"])
    expect_failed_not_sent(page)
    sent = estop_requests(page)
    for _ in range(3):
        page.click("#estop")
    expect_failed_not_sent(page)
    expect(page.locator("#estop-status")).to_contain_text("this tap is sent once")
    page.wait_for_timeout(SETTLE_MS)
    assert sent == []
    assert released(firmware_stack) == []
    never_said_sent(page)
    network.down = False
    expect_confirmed(page)
    wait_released(firmware_stack, 1)
    page.wait_for_timeout(SETTLE_MS)
    assert [json.loads(r.post_data) for r in sent] == [{"cmd": "estop"}]
    assert released(firmware_stack) == ["X -> OK"]


def test_the_dashboard_survives_losing_every_estop_script_once(firmware_stack, browser_page):
    page = browser_page
    login(page, firmware_stack)
    lost = []

    def drop_first(route):
        if route.request.url in lost:
            route.continue_()
        else:
            lost.append(route.request.url)
            route.abort(DROPPED)

    for name in (EARLY, "estop.js"):
        page.route(f"**/dashboard/{name}", drop_first)
    page.goto(f"{firmware_stack.url}/dashboard/")
    expect(page.locator("#estop-status")).to_have_text("Ready", timeout=LIVE_S)
    assert len(lost) == 2
    page.click("#estop")
    expect_confirmed(page)
    wait_released(firmware_stack, 1)


def test_a_script_that_ran_badly_is_not_run_again(firmware_stack, browser_page):
    page = browser_page
    login(page, firmware_stack)
    asked = []

    def broken(route):
        asked.append(route.request.url)
        route.fulfill(status=200, content_type="text/javascript", body="throw new Error('x')")

    page.route("**/dashboard/estop.js", broken)
    page.goto(f"{firmware_stack.url}/dashboard/")
    expect_failed_not_sent(page)
    page.click("#estop")
    expect(page.locator("#estop-status")).not_to_contain_text("sent once")
    page.wait_for_timeout(SETTLE_MS)
    assert len(asked) == 1


@WITHOUT_SW
@pytest.mark.parametrize("tap_first", [True, False])
@pytest.mark.parametrize("names", PHONE_SETS, ids="+".join)
def test_the_phone_gets_estop_back_without_a_reload(
    phone_hub,  # noqa: F811
    phone_page,  # noqa: F811
    names,
    tap_first,
):
    network = open_phone(phone_page, phone_hub, names)
    expect_failed_not_sent(phone_page)
    sent = count_posts(phone_page)
    before = len(released(phone_hub.bots))
    if tap_first:
        phone_page.tap("#estop")
        phone_page.tap("#estop")
        expect(phone_page.locator("#estop-status")).to_contain_text("this tap is sent once")
    phone_page.wait_for_timeout(SETTLE_MS)
    expect_failed_not_sent(phone_page)
    assert sent == []
    assert len(released(phone_hub.bots)) == before
    never_said_sent(phone_page)
    network.down = False
    if not tap_first:
        expect(phone_page.locator("#estop-status")).to_have_text("Ready", timeout=WAIT_MS)
        assert sent == []
        phone_page.tap("#estop")
    expect(phone_page.locator("#estop-bar")).to_have_attribute(
        "data-outcome", "confirmed", timeout=WAIT_MS
    )
    wait_released(phone_hub.bots, before + 1)
    phone_page.wait_for_timeout(SETTLE_MS)
    assert len(sent) == 1
    assert "/api/worker/command?worker=" in sent[0]
    assert len(released(phone_hub.bots)) == before + 1
    phone_page.problems[:] = [
        p for p in phone_page.problems if "workerName" not in p and "phoneToken" not in p
    ]


@WITHOUT_SW
@pytest.mark.parametrize("tap_first", [True, False])
def test_a_new_tab_that_lost_the_token_script_sends_once_the_token_is_back(
    phone_hub,  # noqa: F811
    phone_page,  # noqa: F811
    tap_first,
):
    connect_without_sw(phone_page, phone_hub)
    tab = phone_page.context.new_page()
    network = Network(tab, ["token.js"])
    tab.goto(f"{phone_hub.url}{WORKER}")
    sent = count_posts(tab)
    before = len(released(phone_hub.bots))
    expect_failed_not_sent(tab)
    if tap_first:
        tab.tap("#estop")
        expect_failed_not_sent(tab)
    tab.wait_for_timeout(SETTLE_MS)
    assert sent == []
    network.down = False
    if not tap_first:
        expect(tab.locator("#estop-status")).to_have_text("Ready", timeout=WAIT_MS)
        tab.tap("#estop")
    expect(tab.locator("#estop-bar")).to_have_attribute(
        "data-outcome", "confirmed", timeout=WAIT_MS
    )
    wait_released(phone_hub.bots, before + 1)
    assert len(sent) == 1


@WITHOUT_SW
def test_a_late_refusal_of_a_request_without_token_keeps_the_saved_token(
    phone_hub,  # noqa: F811
    phone_page,  # noqa: F811
):
    connect_without_sw(phone_page, phone_hub)
    tab = phone_page.context.new_page()
    network = Network(tab, ["token.js"])
    held = []

    def hold_first(route):
        if held:
            route.continue_()
        else:
            held.append(route)

    tab.route("**/api/fleet", hold_first)
    tab.goto(f"{phone_hub.url}{WORKER}")
    expect_failed_not_sent(tab)
    network.down = False
    expect(tab.locator("#estop-status")).to_have_text("Ready", timeout=WAIT_MS)
    assert held
    held[0].fulfill(status=401, json={"detail": "no token"})
    expect(tab.locator("#card")).to_have_attribute("data-kind", "running", timeout=WAIT_MS)
    assert tab.evaluate("localStorage.getItem('mlc.token')") == phone_hub.token


@WITHOUT_SW
def test_a_tap_in_the_unsent_warning_is_taken_over_by_the_second_early_script(
    phone_hub,  # noqa: F811
    phone_page,  # noqa: F811
):
    connect_without_sw(phone_page, phone_hub)
    early = []

    def drop_then_hold(route):
        early.append(route)
        if len(early) == 1:
            route.abort(DROPPED)

    phone_page.route(f"**/shared/{EARLY}", drop_then_hold)
    network = Network(phone_page, ["relay.js"])
    phone_page.goto(f"{phone_hub.url}{WORKER}", wait_until="commit")
    expect(phone_page.locator("#estop")).to_be_visible(timeout=WAIT_MS)
    sent = count_posts(phone_page)
    before = len(released(phone_hub.bots))
    phone_page.tap("#estop", no_wait_after=True)
    expect(phone_page.locator("#estop-unsent")).to_be_visible()
    assert len(early) == 2
    early[1].continue_()
    expect_failed_not_sent(phone_page)
    assert sent == []
    network.down = False
    expect(phone_page.locator("#estop-bar")).to_have_attribute(
        "data-outcome", "confirmed", timeout=WAIT_MS
    )
    wait_released(phone_hub.bots, before + 1)
    assert len(sent) == 1
    phone_page.problems[:] = [p for p in phone_page.problems if "workerName" not in p]


@WITHOUT_SW
def test_a_refusal_before_the_token_script_is_back_does_not_stop_the_card(
    phone_hub,  # noqa: F811
    phone_page,  # noqa: F811
):
    connect_without_sw(phone_page, phone_hub)
    tab = phone_page.context.new_page()
    errors = []
    tab.on("pageerror", lambda error: errors.append(str(error)))
    refused = []
    tab.on("response", lambda r: refused.append(r.url) if r.status == 401 else None)
    network = Network(tab, ["token.js"])
    tab.goto(f"{phone_hub.url}{WORKER}")
    expect_failed_not_sent(tab)
    tab.wait_for_timeout(SETTLE_MS)
    assert len([url for url in refused if url.endswith("/api/fleet")]) >= 2
    network.down = False
    expect(tab.locator("#card")).to_have_attribute("data-kind", "running", timeout=WAIT_MS)
    assert tab.evaluate("localStorage.getItem('mlc.token')") == phone_hub.token
    assert errors == []


@WITHOUT_SW
def test_the_card_works_without_the_token_script_and_shows_a_refusal(
    phone_hub,  # noqa: F811
    phone_page,  # noqa: F811
):
    network = open_phone(phone_page, phone_hub, ["token.js"])
    card = phone_page.locator("#card")
    expect(card).to_have_attribute("data-kind", "running", timeout=WAIT_MS)
    assert network.dropped
    refusing = [True]

    def fleet(route):
        if refusing[0]:
            route.fulfill(status=401, json={"detail": "no"})
        else:
            route.continue_()

    phone_page.route("**/api/fleet", fleet)
    expect(phone_page.locator("#hub-status")).to_contain_text(
        "still loading its token", timeout=WAIT_MS
    )
    refusing[0] = False
    expect(phone_page.locator("#hub-status")).to_be_hidden(timeout=WAIT_MS)
    expect(card).to_have_attribute("data-kind", "running")
    assert phone_page.evaluate("localStorage.getItem('mlc.token')") == phone_hub.token
    phone_page.problems[:] = [p for p in phone_page.problems if "phoneToken" not in p]


@pytest.mark.parametrize("answer", ["dropped", "503"])
def test_a_dashboard_loaded_while_the_agent_is_away_keeps_the_saved_token(
    firmware_stack, browser_page, answer
):
    page = browser_page
    login(page, firmware_stack)
    down = [True]

    def state(route):
        if not down[0]:
            route.continue_()
        elif answer == "dropped":
            route.abort(DROPPED)
        else:
            route.fulfill(status=503, json={"detail": "no"})

    page.route("**/state", state)
    page.reload()
    expect(page.locator("#error")).to_contain_text("Trying again with the saved token")
    page.wait_for_timeout(SETTLE_MS)
    page.click("#estop")
    expect_confirmed(page)
    wait_released(firmware_stack, 1)
    down[0] = False
    expect(page.locator("#board")).to_be_visible(timeout=LIVE_S)
    expect(page.locator("#error")).to_be_hidden()
