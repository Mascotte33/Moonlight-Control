import pytest
from e2e.test_dashboard_estop import released
from e2e.test_estop_script_recovery import EARLY, WORKER
from e2e.test_phone_app import (  # noqa: F401 - pytest fixtures
    WAIT_MS,
    WITHOUT_SW,
    connect_without_sw,
    count_posts,
    phone_hub,
    phone_page,
)
from playwright.sync_api import expect

LOADING = "Problem: the app is still loading its token"
RELOAD = "Problem: the app could not load its token, reload the page"
SAVED = "localStorage.getItem('mlc.token')"
GONE_MS = 30_000


def ran_badly(tab):
    tab.route(
        "**/app/token.js",
        lambda route: route.fulfill(content_type="text/javascript", body="throw new Error('x')"),
    )


def never_asked_again(tab):
    for name in (EARLY, "token.js"):
        tab.route(f"**/{name}", lambda route: route.abort())


def open_with_refused_token(page, phone, lose):
    connect_without_sw(page, phone)
    old = "w" * 64
    page.goto("about:blank")
    tab = page.context.new_page()
    tab.route("**/app/no-token", lambda route: route.fulfill(content_type="text/html", body="x"))
    tab.goto(f"{phone.url}/app/no-token")
    tab.evaluate("old => localStorage.setItem('mlc.token', old)", old)
    lose(tab)
    asked = []
    tab.on("request", lambda r: asked.append(r.url) if r.url.endswith("/api/fleet") else None)
    sent = count_posts(tab)
    tab.goto(f"{phone.url}{WORKER}")
    return tab, old, asked, sent


@WITHOUT_SW
@pytest.mark.parametrize("lose", [ran_badly, never_asked_again])
def test_a_token_script_that_never_comes_back_asks_for_a_reload(
    phone_hub,  # noqa: F811
    phone_page,  # noqa: F811
    lose,
):
    before = len(released(phone_hub.bots))
    tab, old, asked, sent = open_with_refused_token(phone_page, phone_hub, lose)
    expect(tab.locator("#hub-status")).to_have_text(LOADING, timeout=WAIT_MS)
    expect(tab.locator("#hub-status")).to_have_text(RELOAD, timeout=GONE_MS)
    expect(tab.locator("#card")).to_have_attribute("data-kind", "stale")
    expect(tab.locator("#card")).to_contain_text("reload the page")
    count = len(asked)
    tab.wait_for_timeout(5000)
    assert 1 <= len(asked) - count <= 3
    expect(tab.locator("#hub-status")).to_have_text(RELOAD)
    assert tab.evaluate(SAVED) == old
    assert sent == []
    assert len(released(phone_hub.bots)) == before
    tab.unroute_all()
    tab.reload()
    expect(tab.locator("#card")).to_contain_text("the hub refused the token (401)", timeout=WAIT_MS)
    assert tab.evaluate(SAVED) is None


@WITHOUT_SW
def test_the_card_still_recovers_after_it_asked_for_a_reload(
    phone_hub,  # noqa: F811
    phone_page,  # noqa: F811
):
    connect_without_sw(phone_page, phone_hub)
    tab = phone_page.context.new_page()
    down = [True]
    tab.route(
        "**/app/token.js",
        lambda route: route.abort() if down[0] else route.continue_(),
    )
    tab.goto(f"{phone_hub.url}{WORKER}")
    expect(tab.locator("#hub-status")).to_have_text(RELOAD, timeout=GONE_MS)
    assert tab.evaluate(SAVED) == phone_hub.token
    down[0] = False
    expect(tab.locator("#card")).to_have_attribute("data-kind", "running", timeout=WAIT_MS)
    expect(tab.locator("#hub-status")).to_be_hidden()
