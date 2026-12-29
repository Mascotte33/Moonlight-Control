import signal
from urllib.parse import quote

import pytest
from e2e.conftest import run_stack
from e2e.test_dashboard_controls import bot_state, wait_for
from e2e.test_dashboard_estop import released, wait_released
from e2e.test_phone_app import (  # noqa: F401 - pytest fixtures
    NAME,
    STALE_MS,
    WAIT_MS,
    WITHOUT_SW,
    card,
    connect,
    connect_without_sw,
    open_with_estop_script_held,
    open_worker,
    phone_hub,
    phone_page,
)
from playwright.sync_api import expect

VIEW = """([row, waited]) => workerView(
  {name: "w", status: "ok", bot_status: "ok", bot_state: "running", live_mode: false,
   state_age_s: 0, error: null, ...row},
  {receivedAt: 1000000}, 1000000 + waited * 1000)"""


@pytest.fixture
def firmware_stack(request):
    yield from run_stack(firmware=True, scenario=getattr(request, "param", "hunt"))


def estop_is(page, outcome):
    expect(page.locator("#estop-bar")).to_have_attribute("data-outcome", outcome, timeout=WAIT_MS)


def test_estop_on_a_frozen_bot_is_failed_then_the_retry_releases(phone_hub, phone_page):  # noqa: F811
    stack = phone_hub.bots
    open_worker(phone_page, phone_hub)
    stack.bot.send_signal(signal.SIGSTOP)
    try:
        before = len(released(stack))
        expect(phone_page.locator("#card")).to_have_attribute(
            "data-kind", "stale", timeout=STALE_MS
        )
        phone_page.tap("#estop")
        estop_is(phone_page, "failed")
        expect(phone_page.locator("#estop-status")).to_contain_text("504")
        expect(phone_page.locator("#estop-retry")).to_be_visible()
        assert len(released(stack)) == before
    finally:
        stack.bot.send_signal(signal.SIGCONT)
    phone_page.tap("#estop-retry")
    estop_is(phone_page, "confirmed")
    wait_released(stack, before + 1)
    wait_for(lambda: bot_state(stack) == "stopped", "bot never reached stopped")


def test_estop_passes_while_screenshot_logs_and_fleet_hang(phone_hub, phone_page):  # noqa: F811
    held = []
    for path in ("screenshot", "logs"):
        phone_page.route(
            f"**/api/worker/{path}?*",
            lambda route: "worker.html" in route.request.frame.url and held.append(route),
        )
    open_worker(phone_page, phone_hub)
    assert len(held) == 2
    with phone_page.expect_request("**/api/fleet", timeout=WAIT_MS):
        phone_page.route("**/api/fleet", lambda route: held.append(route))
    before = len(released(phone_hub.bots))
    phone_page.tap("#estop")
    estop_is(phone_page, "confirmed")
    wait_released(phone_hub.bots, before + 1)
    phone_page.unroute_all(behavior="ignoreErrors")


@pytest.mark.parametrize("firmware_stack", ["low_hp", "black_frame", "arduino_lost"], indirect=True)
def test_a_tripped_safety_rule_is_shown_as_paused_and_estop_still_works(phone_hub, phone_page):  # noqa: F811
    connect(phone_page, phone_hub)
    expect(card(phone_page)).to_have_attribute("data-kind", "paused", timeout=STALE_MS)
    card(phone_page).tap()
    expect(phone_page.locator("#card")).to_have_attribute("data-kind", "paused", timeout=WAIT_MS)
    before = len(released(phone_hub.bots))
    phone_page.tap("#estop")
    estop_is(phone_page, "confirmed")
    wait_released(phone_hub.bots, before + 1)
    wait_for(lambda: bot_state(phone_hub.bots) == "stopped", "bot never reached stopped")


def test_a_saved_token_that_the_hub_no_longer_takes_is_dropped_with_an_error(phone_hub, phone_page):  # noqa: F811
    phone_page.goto(f"{phone_hub.url}/app/")
    phone_page.evaluate("localStorage.setItem('mlc.token', 'o'.repeat(64))")
    phone_page.reload()
    expect(phone_page.locator("#error")).to_contain_text("401", timeout=WAIT_MS)
    assert phone_page.evaluate("localStorage.length + sessionStorage.length") == 0
    phone_page.fill("#token", phone_hub.token)
    phone_page.tap("#login button")
    expect(phone_page.locator("#fleet .card")).to_have_count(2, timeout=WAIT_MS)
    expect(phone_page.locator("#error")).to_be_hidden()


def test_neither_token_nor_state_is_in_the_page_address_or_the_cache(phone_hub, phone_page):  # noqa: F811
    phone_hub.bots.log_file.write_text("marker-of-a-log-line\n")
    urls = []
    phone_page.on("request", lambda request: urls.append(request.url))
    open_worker(phone_page, phone_hub)
    expect(phone_page.locator("#log-lines")).to_contain_text("marker-of-a-log", timeout=WAIT_MS)
    phone_page.evaluate("navigator.serviceWorker.ready.then(() => null)")
    phone_page.reload()
    expect(phone_page.locator("#log-lines")).to_contain_text("marker-of-a-log", timeout=WAIT_MS)
    cached = phone_page.evaluate(
        """async () => {
          let text = "";
          for (const name of await caches.keys()) {
            const cache = await caches.open(name);
            for (const key of await cache.keys())
              text += key.url + await (await cache.match(key)).text();
          }
          return text;
        }"""
    )
    assert "workerView" in cached
    for secret in (phone_hub.token, phone_hub.bots.token, "marker-of-a-log"):
        assert secret not in cached
        assert not any(secret in url for url in urls)
    assert phone_hub.bots.token not in phone_page.content()


