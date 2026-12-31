import json
import secrets

from e2e.test_dashboard_estop import (
    LIVE_S,
    estop_requests,
    expect_confirmed,
    login,
    released,
    wait_held,
    wait_released,
)
from e2e.test_dashboard_login_while_retrying import OTHER, SAVED, reload_while_away, submit
from e2e.test_estop_script_recovery import DROPPED, WORKER
from e2e.test_phone_app import (  # noqa: F401 - pytest fixtures
    WAIT_MS,
    WITHOUT_SW,
    connect_without_sw,
    phone_hub,
    phone_page,
)
from e2e.test_phone_token_script_lost import GONE_MS, RELOAD
from playwright.sync_api import expect

UNREACHABLE = "Agent unreachable. Trying again with the saved token."


def kill_agent(stack):
    stack.procs[-1].kill()
    stack.procs[-1].wait(5)


def reload_with_agent_killed(page, stack):
    login(page, stack)
    page.route("**/state", lambda route: route.abort(DROPPED))
    page.reload()
    expect(page.locator("#error")).to_contain_text("Agent does not answer.")
    kill_agent(stack)
    page.unroute("**/state")


def test_estop_works_after_failed_logins_while_the_agent_process_was_dead(
    firmware_stack, browser_page
):
    page = browser_page
    reload_with_agent_killed(page, firmware_stack)
    for typed in (OTHER, firmware_stack.token, OTHER):
        submit(page, typed)
        expect(page.locator("#error")).to_have_text(UNREACHABLE)
        assert page.evaluate(SAVED) == firmware_stack.token
    page.click("#estop")
    expect(page.locator("#estop-status")).to_have_text("E-STOP FAILED: agent unreachable")
    assert released(firmware_stack) == []
    firmware_stack.relaunch_agent()
    expect(page.locator("#bot-status")).to_have_text("ok", timeout=LIVE_S)
    sent = estop_requests(page)
    page.click("#estop")
    expect_confirmed(page)
    wait_released(firmware_stack, 1)
    assert [json.loads(r.post_data) for r in sent] == [{"cmd": "estop"}]


def test_a_saved_token_the_restarted_agent_refuses_is_forgotten_and_a_new_login_works(
    firmware_stack, browser_page
):
    page = browser_page
    reload_with_agent_killed(page, firmware_stack)
    submit(page, OTHER)
    expect(page.locator("#error")).to_have_text(UNREACHABLE)
    rotated = secrets.token_hex(32)
    firmware_stack.relaunch_agent(rotated)
    expect(page.locator("#error")).to_have_text(
        "Wrong token: the agent refused it.", timeout=LIVE_S
    )
    assert page.evaluate(SAVED) is None
    submit(page, rotated)
    expect(page.locator("#bot-status")).to_have_text("ok", timeout=LIVE_S)
    assert page.evaluate(SAVED) == rotated
    page.click("#estop")
    expect_confirmed(page)
    wait_released(firmware_stack, 1)


def test_a_login_that_succeeds_replaces_the_saved_token(firmware_stack, browser_page):
    page = browser_page
    state = reload_while_away(page, firmware_stack)
    rotated = secrets.token_hex(32)
    kill_agent(firmware_stack)
    firmware_stack.relaunch_agent(rotated)
    state.answers[rotated] = "real"

    def try_login():
        submit(page, rotated)
        page.wait_for_timeout(500)
        return page.evaluate(SAVED) == rotated

    assert any(try_login() for _ in range(20))
    expect(page.locator("#bot-status")).to_have_text("ok", timeout=LIVE_S)
    page.click("#estop")
    expect_confirmed(page)
    wait_released(firmware_stack, 1)


def test_estop_is_sent_with_the_saved_token_while_a_login_hangs(firmware_stack, browser_page):
    page = browser_page
    reload_while_away(page, firmware_stack)
    held = []
    page.unroute("**/state")
    page.route("**/state", lambda route: held.append(route))
    submit(page, OTHER)
    wait_held(page, held)
    assert OTHER in held[-1].request.headers["authorization"]
    sent = estop_requests(page)
    page.click("#estop")
    expect_confirmed(page)
    wait_released(firmware_stack, 1)
    assert sent[0].headers["authorization"] == f"Bearer {firmware_stack.token}"


def test_many_failed_logins_leave_one_retry_loop(firmware_stack, browser_page):
    page = browser_page
    state = reload_while_away(page, firmware_stack)
    for _ in range(5):
        submit(page, OTHER)
    expect(page.locator("#error")).to_have_text(UNREACHABLE)
    state.asked.clear()
    page.wait_for_timeout(4500)
    assert 2 <= len(state.asked) <= 5
    assert set(state.asked) == {firmware_stack.token}


def lose_token_script(page, phone, answer):
    connect_without_sw(page, phone)
    page.route("**/app/token.js", lambda route: route.abort(DROPPED))
    page.route("**/api/fleet", answer)
    page.goto(f"{phone.url}{WORKER}")


@WITHOUT_SW
def test_the_reload_advice_needs_refusals_in_a_row(
    phone_hub,  # noqa: F811
    phone_page,  # noqa: F811
):
    count = [0]

    def fleet(route):
        count[0] += 1
        if count[0] == 9:
            route.continue_()
        else:
            route.fulfill(status=401, json={"detail": "no"})

    lose_token_script(phone_page, phone_hub, fleet)
    expect(phone_page.locator("#hub-status")).to_have_text(RELOAD, timeout=GONE_MS)
    assert count[0] == 9 + 11


@WITHOUT_SW
def test_phone_estop_still_works_while_the_card_asks_for_a_reload(
    phone_hub,  # noqa: F811
    phone_page,  # noqa: F811
):
    before = len(released(phone_hub.bots))
    lose_token_script(
        phone_page, phone_hub, lambda route: route.fulfill(status=401, json={"detail": "no"})
    )
    expect(phone_page.locator("#hub-status")).to_have_text(RELOAD, timeout=GONE_MS)
    phone_page.click("#estop")
    expect_confirmed(phone_page)
    wait_released(phone_hub.bots, before + 1)
