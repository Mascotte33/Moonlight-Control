import pytest
from e2e.conftest import run_stack
from e2e.test_dashboard_controls import wait_for
from e2e.test_dashboard_estop import bot_state, released, wait_released
from e2e.test_phone_app import (  # noqa: F401 - pytest fixtures
    STALE_MS,
    WAIT_MS,
    WITHOUT_SW,
    open_worker,
    phone_hub,
    phone_page,
)
from e2e.test_phone_worker_look_a import (
    assert_estop_under_the_finger,
    assert_readable,
    fleet_row,
    last_line_gap,
    open_with,
    scroll_to,
)
from playwright.sync_api import expect

DIMMED = "grayscale(1) brightness(0.4)"


@pytest.fixture
def firmware_stack(request):
    yield from run_stack(firmware=True, scenario=getattr(request, "param", "hunt"))


def fail_both_sends(page):
    page.route("**/api/worker/command?*", lambda route: route.abort())
    page.tap("#stop")
    expect(page.locator("#control-retry")).to_be_visible(timeout=WAIT_MS)
    page.tap("#estop")
    expect(page.locator("#estop-retry")).to_be_visible(timeout=WAIT_MS)


@pytest.mark.parametrize("size", [(320, 568), (667, 375), (430, 932)])
def test_estop_and_retry_work_on_other_phone_sizes_with_both_failures_shown(
    phone_hub,  # noqa: F811
    phone_page,  # noqa: F811
    size,
):
    phone_hub.bots.log_file.write_text("\n".join(f"line {n}" for n in range(100)) + "\n")
    phone_page.set_viewport_size({"width": size[0], "height": size[1]})
    open_worker(phone_page, phone_hub)
    expect(phone_page.locator("#log-lines")).to_contain_text("line 99", timeout=WAIT_MS)
    fail_both_sends(phone_page)
    for share in (0, 0.5, 1):
        scroll_to(phone_page, share)
        assert_estop_under_the_finger(phone_page)
    assert last_line_gap(phone_page) > 0
    assert phone_page.evaluate("document.documentElement.scrollWidth") <= size[0]
    assert_readable(phone_page)
    expect(phone_page.locator("#estop-status")).to_contain_text("FAILED")
    expect(phone_page.locator("#estop-retry")).to_be_in_viewport(ratio=1)
    expect(phone_page.locator("#control-retry")).to_be_in_viewport(ratio=1)
    phone_page.unroute("**/api/worker/command?*")
    before = len(released(phone_hub.bots))
    phone_page.tap("#estop-retry")
    expect(phone_page.locator("#estop-bar")).to_have_attribute(
        "data-outcome", "confirmed", timeout=WAIT_MS
    )
    wait_released(phone_hub.bots, before + 1)
    wait_for(lambda: bot_state(phone_hub.bots) == "stopped", "bot never stopped")


@WITHOUT_SW
def test_a_missing_bar_space_script_costs_neither_estop_nor_the_last_line(phone_hub, phone_page):  # noqa: F811
    phone_hub.bots.log_file.write_text("\n".join(f"line {n}" for n in range(100)) + "\n")
    blocked = []
    phone_page.route("**/bar_space.js", lambda route: (blocked.append(1), route.abort()))
    open_worker(phone_page, phone_hub)
    expect(phone_page.locator("#log-lines")).to_contain_text("line 99", timeout=WAIT_MS)
    assert blocked
    assert phone_page.evaluate("document.body.style.getPropertyValue('--bar')") == ""
    phone_page.evaluate("scrollTo(0, document.documentElement.scrollHeight)")
    phone_page.wait_for_function(
        "scrollY > 0 && scrollY + innerHeight >= document.documentElement.scrollHeight - 1"
    )
    assert last_line_gap(phone_page) > 0
    assert_estop_under_the_finger(phone_page)
    before = len(released(phone_hub.bots))
    phone_page.tap("#estop")
    expect(phone_page.locator("#estop-bar")).to_have_attribute(
        "data-outcome", "confirmed", timeout=WAIT_MS
    )
    wait_released(phone_hub.bots, before + 1)


@pytest.mark.parametrize(
    ("victim", "kind", "word"),
    [(0, "stale", "STALE"), (1, "unreachable", "UNREACHABLE")],
    ids=["bot", "agent"],
)
def test_a_really_dead_process_dims_the_picture_and_estop_says_failed(
    phone_hub,  # noqa: F811
    phone_page,  # noqa: F811
    victim,
    kind,
    word,
):
    open_worker(phone_page, phone_hub)
    picture = phone_page.locator("#screenshot-img")
    expect(picture).to_have_css("filter", "none")
    phone_hub.bots.procs[victim].kill()
    expect(phone_page.locator("#card")).to_have_attribute("data-kind", kind, timeout=STALE_MS)
    expect(phone_page.locator('#card [data-field="state"]')).to_have_text(word)
    expect(phone_page.locator('#card [data-field="live"]')).to_have_text("live_mode unknown")
    expect(picture).to_have_css("filter", DIMMED)
    phone_page.tap("#estop")
    expect(phone_page.locator("#estop-bar")).to_have_attribute(
        "data-outcome", "failed", timeout=WAIT_MS
    )
    expect(phone_page.locator("#estop-retry")).to_be_visible()
    assert_estop_under_the_finger(phone_page)
    assert_readable(phone_page)


@pytest.mark.parametrize("status", ["stale", "unreachable"])
def test_live_mode_is_never_claimed_for_a_worker_that_went_quiet(phone_hub, phone_page, status):  # noqa: F811
    open_with(phone_page, phone_hub, fleet_row(status=status, live_mode=True))
    expect(phone_page.locator("#card")).to_have_attribute("data-kind", status, timeout=WAIT_MS)
    expect(phone_page.locator('#card [data-field="live"]')).to_have_text("live_mode unknown")
    expect(phone_page.locator("#screenshot-img")).to_have_css("filter", DIMMED)


@pytest.mark.parametrize("firmware_stack", ["arduino_lost", "low_hp"], indirect=True)
def test_the_screen_and_estop_hold_in_fault_scenarios(phone_hub, phone_page):  # noqa: F811
    phone_page.goto(f"{phone_hub.url}/app/")
    phone_page.evaluate("(t) => localStorage.setItem('mlc.token', t)", phone_hub.token)
    phone_page.goto(f"{phone_hub.url}/app/worker.html?worker=bot%2Fa%20%26%20b")
    expect(phone_page.locator("#card")).not_to_have_attribute("data-kind", "stale", timeout=WAIT_MS)
    expect(phone_page.locator('#card [data-field="live"]')).to_have_text("live_mode off")
    assert_estop_under_the_finger(phone_page)
    phone_page.tap("#estop")
    expect(phone_page.locator("#estop-bar")).not_to_have_attribute(
        "data-outcome", "sending", timeout=WAIT_MS
    )
    expect(phone_page.locator("#estop-bar")).not_to_have_attribute("data-outcome", "idle")
    wait_for(lambda: bot_state(phone_hub.bots) == "stopped", "bot never stopped")
    assert_readable(phone_page)