def test_no_reading_that_is_old_missing_or_odd_is_ever_running(phone_hub, phone_page):  # noqa: F811
    phone_page.goto(f"{phone_hub.url}/app/")
    assert phone_page.evaluate(VIEW, [{}, 0])["kind"] == "running"
    assert phone_page.evaluate(VIEW, [{"live_mode": True}, 0])["live"] is True
    odd = [
        ({}, 11),
        ({}, -1),
        ({"state_age_s": 11}, 0),
        ({"state_age_s": 6}, 5),
        ({"state_age_s": -11}, 0),
        ({"state_age_s": None}, 0),
        ({"state_age_s": "0"}, 0),
        ({"status": "stale"}, 0),
        ({"status": "unreachable"}, 0),
        ({"status": None}, 0),
        ({"bot_status": "stale"}, 0),
        ({"bot_status": "no_state"}, 0),
        ({"bot_status": None}, 0),
        ({"bot_state": "hunting"}, 0),
        ({"bot_state": "constructor"}, 0),
        ({"bot_state": None}, 0),
    ]
    for row, waited in odd:
        shown = phone_page.evaluate(VIEW, [row, waited])
        assert shown["kind"] in ("stale", "unreachable"), (row, waited, shown)
        assert shown["live"] is None, (row, waited, shown)


@WITHOUT_SW
def test_an_estop_that_looks_ready_never_ignores_a_tap_while_scripts_load(phone_hub, phone_page):  # noqa: F811
    connect_without_sw(phone_page, phone_hub)
    held = []
    phone_page.route("**/shared/estop.js", lambda route: held.append(route))
    before = len(released(phone_hub.bots))
    with phone_page.expect_request("**/shared/estop.js", timeout=WAIT_MS):
        phone_page.goto(
            f"{phone_hub.url}/app/worker.html?worker={quote(NAME, safe='')}", wait_until="commit"
        )
    button = phone_page.locator("#estop")
    expect(button).to_be_visible(timeout=WAIT_MS)
    offered = button.is_enabled() and phone_page.locator("#estop-status").inner_text() == "Ready"
    if offered:
        phone_page.tap("#estop", no_wait_after=True)
    wait_for(lambda: phone_page.evaluate("true") and held, "estop.js was never requested")
    for route in held:
        route.continue_()
    if not offered:
        expect(button).to_be_enabled(timeout=WAIT_MS)
        phone_page.tap("#estop")
    estop_is(phone_page, "confirmed")
    wait_released(phone_hub.bots, before + 1)


@WITHOUT_SW
def test_an_early_tap_sent_to_a_frozen_bot_is_failed_then_the_retry_releases(phone_hub, phone_page):  # noqa: F811
    stack = phone_hub.bots
    held = open_with_estop_script_held(phone_page, phone_hub)
    before = len(released(stack))
    stack.bot.send_signal(signal.SIGSTOP)
    try:
        phone_page.tap("#estop", no_wait_after=True)
        expect(phone_page.locator("#estop-status")).to_contain_text("not sent yet")
        expect(phone_page.locator("#estop-retry")).to_be_hidden()
        held[0].continue_()
        estop_is(phone_page, "failed")
        expect(phone_page.locator("#estop-retry")).to_be_visible()
        assert len(released(stack)) == before
    finally:
        stack.bot.send_signal(signal.SIGCONT)
    phone_page.tap("#estop-retry")
    estop_is(phone_page, "confirmed")
    wait_released(stack, before + 1)
    wait_for(lambda: bot_state(stack) == "stopped", "bot never reached stopped")


@WITHOUT_SW
def test_an_early_tap_without_the_relay_script_is_never_confirmed(phone_hub, phone_page):  # noqa: F811
    phone_page.route("**/app/relay.js", lambda route: route.abort())
    held = open_with_estop_script_held(phone_page, phone_hub)
    before = len(released(phone_hub.bots))
    phone_page.tap("#estop", no_wait_after=True)
    held[0].continue_()
    estop_is(phone_page, "failed")
    expect(phone_page.locator("#estop-status")).to_contain_text("E-STOP FAILED")
    phone_page.tap("#estop")
    estop_is(phone_page, "failed")
    assert len(released(phone_hub.bots)) == before
    phone_page.problems.clear()


def test_a_tap_on_the_cached_page_while_the_hub_is_slow_still_releases(phone_hub, phone_page):  # noqa: F811
    open_worker(phone_page, phone_hub)
    phone_page.evaluate("navigator.serviceWorker.ready.then(() => null)")
    phone_page.wait_for_function("navigator.serviceWorker.controller !== null", timeout=WAIT_MS)
    before = len(released(phone_hub.bots))
    phone_hub.hub.send_signal(signal.SIGSTOP)
    try:
        phone_page.reload(wait_until="commit")
        phone_page.tap("#estop", no_wait_after=True)
        estop_is(phone_page, "sending")
        assert len(released(phone_hub.bots)) == before
    finally:
        phone_hub.hub.send_signal(signal.SIGCONT)
    estop_is(phone_page, "confirmed")
    wait_released(phone_hub.bots, before + 1)
