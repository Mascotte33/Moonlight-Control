import time

import pytest
from e2e.test_dashboard_estop import bot_state, released, wait_released
from e2e.test_phone_app import (  # noqa: F401 - pytest fixtures
    WAIT_MS,
    WITHOUT_SW,
    count_posts,
    freeze_clock,
    open_list,
    phone_hub,
    phone_page,
    tick,
    tick_until_shown,
    worker_row,
)
from e2e.test_phone_stop_all import (  # noqa: F401 - pytest fixtures
    NAMES,
    answer_commands,
    bots,
    connect,
    expect_not_all_stopped,
    expect_outcome,
    fleet,
    lines,
    live_mode,
    note,
    ordered,
    resume,
    status,
    stop_all_confirmed,
    worker_in,
)
from playwright.sync_api import expect


def leave_the_list(page, how):
    if how == "forget":
        page.tap("#forget")
    else:
        page.route("**/api/fleet", lambda route: route.fulfill(status=401, json={}))
        tick(page, 5)
    expect(page.locator("#login")).to_be_visible()


def test_forgetting_the_token_names_a_real_bot_that_runs_again(bots, tmp_path, phone_page):  # noqa: F811
    with fleet(bots, {}, tmp_path) as phone:
        connect(phone_page, phone, 2)
        before = [len(released(bot)) for bot in bots]
        phone_page.tap("#stop-all")
        expect_outcome(phone_page, "confirmed")
        for bot, count in zip(bots, before, strict=True):
            wait_released(bot, count + 1)
        resume(bots[1])
        expect(lines(phone_page, "active")).to_contain_text(NAMES[1], timeout=WAIT_MS)
        posts = count_posts(phone_page)
        phone_page.tap("#forget")
        expect(phone_page.locator("#error")).to_have_text(
            f"STOP ALL not confirmed for: {NAMES[1]}."
        )
        assert [url for url in posts if "command" in url] == []
        assert bot_state(bots[1]) != "stopped"
        assert [live_mode(bot) for bot in bots] == [False, False]


@WITHOUT_SW
@pytest.mark.parametrize("how", ["forget", "401"])
def test_the_token_screen_names_every_unconfirmed_worker_once(phone_hub, phone_page, how):  # noqa: F811
    rows = [worker_row(name, bot_state="stopped") for name in ["fine", "again", "waits", "fails"]]
    open_list(phone_page, phone_hub, rows)

    def answer(route):
        if worker_in(route) != "waits":
            route.fulfill(json={"ok": worker_in(route) != "fails"})

    answer_commands(phone_page, answer)
    freeze_clock(phone_page)
    phone_page.tap("#stop-all")
    expect(lines(phone_page, "stopped")).to_have_count(2)
    expect(lines(phone_page, "failed")).to_have_count(1)
    rows[1] = worker_row("again")
    rows.append(worker_row("new"))
    tick_until_shown(phone_page, lines(phone_page, "active"), 2)
    expect(lines(phone_page, "active")).to_have_count(1)
    expect(lines(phone_page, "unsent")).to_have_count(1)
    expect(lines(phone_page, "sending")).to_have_count(1)
    posts = count_posts(phone_page)
    if how == "forget":
        phone_page.tap("#forget")
    else:
        phone_page.unroute("**/api/fleet")
        phone_page.route("**/api/fleet", lambda route: route.fulfill(status=401, json={}))
        tick_until_shown(phone_page, phone_page.locator("#login"), 2)
    error = phone_page.locator("#error")
    expect(error).to_contain_text("STOP ALL not confirmed for: fails, again, new, waits.")
    expect(error).not_to_contain_text("fine")
    assert [url for url in posts if "command" in url] == []


@WITHOUT_SW
@pytest.mark.parametrize("how", ["forget", "401"])
def test_the_token_screen_is_quiet_once_every_worker_is_stopped(phone_hub, phone_page, how):  # noqa: F811
    rows = [worker_row(name, bot_state="stopped") for name in "ab"]
    open_list(phone_page, phone_hub, rows)
    stop_all_confirmed(phone_page)
    rows[1] = worker_row("b")
    rows.append(worker_row("new", bot_state="stopped"))
    tick(phone_page, 5)
    expect_not_all_stopped(phone_page, "1 of 3")
    rows[1] = worker_row("b", bot_state="stopped")
    tick(phone_page, 3)
    phone_page.tap("#stop-all")
    expect_outcome(phone_page, "confirmed")
    leave_the_list(phone_page, how)
    expect(phone_page.locator("#error")).not_to_contain_text("STOP ALL")


@WITHOUT_SW
def test_a_new_login_after_the_warning_starts_clean_and_sends_nothing(phone_hub, phone_page):  # noqa: F811
    rows = [worker_row("a", bot_state="stopped")]
    open_list(phone_page, phone_hub, rows)
    stop_all_confirmed(phone_page)
    rows.append(worker_row("new"))
    tick(phone_page, 5)
    phone_page.tap("#forget")
    expect(phone_page.locator("#error")).to_have_text("STOP ALL not confirmed for: new.")
    posts = count_posts(phone_page)
    phone_page.fill("#token", phone_hub.token)
    phone_page.tap("#login button")
    expect(phone_page.locator("#fleet .card")).to_have_count(2, timeout=WAIT_MS)
    tick(phone_page, 5)
    expect(phone_page.locator("#error")).to_be_hidden()
    expect(note(phone_page)).to_be_hidden()
    assert posts == []


