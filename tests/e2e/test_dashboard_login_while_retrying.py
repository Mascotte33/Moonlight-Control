import pytest
from e2e.test_dashboard_estop import LIVE_S, expect_confirmed, login, wait_released
from e2e.test_estop_script_recovery import DROPPED, SETTLE_MS
from playwright.sync_api import expect

SAVED = "sessionStorage.getItem('mlc.token')"
OTHER = "w" * 64


class State:
    def __init__(self, page):
        self.answers = {}
        self.default = "dropped"
        self.asked = []
        page.route("**/state", self.answer)

    def answer(self, route):
        token = route.request.headers["authorization"].removeprefix("Bearer ")
        self.asked.append(token)
        how = self.answers.get(token, self.default)
        if how == "dropped":
            route.abort(DROPPED)
        elif how == "real":
            route.continue_()
        else:
            route.fulfill(status=how, json={"detail": "no"})


def reload_while_away(page, stack):
    login(page, stack)
    state = State(page)
    page.reload()
    expect(page.locator("#error")).to_contain_text("Agent does not answer.")
    return state


def submit(page, token):
    page.fill("#token", token)
    page.click("button[type=submit]")


@pytest.mark.parametrize("typed", ["same", "other"])
@pytest.mark.parametrize(
    ("answer", "text"), [("dropped", "Agent unreachable."), (503, "Agent error 503.")]
)
def test_a_login_while_the_agent_is_away_keeps_the_saved_token(
    firmware_stack, browser_page, answer, text, typed
):
    page = browser_page
    state = reload_while_away(page, firmware_stack)
    state.default = answer
    submit(page, firmware_stack.token if typed == "same" else OTHER)
    expect(page.locator("#error")).to_have_text(f"{text} Trying again with the saved token.")
    assert page.evaluate(SAVED) == firmware_stack.token
    page.click("#estop")
    expect_confirmed(page)
    wait_released(firmware_stack, 1)
    state.default = "real"
    expect(page.locator("#board")).to_be_visible(timeout=LIVE_S)
    assert state.asked[-1] == firmware_stack.token


def test_a_refused_other_token_keeps_the_saved_one_and_connects_with_it(
    firmware_stack, browser_page
):
    page = browser_page
    state = reload_while_away(page, firmware_stack)
    state.answers[OTHER] = "real"
    submit(page, OTHER)
    expect(page.locator("#error")).to_have_text(
        "Wrong token: the agent refused it. Trying again with the saved token."
    )
    assert page.evaluate(SAVED) == firmware_stack.token
    state.default = "real"
    expect(page.locator("#board")).to_be_visible(timeout=LIVE_S)
    page.click("#estop")
    expect_confirmed(page)
    wait_released(firmware_stack, 1)


def test_typing_the_saved_token_again_forgets_it_when_the_agent_refuses_it(
    firmware_stack, browser_page
):
    page = browser_page
    state = reload_while_away(page, firmware_stack)
    state.answers[firmware_stack.token] = 401
    submit(page, firmware_stack.token)
    expect(page.locator("#error")).to_have_text("Wrong token: the agent refused it.")
    assert page.evaluate(SAVED) is None
    count = len(state.asked)
    page.wait_for_timeout(SETTLE_MS)
    assert len(state.asked) == count


@pytest.mark.parametrize(
    ("answer", "text"),
    [
        ("dropped", "Agent unreachable."),
        (503, "Agent error 503."),
        (401, "Wrong token: the agent refused it."),
    ],
)
def test_a_failed_first_login_stores_nothing_and_does_not_retry(
    firmware_stack, browser_page, answer, text
):
    page = browser_page
    state = State(page)
    state.default = answer
    page.goto(f"{firmware_stack.url}/dashboard/")
    submit(page, firmware_stack.token)
    expect(page.locator("#error")).to_have_text(text)
    page.wait_for_timeout(SETTLE_MS)
    assert page.evaluate(SAVED) is None
    assert len(state.asked) == 1
