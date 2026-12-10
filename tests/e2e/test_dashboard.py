import secrets

from playwright.sync_api import expect

LIVE_S = 10_000


def login(page, stack, token):
    page.goto(f"{stack.url}/dashboard/")
    page.fill("#token", token)
    page.click("button[type=submit]")


def test_page_loads_without_a_token(dashboard_stack, browser_page):
    reply = browser_page.goto(f"{dashboard_stack.url}/dashboard/")
    assert reply.status == 200
    expect(browser_page).to_have_title("Moonlight Control")
    expect(browser_page.locator("#token")).to_be_visible()
    expect(browser_page.locator("#board")).to_be_hidden()


def test_wrong_token_shows_an_error_and_is_not_kept(dashboard_stack, browser_page):
    login(browser_page, dashboard_stack, secrets.token_hex(32))
    expect(browser_page.locator("#error")).to_contain_text("Wrong token", timeout=LIVE_S)
    expect(browser_page.locator("#board")).to_be_hidden()
    assert browser_page.evaluate("sessionStorage.length") == 0


def test_right_token_streams_state_over_the_websocket(dashboard_stack, browser_page):
    sockets = []
    browser_page.on("websocket", lambda ws: sockets.append(ws))
    with browser_page.expect_websocket(timeout=LIVE_S):
        login(browser_page, dashboard_stack, dashboard_stack.token)
    expect(browser_page.locator("#bot-status")).to_have_text("ok", timeout=LIVE_S)
    expect(browser_page.locator("#updated")).not_to_have_text("never", timeout=LIVE_S)
    assert [s.url for s in sockets] == [f"{dashboard_stack.url.replace('http', 'ws')}/ws/state"]
    assert not sockets[0].is_closed()


def test_token_stays_in_session_storage_only(dashboard_stack, browser_page):
    page = browser_page
    login(page, dashboard_stack, dashboard_stack.token)
    expect(page.locator("#bot-status")).to_have_text("ok", timeout=LIVE_S)
    assert page.evaluate("sessionStorage.getItem('mlc.token')") == dashboard_stack.token
    assert page.evaluate("localStorage.length") == 0
    assert page.evaluate("document.cookie") == ""
    assert page.context.cookies() == []
    assert dashboard_stack.token not in page.url
    assert page.locator("#token").input_value() == ""
    page.reload()
    expect(page.locator("#bot-status")).to_have_text("ok", timeout=LIVE_S)
    page.click("#logout")
    expect(page.locator("#token")).to_be_visible()
    assert page.evaluate("sessionStorage.length") == 0


def test_token_never_reaches_a_url_or_a_log(dashboard_stack, browser_page):
    page = browser_page
    urls = []
    page.on("request", lambda request: urls.append(request.url))
    login(page, dashboard_stack, secrets.token_hex(32))
    expect(page.locator("#error")).to_be_visible(timeout=LIVE_S)
    page.press("#token", "Enter")
    login(page, dashboard_stack, dashboard_stack.token)
    expect(page.locator("#bot-status")).to_have_text("ok", timeout=LIVE_S)
    page.reload()
    expect(page.locator("#bot-status")).to_have_text("ok", timeout=LIVE_S)
    assert urls
    assert not [u for u in urls if dashboard_stack.token in u]
    assert not [line for line in page.console_lines if dashboard_stack.token in line]
    for log in dashboard_stack.logs:
        assert dashboard_stack.token not in log.read_text()
    assert "/dashboard/" in dashboard_stack.logs[1].read_text()


def test_new_tab_does_not_inherit_the_token(dashboard_stack, browser_page):
    login(browser_page, dashboard_stack, dashboard_stack.token)
    expect(browser_page.locator("#bot-status")).to_have_text("ok", timeout=LIVE_S)
    fresh = browser_page.context.browser.new_context().new_page()
    fresh.goto(f"{dashboard_stack.url}/dashboard/")
    expect(fresh.locator("#board")).to_be_hidden()
    assert fresh.evaluate("sessionStorage.length") == 0
    fresh.context.close()


def test_submit_without_javascript_keeps_the_token_out_of_the_url(dashboard_stack, browser_page):
    context = browser_page.context.browser.new_context(java_script_enabled=False)
    page = context.new_page()
    urls = []
    page.on("request", lambda request: urls.append(request.url))
    page.goto(f"{dashboard_stack.url}/dashboard/")
    page.fill("#token", dashboard_stack.token)
    page.locator("button[type=submit]").click(no_wait_after=True)
    page.wait_for_timeout(1000)
    assert not [u for u in urls if dashboard_stack.token in u]
    assert dashboard_stack.token not in page.url
    context.close()
