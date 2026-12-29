import signal

import pytest
from e2e.test_dashboard_controls import bot_state, wait_for
from e2e.test_dashboard_estop import released, wait_released
from e2e.test_phone_app import (  # noqa: F401 - pytest fixtures
    WAIT_MS,
    WITHOUT_SW,
    connect_without_sw,
    count_posts,
    open_with_estop_script_held,
    phone_hub,
    phone_page,
)
from e2e.test_phone_sw_snapshot import (
    WORKER,
    assert_all_new,
    assert_all_old,
    install,
    open_page,
)
from playwright.sync_api import expect

EARLY = "shared/early_estop.js"
ESTOP = "shared/estop.js"
GUARD = "estop_guard.js"
NOT_LOADED = "the app did not load, nothing was sent"
CACHED_PATHS = """async () => {
  const cache = await caches.open("mlc-phone-shell");
  return (await cache.keys()).map((r) => new URL(r.url).pathname).sort();
}"""
CACHED_NEW_FILES = """async () => {
  const cache = await caches.open("mlc-phone-shell");
  const fresh = [];
  for (const r of await cache.matchAll())
    if (r.url.endsWith(".js") && (await r.text()).includes("__new")) fresh.push(r.url);
  return fresh;
}"""


def tap_and_confirm(page, phone):
    sent = count_posts(page)
    before = len(released(phone.bots))
    page.tap("#estop")
    expect(page.locator("#estop-bar")).to_have_attribute(
        "data-outcome", "confirmed", timeout=WAIT_MS
    )
    wait_released(phone.bots, before + 1)
    wait_for(lambda: bot_state(phone.bots) == "stopped", "the bot never stopped")
    assert len(sent) == 1


@pytest.mark.parametrize("answer", ["hold", "error", "none"])
def test_estop_releases_inputs_whichever_shell_version_is_served(
    phone_hub,  # noqa: F811
    phone_page,  # noqa: F811
    answer,
):
    update = install(phone_page, phone_hub)
    if answer != "none":
        update.answers["worker.js"] = answer
    open_page(phone_page, phone_hub)
    if answer == "none":
        assert_all_new(phone_page)
    else:
        assert_all_old(phone_page)
    expect(phone_page.locator("#card")).to_contain_text("live_mode off", timeout=WAIT_MS)
    tap_and_confirm(phone_page, phone_hub)


def test_a_hub_that_dies_in_the_middle_of_an_update_leaves_the_old_shell_whole(
    phone_hub,  # noqa: F811
    phone_page,  # noqa: F811
):
    update = install(phone_page, phone_hub)
    paths = phone_page.evaluate(CACHED_PATHS)
    assert f"/app/{GUARD}" in paths
    update.answers["worker.js"] = "hold"
    open_page(phone_page, phone_hub)
    update.held.pop().abort()
    phone_hub.hub.send_signal(signal.SIGKILL)
    phone_hub.hub.wait()
    phone_page.context.unroute_all()
    open_page(phone_page, phone_hub)
    assert_all_old(phone_page)
    assert phone_page.evaluate(CACHED_PATHS) == paths
    assert phone_page.evaluate(CACHED_NEW_FILES) == []


def test_two_open_pages_keep_their_own_version(phone_hub, phone_page):  # noqa: F811
    update = install(phone_page, phone_hub)
    update.answers["worker.js"] = "error"
    open_page(phone_page, phone_hub)
    update.answers.clear()
    second = phone_page.context.new_page()
    open_page(second, phone_hub)
    assert_all_new(second)
    assert_all_old(phone_page)
    late = phone_page.evaluate("directFetch('/app/shared/logs.js').then((reply) => reply.text())")
    assert "__new" not in late
    tap_and_confirm(phone_page, phone_hub)


