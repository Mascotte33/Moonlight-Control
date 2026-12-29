import pytest
from e2e.test_dashboard_estop import released
from e2e.test_phone_app import (  # noqa: F401 - pytest fixtures
    WAIT_MS,
    WITHOUT_SW,
    assert_fits,
    connect_without_sw,
    count_posts,
    open_with_estop_script_held,
    phone_hub,
    phone_page,
)
from playwright.sync_api import expect

WORKER = "/app/worker.html?worker=bot%2Fa%20%26%20b"
EARLY = "shared/early_estop.js"
NOT_LOADED = "the app did not load, nothing was sent"


@WITHOUT_SW
def test_the_bar_says_the_app_did_not_load_without_a_tap(phone_hub, phone_page):  # noqa: F811
    held = open_with_estop_script_held(phone_page, phone_hub, [EARLY])
    sent = count_posts(phone_page)
    before = len(released(phone_hub.bots))
    held[0].abort()
    expect(phone_page.locator("#estop-status")).to_contain_text(NOT_LOADED, timeout=WAIT_MS)
    expect(phone_page.locator("#estop-bar")).to_have_attribute("data-outcome", "failed")
    phone_page.tap("#estop")
    unsent = phone_page.locator("#estop-unsent")
    expect(unsent).to_contain_text("E-STOP FAILED: not sent, the app did not load")
    expect(unsent).to_contain_text("Reload the page and tap again")
    assert_fits(phone_page)
    assert sent == []
    assert len(released(phone_hub.bots)) == before


@WITHOUT_SW
def test_the_warning_asks_to_reload_only_once_the_tap_cannot_be_sent(phone_hub, phone_page):  # noqa: F811
    held = open_with_estop_script_held(phone_page, phone_hub, [EARLY])
    phone_page.tap("#estop", no_wait_after=True)
    unsent = phone_page.locator("#estop-unsent")
    expect(unsent).to_be_visible()
    expect(unsent).to_contain_text("Keep this page open")
    expect(unsent).not_to_contain_text("Reload")
    held[0].abort()
    expect(unsent).to_contain_text("Reload the page and tap again", timeout=WAIT_MS)
    expect(unsent).not_to_contain_text("Keep this page open")
    expect(unsent).to_be_visible()


@WITHOUT_SW
@pytest.mark.parametrize("broken", [[], [EARLY]])
@pytest.mark.parametrize("body", ["", "function ("])
def test_an_estop_script_that_arrives_but_does_not_run_is_reported(
    phone_hub,  # noqa: F811
    phone_page,  # noqa: F811
    broken,
    body,
):
    connect_without_sw(phone_page, phone_hub)
    phone_page.route(
        "**/shared/estop.js",
        lambda route: route.fulfill(status=200, content_type="text/javascript", body=body),
    )
    for name in broken:
        phone_page.route(f"**/app/{name}", lambda route: route.abort())
    phone_page.goto(f"{phone_hub.url}{WORKER}")
    expect(phone_page.locator("#estop-status")).to_contain_text(NOT_LOADED, timeout=WAIT_MS)
    if body:
        assert len(phone_page.problems) == 1
        phone_page.problems.clear()