@WITHOUT_SW
@pytest.mark.parametrize("stall_ms", [0, 6000])
def test_a_worker_clock_behind_delays_running_again_by_that_much(phone_hub, phone_page, stall_ms):  # noqa: F811
    rows = [worker_row(name, bot_state="stopped") for name in "ab"]
    open_list(phone_page, phone_hub, rows)
    freeze_clock(phone_page)
    stop_all_confirmed(phone_page)
    rows[1] = worker_row("b", state_age_s=12)
    tick(phone_page, 8)
    phone_page.wait_for_timeout(stall_ms)
    expect_outcome(phone_page, "confirmed")
    tick_until_shown(phone_page, lines(phone_page, "active"), 10)
    expect(lines(phone_page, "active")).to_contain_text("b: running again")
    expect_not_all_stopped(phone_page, "1 of 2")


@WITHOUT_SW
def test_a_worker_clock_ahead_does_not_make_an_old_answer_new(phone_hub, phone_page):  # noqa: F811
    rows = [worker_row("a")]
    open_list(phone_page, phone_hub, rows)
    held = []
    phone_page.route("**/api/fleet", lambda route: held.append(route))
    tick(phone_page, 4)
    assert len(held) == 1
    stop_all_confirmed(phone_page)
    held[0].fulfill(json={"workers": [worker_row("a", state_age_s=-30)]})
    tick(phone_page, 4)
    assert len(held) == 2
    expect_outcome(phone_page, "confirmed")


@WITHOUT_SW
def test_the_last_worker_is_named_after_rows_with_no_state(phone_hub, phone_page):  # noqa: F811
    rows = [worker_row(name, bot_state="stopped") for name in "abcd"]
    open_list(phone_page, phone_hub, rows)
    stop_all_confirmed(phone_page)
    rows[0] = worker_row("a", status="unreachable", bot_state=None, state_age_s=None)
    rows[1] = worker_row("b", state_age_s=None)
    rows[3] = worker_row("d")
    tick(phone_page, 5)
    expect(lines(phone_page, "active")).to_have_count(1)
    expect(lines(phone_page, "active")).to_contain_text("d: running again")
    expect_not_all_stopped(phone_page, "3 of 4")


@WITHOUT_SW
def test_a_good_retry_does_not_hide_a_worker_running_again(phone_hub, phone_page):  # noqa: F811
    rows = [worker_row(name, bot_state="stopped") for name in "ab"]
    open_list(phone_page, phone_hub, rows)
    answer_commands(phone_page, lambda route: route.fulfill(json={"ok": worker_in(route) == "a"}))
    phone_page.tap("#stop-all")
    expect(lines(phone_page, "failed")).to_have_count(1)
    rows[0] = worker_row("a")
    tick(phone_page, 5)
    expect(lines(phone_page, "active")).to_have_count(1)
    posts = count_posts(phone_page)
    answer_commands(phone_page, lambda route: route.fulfill(json={"ok": True}))
    phone_page.tap("#stop-retry")
    expect(lines(phone_page, "stopped")).to_have_text(["b: stopped"])
    expect_not_all_stopped(phone_page, "1 of 2")
    assert ordered(posts) == ["b"]


@WITHOUT_SW
def test_a_lost_hub_keeps_the_result_and_sends_nothing(phone_hub, phone_page):  # noqa: F811
    open_list(phone_page, phone_hub, [worker_row("a", bot_state="stopped")])
    stop_all_confirmed(phone_page)
    posts = count_posts(phone_page)
    phone_page.route("**/api/fleet", lambda route: route.abort())
    tick(phone_page, 5)
    expect(phone_page.locator("#hub-status")).to_contain_text("the hub is unreachable")
    expect_outcome(phone_page, "confirmed")
    expect(status(phone_page)).to_contain_text("All stopped")
    assert posts == []


@WITHOUT_SW
def test_a_stalled_runner_does_not_time_out_a_waiting_stop(phone_hub, phone_page):  # noqa: F811
    rows = [worker_row(name, bot_state="stopped") for name in ["again", "waits"]]
    open_list(phone_page, phone_hub, rows)

    def answer(route):
        if worker_in(route) != "waits":
            route.fulfill(json={"ok": True})

    answer_commands(phone_page, answer)
    freeze_clock(phone_page)
    phone_page.tap("#stop-all")
    expect(lines(phone_page, "stopped")).to_have_count(1)
    started = time.monotonic()
    phone_page.wait_for_timeout(6000)
    assert time.monotonic() - started > 5
    expect(lines(phone_page, "sending")).to_have_text(["waits: waiting"])
    rows[0] = worker_row("again")
    rows.append(worker_row("new"))
    tick_until_shown(phone_page, lines(phone_page, "active"), 2)
    expect(lines(phone_page, "sending")).to_have_text(["waits: waiting"])
    tick(phone_page, 5)
    expect(lines(phone_page, "failed")).to_have_text(["waits: FAILED, no answer in time"])
    expect(lines(phone_page, "active")).to_contain_text("again: running again")
    expect(lines(phone_page, "unsent")).to_have_text(["new: no stop was sent"])
    expect(status(phone_page)).to_contain_text("STOP ALL FAILED for 1: 0 of 3 stopped")
    phone_page.tap("#forget")
    expect(phone_page.locator("#error")).to_have_text(
        "STOP ALL not confirmed for: waits, again, new."
    )