@WITHOUT_SW
def test_an_early_tap_kept_for_an_estop_script_that_never_runs_ends_as_failed(
    phone_hub,  # noqa: F811
    phone_page,  # noqa: F811
):
    connect_without_sw(phone_page, phone_hub)
    held = []
    phone_page.route(f"**/{ESTOP}", lambda route: held.append(route))
    sent = count_posts(phone_page)
    before = len(released(phone_hub.bots))
    phone_page.goto(f"{phone_hub.url}{WORKER}", wait_until="commit")
    expect(phone_page.locator("#estop")).to_be_visible(timeout=WAIT_MS)
    wait_for(lambda: phone_page.wait_for_timeout(50) or held, "estop.js was never requested")
    phone_page.tap("#estop", no_wait_after=True)
    expect(phone_page.locator("#estop-status")).to_contain_text("not sent yet")
    held[0].fulfill(status=200, content_type="text/javascript", body="")
    expect(phone_page.locator("#estop-status")).to_contain_text(NOT_LOADED, timeout=WAIT_MS)
    expect(phone_page.locator("#estop-bar")).to_have_attribute("data-outcome", "failed")
    assert sent == []
    assert len(released(phone_hub.bots)) == before


@WITHOUT_SW
def test_a_missing_guard_never_breaks_a_working_estop(phone_hub, phone_page):  # noqa: F811
    connect_without_sw(phone_page, phone_hub)
    phone_page.route(f"**/{GUARD}", lambda route: route.abort())
    phone_page.goto(f"{phone_hub.url}{WORKER}")
    expect(phone_page.locator("#estop-status")).to_have_text("Ready", timeout=WAIT_MS)
    tap_and_confirm(phone_page, phone_hub)


@WITHOUT_SW
def test_the_warning_is_no_dead_end_when_no_script_loads(phone_hub, phone_page):  # noqa: F811
    connect_without_sw(phone_page, phone_hub)

    def kill_hub_first(route):
        phone_hub.hub.kill()
        phone_hub.hub.wait()
        route.continue_()

    phone_page.route("**/app/**/*.js", kill_hub_first)
    phone_page.route("**/app/*.js", kill_hub_first)
    sent = count_posts(phone_page)
    phone_page.goto(f"{phone_hub.url}{WORKER}")
    phone_page.wait_for_load_state("load")
    assert phone_page.evaluate("typeof relayPath") == "undefined"
    phone_page.tap("#estop")
    unsent = phone_page.locator("#estop-unsent")
    expect(unsent).to_be_visible()
    expect(unsent).to_contain_text("E-STOP FAILED")
    assert sent == []
    expect(unsent).to_contain_text("eload the page")


@WITHOUT_SW
def test_following_the_reload_advice_gets_the_estop_through(phone_hub, phone_page):  # noqa: F811
    connect_without_sw(phone_page, phone_hub)
    phone_page.route("**/app/**/*.js", lambda route: route.abort())
    phone_page.route("**/app/*.js", lambda route: route.abort())
    before = len(released(phone_hub.bots))
    phone_page.goto(f"{phone_hub.url}{WORKER}")
    assert phone_page.evaluate("typeof relayPath") == "undefined"
    phone_page.tap("#estop")
    expect(phone_page.locator("#estop-unsent")).to_contain_text(
        "If this message stays for 10 seconds, reload the page and tap again"
    )
    assert len(released(phone_hub.bots)) == before
    phone_page.unroute_all()
    phone_page.reload()
    expect(phone_page.locator("#estop-status")).to_have_text("Ready", timeout=WAIT_MS)
    expect(phone_page.locator("#estop-unsent")).to_have_count(0)
    tap_and_confirm(phone_page, phone_hub)


@WITHOUT_SW
@pytest.mark.parametrize("size", [(320, 568), (667, 375)])
def test_the_whole_warning_fits_a_small_phone_and_leaves_estop_free(
    phone_hub,  # noqa: F811
    phone_page,  # noqa: F811
    size,
):
    phone_page.set_viewport_size({"width": size[0], "height": size[1]})
    held = open_with_estop_script_held(phone_page, phone_hub, [EARLY])
    phone_page.tap("#estop", no_wait_after=True)
    warning = phone_page.locator("#estop-unsent")
    expect(warning).to_be_visible()
    expect(warning).to_be_in_viewport(ratio=1)
    box = warning.bounding_box()
    assert box["y"] + box["height"] <= phone_page.locator("#estop").bounding_box()["y"]
    assert warning.evaluate("(e) => e.scrollHeight <= e.clientHeight")
    held[0].continue_()
    expect(phone_page.locator("#estop-bar")).to_have_attribute(
        "data-outcome", "confirmed", timeout=WAIT_MS
    )
