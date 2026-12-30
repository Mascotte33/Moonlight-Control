import secrets
import socket
import threading
import time
from contextlib import ExitStack, contextmanager

import httpx
import pytest
from e2e.conftest import run_stack
from e2e.test_dashboard_estop import bot_state, released, wait_released
from e2e.test_phone_app import (  # noqa: F401 - pytest fixtures
    WAIT_MS,
    WITHOUT_SW,
    Phone,
    a_picture,
    asked,
    assert_fits,
    card,
    count_posts,
    freeze_clock,
    open_list,
    phone_hub,
    phone_page,
    picture_of,
    running_hub,
    tick,
    tick_until_shown,
    worker_row,
)
from own_port import closed_port
from playwright.sync_api import expect

NAMES = ["bot/a & b", "second"]
HANGING = 8


@contextmanager
def hanging_agent():
    listener = socket.create_server(("127.0.0.1", 0))
    received = []

    def read(raw):
        try:
            while data := raw.recv(65536):
                received.append(data)
        except OSError:
            pass

    def accept():
        while True:
            try:
                raw, _ = listener.accept()
            except OSError:
                return
            threading.Thread(target=read, args=(raw,), daemon=True).start()

    threading.Thread(target=accept, daemon=True).start()
    try:
        yield f"127.0.0.1:{listener.getsockname()[1]}", received
    finally:
        listener.close()


@pytest.fixture
def bots():
    token = secrets.token_hex(32)
    with ExitStack() as stack:
        both = []
        for _ in NAMES:
            bot = stack.enter_context(
                contextmanager(run_stack)(firmware=True, agent_extra={"MLC_TOKEN": token})
            )
            bot.token = token
            both.append(bot)
        yield both


def workers_of(bots):
    return {n: b.url.removeprefix("http://") for n, b in zip(NAMES, bots, strict=True)}


@contextmanager
def fleet(bots, extra, tmp_path):
    with running_hub(extra | workers_of(bots), bots[0].token, tmp_path) as (url, token, proc):
        yield Phone(url, token, bots, proc)


def log_in(page, phone):
    page.goto(f"{phone.url}/app/")
    page.fill("#token", phone.token)
    page.tap("#login button")


def connect(page, phone, count):
    log_in(page, phone)
    expect(page.locator("#fleet .card")).to_have_count(count, timeout=WAIT_MS)


def note(page):
    return page.locator("#stop-note")


def status(page):
    return page.locator("#stop-status")


def lines(page, state):
    return page.locator(f'#stop-results [data-state="{state}"]')


def expect_outcome(page, outcome):
    expect(note(page)).to_have_attribute("data-outcome", outcome, timeout=WAIT_MS)


def live_mode(bot):
    reply = httpx.get(f"{bot.url}/state", headers={"Authorization": f"Bearer {bot.token}"})
    return reply.json()["snapshot"]["bot"]["live_mode"]


def ordered(posts):
    return sorted(httpx.URL(url).params["worker"] for url in posts)


def answer_commands(page, reply):
    page.route("**/api/worker/command?*", reply)


def worker_in(route):
    return httpx.URL(route.request.url).params["worker"]


def test_one_tap_stops_every_worker_and_releases_all_inputs(bots, tmp_path, phone_page):  # noqa: F811
    with fleet(bots, {}, tmp_path) as phone:
        connect(phone_page, phone, 2)
        expect(note(phone_page)).to_be_hidden()
        bodies = []
        phone_page.on(
            "request", lambda r: bodies.append(r.post_data_json) if r.method == "POST" else None
        )
        posts = count_posts(phone_page)
        before = [len(released(bot)) for bot in bots]
        phone_page.tap("#stop-all")
        expect_outcome(phone_page, "confirmed")
        expect(status(phone_page)).to_contain_text("All stopped")
        expect(lines(phone_page, "stopped")).to_have_text([f"{name}: stopped" for name in NAMES])
        expect(phone_page.locator("#stop-retry")).to_be_hidden()
        for bot, count in zip(bots, before, strict=True):
            wait_released(bot, count + 1)
        for index in range(2):
            expect(card(phone_page, index)).to_have_attribute(
                "data-kind", "stopped", timeout=WAIT_MS
            )
        assert [bot_state(bot) for bot in bots] == ["stopped", "stopped"]
        assert [live_mode(bot) for bot in bots] == [False, False]
        assert ordered(posts) == sorted(NAMES)
        assert bodies == [{"cmd": "estop"}] * 2
        assert_fits(phone_page)


def test_a_dead_worker_is_named_and_only_it_is_retried(bots, tmp_path, phone_page):  # noqa: F811
    with closed_port() as gone, fleet(bots, {"gone": f"127.0.0.1:{gone}"}, tmp_path) as phone:
        connect(phone_page, phone, 3)
        expect(card(phone_page)).to_have_attribute("data-kind", "unreachable", timeout=WAIT_MS)
        posts = count_posts(phone_page)
        before = [len(released(bot)) for bot in bots]
        phone_page.tap("#stop-all")
        expect(lines(phone_page, "stopped")).to_have_count(2, timeout=WAIT_MS)
        expect(lines(phone_page, "failed")).to_contain_text("gone: FAILED", timeout=WAIT_MS)
        for bot, count in zip(bots, before, strict=True):
            wait_released(bot, count + 1)
        expect_outcome(phone_page, "failed")
        expect(status(phone_page)).to_have_text("STOP ALL FAILED for 1: 2 of 3 stopped")
        assert ordered(posts) == sorted([*NAMES, "gone"])
        assert_fits(phone_page)
        posts.clear()
        answer_commands(phone_page, lambda route: route.fulfill(json={"ok": True}))
        phone_page.tap("#stop-retry")
        expect_outcome(phone_page, "confirmed")
        expect(status(phone_page)).to_contain_text("All stopped")
        assert ordered(posts) == ["gone"]


def test_many_hanging_workers_do_not_delay_the_others(bots, tmp_path, phone_page):  # noqa: F811
    with ExitStack() as stack:
        hanging = {f"hang{i}": stack.enter_context(hanging_agent()) for i in range(HANGING)}
        extra = {name: address for name, (address, _) in hanging.items()}
        with fleet(bots, extra, tmp_path) as phone:
            connect(phone_page, phone, HANGING + 2)
            before = [len(released(bot)) for bot in bots]
            tapped = time.monotonic()
            phone_page.tap("#stop-all")
            for bot, count in zip(bots, before, strict=True):
                wait_released(bot, count + 1)
            assert time.monotonic() - tapped < 3
            expect(lines(phone_page, "stopped")).to_have_count(2)
            assert lines(phone_page, "sending").count() == HANGING
            expect(status(phone_page)).not_to_contain_text("All stopped")
            expect(lines(phone_page, "failed")).to_have_count(HANGING, timeout=WAIT_MS)
            expect(lines(phone_page, "failed").last).to_contain_text("504")
            for name, (_, received) in hanging.items():
                assert b"POST /command" in b"".join(received), name


@WITHOUT_SW
def test_a_tap_before_the_list_is_sent_once_the_list_arrives(phone_hub, phone_page):  # noqa: F811
    held = []
    phone_page.route("**/api/fleet", lambda route: held.append(route))
    log_in(phone_page, phone_hub)
    posts = count_posts(phone_page)
    before = len(released(phone_hub.bots))
    phone_page.tap("#stop-all")
    phone_page.tap("#stop-all")
    expect(status(phone_page)).to_contain_text("not sent yet")
    expect_outcome(phone_page, "sending")
    assert posts == []
    assert len(released(phone_hub.bots)) == before
    held[0].continue_()
    expect(lines(phone_page, "stopped")).to_have_count(1, timeout=WAIT_MS)
    wait_released(phone_hub.bots, before + 1)
    assert len(posts) == 2


@WITHOUT_SW
def test_an_early_tap_with_the_hub_gone_fails_and_is_sent_later(phone_hub, phone_page):  # noqa: F811
    phone_page.route("**/api/fleet", lambda route: route.abort())
    log_in(phone_page, phone_hub)
    posts = count_posts(phone_page)
    phone_page.tap("#stop-all")
    expect_outcome(phone_page, "failed")
    expect(status(phone_page)).to_contain_text("not sent yet, the hub is unreachable")
    assert posts == []
    phone_page.unroute("**/api/fleet")
    expect(lines(phone_page, "stopped")).to_have_count(1, timeout=WAIT_MS)
    assert len(posts) == 2


@WITHOUT_SW
def test_an_early_tap_with_a_refused_token_is_reported_on_the_token_screen(
    phone_hub,  # noqa: F811
    phone_page,  # noqa: F811
):
    held = []
    phone_page.route("**/api/fleet", lambda route: held.append(route))
    log_in(phone_page, phone_hub)
    posts = count_posts(phone_page)
    phone_page.tap("#stop-all")
    expect(status(phone_page)).to_contain_text("not sent yet")
    held[0].fulfill(status=401, json={})
    expect(phone_page.locator("#login")).to_be_visible()
    expect(phone_page.locator("#error")).to_contain_text("STOP ALL FAILED: it was not sent.")
    expect(phone_page.locator("#error")).to_contain_text("401")
    assert posts == []


@WITHOUT_SW
def test_forgetting_the_token_names_the_workers_not_confirmed(phone_hub, phone_page):  # noqa: F811
    open_list(phone_page, phone_hub, [worker_row("a"), worker_row("b")])
    answer_commands(
        phone_page,
        lambda route: route.fulfill(json={"ok": True}) if worker_in(route) == "a" else None,
    )
    phone_page.tap("#stop-all")
    expect(lines(phone_page, "stopped")).to_have_count(1)
    phone_page.tap("#forget")
    expect(phone_page.locator("#error")).to_have_text("STOP ALL not confirmed for: b.")


@WITHOUT_SW
@pytest.mark.parametrize(
    ("reply", "text"),
    [
        ({"json": {"ok": False, "error": "busy"}}, "refused by the bot: busy"),
        ({"json": {}}, "refused by the bot"),
        ({"body": "<p>", "content_type": "text/html"}, "refused by the bot"),
        ({"status": 504, "json": {"detail": "silent"}}, "FAILED (504): silent"),
        ({"status": 401, "json": {}}, "FAILED (401)"),
    ],
    ids=["refused", "empty", "not-json", "504", "401"],
)
def test_one_unconfirmed_last_worker_is_never_all_stopped(phone_hub, phone_page, reply, text):  # noqa: F811
    open_list(phone_page, phone_hub, [worker_row(name, bot_state="stopped") for name in "abc"])
    answer_commands(
        phone_page,
        lambda route: route.fulfill(
            **(reply if worker_in(route) == "c" else {"json": {"ok": True}})
        ),
    )
    phone_page.tap("#stop-all")
    expect(lines(phone_page, "stopped")).to_have_count(2)
    expect(lines(phone_page, "failed")).to_contain_text(text)
    expect(lines(phone_page, "failed")).to_contain_text("c: ")
    expect(status(phone_page)).to_have_text("STOP ALL FAILED for 1: 2 of 3 stopped")
    expect(phone_page.locator("#stop-retry")).to_have_text("Retry failed (1)")


@WITHOUT_SW
def test_stale_and_unreachable_workers_are_sent_too_after_the_answering_ones(
    phone_hub,  # noqa: F811
    phone_page,  # noqa: F811
):
    rows = [
        worker_row("dead", status="unreachable", error="gone"),
        worker_row("silent", status="stale", error="no answer"),
        worker_row("old", state_age_s=900),
        worker_row("fine", bot_state="stopped"),
    ]
    open_list(phone_page, phone_hub, rows)
    sent = []

    def answer(route):
        sent.append(worker_in(route))
        route.fulfill(json={"ok": True})

    answer_commands(phone_page, answer)
    phone_page.tap("#stop-all")
    expect_outcome(phone_page, "confirmed")
    assert sorted(sent) == ["dead", "fine", "old", "silent"]
    assert set(sent[:2]) == {"old", "fine"}


@WITHOUT_SW
def test_a_second_tap_does_not_queue_behind_a_worker_still_waiting(phone_hub, phone_page):  # noqa: F811
    open_list(phone_page, phone_hub, [worker_row("a"), worker_row("b")])
    sent = []

    def answer(route):
        sent.append(worker_in(route))
        if sent[-1] == "a":
            route.fulfill(json={"ok": True})

    answer_commands(phone_page, answer)
    phone_page.tap("#stop-all")
    expect(lines(phone_page, "stopped")).to_have_count(1)
    phone_page.tap("#stop-all")
    phone_page.wait_for_timeout(300)
    assert sorted(sent) == ["a", "a", "b"]
    phone_page.clock.run_for(5_000)
    expect(lines(phone_page, "failed")).to_have_text("b: FAILED, no answer in time")


@WITHOUT_SW
def test_an_empty_fleet_is_never_all_stopped(phone_hub, phone_page):  # noqa: F811
    open_list(phone_page, phone_hub, [])
    expect(phone_page.locator("#hub-status")).to_have_text("0 workers")
    phone_page.tap("#stop-all")
    expect_outcome(phone_page, "failed")
    expect(status(phone_page)).to_contain_text("nothing was sent")


@WITHOUT_SW
def test_loading_pictures_are_cut_and_the_shown_one_is_kept(phone_hub, phone_page):  # noqa: F811
    hang = [False]
    rows = [worker_row("a")]
    open_list(phone_page, phone_hub, rows, picture=lambda r: None if hang[0] else a_picture(r))
    tick(phone_page, 2)
    expect(picture_of(phone_page)).to_be_visible()
    hang[0] = True
    tick(phone_page, 16)
    assert len(asked(phone_page)) == 2
    cut = []
    phone_page.on("requestfailed", lambda r: cut.append(r.url))
    answer_commands(phone_page, lambda route: route.fulfill(json={"ok": True}))
    phone_page.tap("#stop-all")
    expect_outcome(phone_page, "confirmed")
    phone_page.wait_for_timeout(100)
    assert [url for url in cut if "screenshot" in url]
    expect(picture_of(phone_page)).to_be_visible()
    hang[0] = False
    tick(phone_page, 16)
    assert len(asked(phone_page)) == 3


@WITHOUT_SW
@pytest.mark.parametrize("script", ["app/stop_all.js", "shared/agent_request.js"])
def test_the_button_says_so_when_its_script_does_not_load(phone_hub, phone_page, script):  # noqa: F811
    phone_page.route(f"**/{script}", lambda route: route.abort())
    log_in(phone_page, phone_hub)
    expect(phone_page.locator("#stop-all")).to_be_disabled()
    expect(status(phone_page)).to_be_visible()
    expect(status(phone_page)).to_contain_text("the app did not load, nothing can be sent")
    phone_page.wait_for_timeout(100)
    assert all("agentRequest" in problem for problem in phone_page.problems)
    phone_page.problems.clear()


@WITHOUT_SW
def test_twenty_results_fit_and_leave_the_button_in_reach(phone_hub, phone_page):  # noqa: F811
    open_list(phone_page, phone_hub, [worker_row("long-name-" * 8 + str(i)) for i in range(20)])
    answer_commands(phone_page, lambda route: route.fulfill(status=502, json={"detail": "x" * 80}))
    phone_page.tap("#stop-all")
    expect(lines(phone_page, "failed")).to_have_count(20)
    assert_fits(phone_page)
    button = phone_page.locator("#stop-all").bounding_box()
    pill = phone_page.locator("#menu .pill").bounding_box()
    assert (button["width"], button["height"]) == (76, 76)
    assert button["y"] == pill["y"]
    assert button["y"] + button["height"] <= 812
    assert phone_page.locator("#stop-retry").bounding_box()["y"] >= 0


def resume(bot):
    reply = httpx.post(
        f"{bot.url}/command",
        json={"cmd": "resume"},
        headers={"Authorization": f"Bearer {bot.token}"},
    )
    assert reply.json()["ok"] is True


def stop_all_confirmed(page):
    answer_commands(page, lambda route: route.fulfill(json={"ok": True}))
    page.tap("#stop-all")
    expect_outcome(page, "confirmed")
    expect(status(page)).to_contain_text("All stopped")


def expect_not_all_stopped(page, stopped):
    expect_outcome(page, "failed")
    expect(status(page)).to_contain_text(f"NOT ALL STOPPED: {stopped} stopped")
    expect(status(page)).not_to_contain_text("All stopped")
    expect(page.locator("#stop-retry")).to_be_hidden()


def test_a_real_bot_that_runs_again_ends_all_stopped(bots, tmp_path, phone_page):  # noqa: F811
    with fleet(bots, {}, tmp_path) as phone:
        connect(phone_page, phone, 2)
        posts = count_posts(phone_page)
        phone_page.tap("#stop-all")
        expect_outcome(phone_page, "confirmed")
        for index in range(2):
            expect(card(phone_page, index)).to_have_attribute(
                "data-kind", "stopped", timeout=WAIT_MS
            )
        expect_outcome(phone_page, "confirmed")
        resume(bots[1])
        expect(lines(phone_page, "active")).to_contain_text(
            f"{NAMES[1]}: running again", timeout=WAIT_MS
        )
        expect_not_all_stopped(phone_page, "1 of 2")
        expect(lines(phone_page, "stopped")).to_have_text([f"{NAMES[0]}: stopped"])
        assert ordered(posts) == sorted(NAMES)
        assert_fits(phone_page)
        before = len(released(bots[1]))
        phone_page.tap("#stop-all")
        expect_outcome(phone_page, "confirmed")
        wait_released(bots[1], before + 1)
        assert ordered(posts) == sorted(NAMES * 2)


@WITHOUT_SW
@pytest.mark.parametrize("state", ["running", "starting"])
def test_running_again_stays_named_until_the_next_tap(phone_hub, phone_page, state):  # noqa: F811
    rows = [worker_row(name, bot_state="stopped") for name in "abc"]
    open_list(phone_page, phone_hub, rows)
    posts = count_posts(phone_page)
    stop_all_confirmed(phone_page)
    tick(phone_page, 5)
    expect_outcome(phone_page, "confirmed")
    rows[2] = worker_row("c", bot_state=state)
    tick(phone_page, 5)
    expect(lines(phone_page, "active")).to_contain_text(f"c: {state} again")
    expect_not_all_stopped(phone_page, "2 of 3")
    rows[2] = worker_row("c", status="unreachable", bot_state=None, state_age_s=None)
    tick(phone_page, 5)
    expect(lines(phone_page, "active")).to_contain_text(f"c: {state} again")
    assert ordered(posts) == ["a", "b", "c"]
    phone_page.tap("#stop-all")
    expect_outcome(phone_page, "confirmed")
    assert ordered(posts) == ["a", "a", "b", "b", "c", "c"]


@WITHOUT_SW
def test_a_worker_listed_after_the_stop_is_named_as_not_sent(phone_hub, phone_page):  # noqa: F811
    rows = [worker_row("a", bot_state="stopped")]
    open_list(phone_page, phone_hub, rows)
    posts = count_posts(phone_page)
    stop_all_confirmed(phone_page)
    rows.append(worker_row("new", status="unreachable", bot_state=None, state_age_s=None))
    tick(phone_page, 5)
    expect(lines(phone_page, "unsent")).to_have_text(["new: no stop was sent"])
    expect_not_all_stopped(phone_page, "1 of 2")
    assert ordered(posts) == ["a"]
    phone_page.tap("#stop-all")
    expect_outcome(phone_page, "confirmed")
    assert ordered(posts) == ["a", "a", "new"]


def one_active_one_unsent(page, hub):
    rows = [worker_row(name, bot_state="stopped") for name in ["fine", "again"]]
    open_list(page, hub, rows)
    stop_all_confirmed(page)
    rows[1] = worker_row("again")
    rows.append(worker_row("new", bot_state="stopped"))
    tick(page, 5)
    expect(lines(page, "active")).to_contain_text("again: running again")
    expect(lines(page, "unsent")).to_have_text(["new: no stop was sent"])
    return rows


@WITHOUT_SW
@pytest.mark.parametrize("leave", ["forget", "401"])
def test_the_token_screen_names_workers_running_again_or_not_sent(phone_hub, phone_page, leave):  # noqa: F811
    one_active_one_unsent(phone_page, phone_hub)
    if leave == "forget":
        phone_page.tap("#forget")
    else:
        phone_page.route("**/api/fleet", lambda route: route.fulfill(status=401, json={}))
        tick(phone_page, 5)
    expect(phone_page.locator("#login")).to_be_visible()
    expect(phone_page.locator("#error")).to_contain_text("STOP ALL not confirmed for: again, new.")


@WITHOUT_SW
def test_the_next_tap_drops_marked_workers_that_left_the_list(phone_hub, phone_page):  # noqa: F811
    rows = one_active_one_unsent(phone_page, phone_hub)
    posts = count_posts(phone_page)
    del rows[1:]
    tick(phone_page, 5)
    expect_not_all_stopped(phone_page, "1 of 3")
    phone_page.tap("#stop-all")
    expect_outcome(phone_page, "confirmed")
    expect(phone_page.locator("#stop-results li")).to_have_text(["fine: stopped"])
    assert ordered(posts) == ["fine"]


@WITHOUT_SW
def test_an_answer_from_before_the_stop_does_not_change_the_result(phone_hub, phone_page):  # noqa: F811
    rows = [worker_row("a"), worker_row("b")]
    open_list(phone_page, phone_hub, rows)
    held = []
    phone_page.route("**/api/fleet", lambda route: held.append(route))
    tick(phone_page, 4)
    assert len(held) == 1
    stop_all_confirmed(phone_page)
    tick(phone_page, 2)
    held[0].fulfill(json={"workers": rows})
    tick(phone_page, 4)
    assert len(held) == 2
    expect_outcome(phone_page, "confirmed")
    held[1].fulfill(json={"workers": [worker_row(name, state_age_s=60) for name in "ab"]})
    tick(phone_page, 4)
    assert len(held) == 3
    expect_outcome(phone_page, "confirmed")
    held[2].fulfill(json={"workers": rows})
    expect(lines(phone_page, "active")).to_have_count(2)
    expect_not_all_stopped(phone_page, "0 of 2")


@WITHOUT_SW
def test_failed_and_waiting_results_stay_when_the_workers_run(phone_hub, phone_page):  # noqa: F811
    rows = [worker_row(name) for name in ["again", "waits", "fails"]]
    open_list(phone_page, phone_hub, rows)

    def answer(route):
        if worker_in(route) != "waits":
            route.fulfill(json={"ok": worker_in(route) == "again"})

    answer_commands(phone_page, answer)
    freeze_clock(phone_page)
    phone_page.tap("#stop-all")
    expect(lines(phone_page, "failed")).to_have_count(1)
    rows.append(worker_row("new"))
    tick_until_shown(phone_page, lines(phone_page, "active"), 3)
    expect(lines(phone_page, "active")).to_contain_text("again: running again")
    expect(lines(phone_page, "unsent")).to_have_text(["new: no stop was sent"])
    expect(lines(phone_page, "sending")).to_have_text(["waits: waiting"])
    expect(lines(phone_page, "failed")).to_have_text(["fails: FAILED, refused by the bot"])
    expect(status(phone_page)).to_have_text("STOP ALL FAILED for 1: 0 of 4 stopped, waiting for 1")
    tick(phone_page, 5)
    expect(lines(phone_page, "failed")).to_have_text(
        ["waits: FAILED, no answer in time", "fails: FAILED, refused by the bot"]
    )
    expect(phone_page.locator("#stop-retry")).to_have_text("Retry failed (2)")


def reopen(page):
    page.reload()
    expect(page.locator("#fleet .card").first).to_be_visible(timeout=WAIT_MS)


def test_a_reload_while_sending_shows_the_silent_worker_as_not_confirmed(
    bots,
    tmp_path,
    phone_page,  # noqa: F811
):
    with (
        hanging_agent() as (address, _),
        fleet(bots, {"hang": address}, tmp_path) as phone,
    ):
        connect(phone_page, phone, 3)
        before = [len(released(bot)) for bot in bots]
        phone_page.tap("#stop-all")
        expect(lines(phone_page, "stopped")).to_have_count(2, timeout=WAIT_MS)
        for bot, count in zip(bots, before, strict=True):
            wait_released(bot, count + 1)
        assert lines(phone_page, "sending").count() == 1
        posts = count_posts(phone_page)
        reopen(phone_page)
        expect_outcome(phone_page, "failed")
        expect(lines(phone_page, "failed")).to_contain_text("hang: ")
        expect(lines(phone_page, "stopped")).to_have_count(2)
        expect(status(phone_page)).to_contain_text("STOP ALL FAILED for 1: 2 of 3 stopped. Tapped ")
        expect(status(phone_page)).to_contain_text("before this page was opened")
        assert_fits(phone_page)
        assert posts == []
        answer_commands(phone_page, lambda route: route.fulfill(json={"ok": True}))
        phone_page.tap("#stop-retry")
        expect_outcome(phone_page, "confirmed")
        expect(status(phone_page)).not_to_contain_text("before this page")
        assert ordered(posts) == ["hang"]
        reopen(phone_page)
        expect(note(phone_page)).to_be_hidden()


@WITHOUT_SW
def test_opening_a_worker_and_coming_back_keeps_the_unfinished_results(phone_hub, phone_page):  # noqa: F811
    open_list(
        phone_page,
        phone_hub,
        [worker_row(n, bot_state="stopped") for n in ["fine", "waits", "fails"]],
    )

    def answer(route):
        if worker_in(route) != "waits":
            route.fulfill(json={"ok": worker_in(route) == "fine"})

    answer_commands(phone_page, answer)
    phone_page.tap("#stop-all")
    expect(lines(phone_page, "failed")).to_have_count(1)
    expect(lines(phone_page, "stopped")).to_have_count(1)
    posts = count_posts(phone_page)
    phone_page.goto(f"{phone_hub.url}/app/worker.html?worker=fine")
    phone_page.tap('a[aria-label="Back to the fleet"]')
    expect(phone_page.locator("#fleet .card")).to_have_count(3, timeout=WAIT_MS)
    expect(lines(phone_page, "failed")).to_have_count(2)
    expect(lines(phone_page, "failed").filter(has_text="fails: ")).to_have_text(
        "fails: FAILED, refused by the bot"
    )
    expect(lines(phone_page, "failed").filter(has_text="waits: ")).to_have_count(1)
    expect(lines(phone_page, "stopped")).to_have_text(["fine: stopped"])
    expect(phone_page.locator("#stop-retry")).to_have_text("Retry failed (2)")
    assert posts == []


@WITHOUT_SW
def test_running_again_and_not_sent_are_still_named_after_a_reload(phone_hub, phone_page):  # noqa: F811
    one_active_one_unsent(phone_page, phone_hub)
    reopen(phone_page)
    expect(lines(phone_page, "active")).to_contain_text("again: running again")
    expect(lines(phone_page, "unsent")).to_have_text(["new: no stop was sent"])
    expect_not_all_stopped(phone_page, "1 of 3")


@WITHOUT_SW
def test_a_restored_stopped_worker_that_runs_again_is_named(phone_hub, phone_page):  # noqa: F811
    rows = [worker_row(name, bot_state="stopped") for name in ["fine", "fails"]]
    open_list(phone_page, phone_hub, rows)
    answer_commands(phone_page, lambda r: r.fulfill(json={"ok": worker_in(r) == "fine"}))
    phone_page.tap("#stop-all")
    expect(lines(phone_page, "failed")).to_have_count(1)
    expect(lines(phone_page, "stopped")).to_have_count(1)
    reopen(phone_page)
    rows[0] = worker_row("fine", state_age_s=600)
    tick(phone_page, 5)
    expect(lines(phone_page, "stopped")).to_have_text(["fine: stopped"])
    rows[0] = worker_row("fine")
    tick(phone_page, 5)
    expect(lines(phone_page, "active")).to_contain_text("fine: running again")


@WITHOUT_SW
def test_an_early_tap_lost_by_a_reload_is_said_to_be_not_sent(phone_hub, phone_page):  # noqa: F811
    phone_page.route("**/api/fleet", lambda route: None)
    log_in(phone_page, phone_hub)
    phone_page.tap("#stop-all")
    expect(status(phone_page)).to_contain_text("not sent yet")
    posts = count_posts(phone_page)
    phone_page.reload()
    lost = "STOP ALL FAILED: it was not sent, the page was left too early"
    expect(status(phone_page)).to_contain_text(lost)
    phone_page.unroute("**/api/fleet")
    reopen(phone_page)
    expect(status(phone_page)).to_contain_text(lost)
    expect_outcome(phone_page, "failed")
    assert [url for url in posts if "command" in url] == []
    answer_commands(phone_page, lambda route: route.fulfill(json={"ok": True}))
    phone_page.tap("#stop-all")
    expect_outcome(phone_page, "confirmed")


@WITHOUT_SW
def test_a_retry_never_hides_a_stop_all_that_is_not_sent_yet(phone_hub, phone_page):  # noqa: F811
    open_list(phone_page, phone_hub, [worker_row("a")])
    answer_commands(phone_page, lambda route: route.fulfill(status=502, json={}))
    phone_page.tap("#stop-all")
    expect(lines(phone_page, "failed")).to_have_count(1)
    held = []
    phone_page.route("**/api/fleet", lambda route: held.append(route))
    phone_page.reload()
    expect(phone_page.locator("#stop-retry")).to_be_visible()
    answer_commands(phone_page, lambda route: route.fulfill(json={"ok": True}))
    phone_page.tap("#stop-all")
    phone_page.tap("#stop-retry")
    expect(lines(phone_page, "stopped")).to_have_count(1)
    expect(status(phone_page)).to_contain_text("not sent yet")
    held[-1].fulfill(json={"workers": [worker_row("a")]})
    expect(status(phone_page)).to_contain_text("All stopped")


@WITHOUT_SW
def test_a_page_kept_by_the_browser_shows_the_newest_record(phone_hub, phone_page):  # noqa: F811
    open_list(phone_page, phone_hub, [worker_row("a", bot_state="stopped")])
    stop_all_confirmed(phone_page)
    phone_page.evaluate(
        """() => {
          const rows = [{ name: "a", state: "sending", text: "waiting", at: null }];
          localStorage.setItem("mlc.stop-all", JSON.stringify({ tappedAt: Date.now(), rows }));
          dispatchEvent(new PageTransitionEvent("pageshow", { persisted: true }));
        }"""
    )
    expect_outcome(phone_page, "failed")
    expect(lines(phone_page, "failed")).to_have_text(
        ["a: NOT CONFIRMED, the page was left before the answer"]
    )


def come_back(page):
    page.evaluate("dispatchEvent(new PageTransitionEvent('pageshow', { persisted: true }))")


@WITHOUT_SW
def test_coming_back_to_a_kept_page_still_sends_the_waiting_stop(phone_hub, phone_page):  # noqa: F811
    held = []
    phone_page.route("**/api/fleet", lambda route: held.append(route))
    log_in(phone_page, phone_hub)
    bodies = []

    def answer(route):
        bodies.append((worker_in(route), route.request.post_data_json))
        route.fulfill(json={"ok": True})

    answer_commands(phone_page, answer)
    phone_page.tap("#stop-all")
    expect(status(phone_page)).to_contain_text("not sent yet")
    come_back(phone_page)
    expect(status(phone_page)).to_contain_text("not sent yet")
    assert bodies == []
    held[-1].fulfill(json={"workers": [worker_row("a"), worker_row("b")]})
    expect_outcome(phone_page, "confirmed")
    assert sorted(bodies, key=lambda sent: sent[0]) == [
        ("a", {"cmd": "estop"}),
        ("b", {"cmd": "estop"}),
    ]


@WITHOUT_SW
def test_coming_back_keeps_a_failure_the_phone_could_not_store(phone_hub, phone_page):  # noqa: F811
    phone_page.add_init_script(
        """const save = Storage.prototype.setItem;
        Storage.prototype.setItem = function (key, value) {
          if (key === "mlc.stop-all") throw new DOMException("full", "QuotaExceededError");
          save.call(this, key, value);
        };"""
    )
    open_list(phone_page, phone_hub, [worker_row("a", bot_state="stopped")])
    answer_commands(phone_page, lambda route: route.fulfill(status=502, json={}))
    phone_page.tap("#stop-all")
    expect(lines(phone_page, "failed")).to_have_count(1)
    come_back(phone_page)
    expect_outcome(phone_page, "failed")
    expect(note(phone_page)).to_be_visible()
    expect(lines(phone_page, "failed")).to_contain_text("a: FAILED (502)")
    expect(phone_page.locator("#stop-retry")).to_have_text("Retry failed (1)")


@WITHOUT_SW
def test_only_a_request_cut_off_by_leaving_is_not_confirmed(phone_hub, phone_page):  # noqa: F811
    open_list(phone_page, phone_hub, [worker_row("a")])
    held = []
    answer_commands(phone_page, lambda route: held.append(route))
    phone_page.tap("#stop-all")
    expect(lines(phone_page, "sending")).to_have_count(1)
    phone_page.evaluate("dispatchEvent(new PageTransitionEvent('pagehide', { persisted: true }))")
    held[0].abort()
    cut_off = ["a: NOT CONFIRMED, the page was left before the answer"]
    expect(lines(phone_page, "failed")).to_have_text(cut_off)
    come_back(phone_page)
    expect(lines(phone_page, "failed")).to_have_text(cut_off)
    answer_commands(phone_page, lambda route: route.abort())
    phone_page.tap("#stop-retry")
    expect(lines(phone_page, "failed")).to_have_text(["a: FAILED, the hub is unreachable"])


@WITHOUT_SW
@pytest.mark.parametrize(
    "record",
    [
        "{",
        "null",
        "[]",
        "7",
        '{"rows": []}',
        '{"tappedAt": "x", "rows": []}',
        '{"tappedAt": 1}',
        '{"tappedAt": 1, "rows": 5}',
        '{"tappedAt": 1, "rows": [null]}',
        '{"tappedAt": 1, "rows": [{"state": "stopped"}]}',
    ],
)
def test_an_unreadable_record_never_blocks_stop_all(phone_hub, phone_page, record):  # noqa: F811
    phone_page.goto(f"{phone_hub.url}/app/manifest.webmanifest")
    phone_page.evaluate("(r) => localStorage.setItem('mlc.stop-all', r)", record)
    open_list(phone_page, phone_hub, [worker_row("a", bot_state="stopped")])
    expect(note(phone_page)).to_be_hidden()
    stop_all_confirmed(phone_page)


@WITHOUT_SW
@pytest.mark.parametrize(
    "row", [{}, {"state": "stopped"}, {"state": "stopped", "at": "x"}, {"state": "failed"}]
)
def test_a_record_row_with_missing_values_is_not_confirmed(phone_hub, phone_page, row):  # noqa: F811
    phone_page.goto(f"{phone_hub.url}/app/manifest.webmanifest")
    phone_page.evaluate(
        """(row) => {
          const record = JSON.stringify({ tappedAt: 1, rows: [row] });
          localStorage.setItem("mlc.stop-all", record);
        }""",
        {"name": "a"} | row,
    )
    open_list(phone_page, phone_hub, [worker_row("a", bot_state="stopped")])
    expect_outcome(phone_page, "failed")
    expect(lines(phone_page, "failed")).to_contain_text("a: NOT CONFIRMED")


@WITHOUT_SW
def test_stop_all_works_when_the_phone_cannot_store_the_record(phone_hub, phone_page):  # noqa: F811
    phone_page.add_init_script(
        """const save = Storage.prototype.setItem;
        Storage.prototype.setItem = function (key, value) {
          if (key === "mlc.stop-all") throw new DOMException("full", "QuotaExceededError");
          save.call(this, key, value);
        };"""
    )
    open_list(phone_page, phone_hub, [worker_row("a", bot_state="stopped"), worker_row("b")])
    posts = count_posts(phone_page)
    stop_all_confirmed(phone_page)
    assert ordered(posts) == ["a", "b"]


@WITHOUT_SW
def test_the_request_is_started_before_the_record_is_stored(phone_hub, phone_page):  # noqa: F811
    phone_page.add_init_script(
        """window.order = [];
        const ask = window.fetch;
        window.fetch = (path, options) => {
          if (path.includes("command")) window.order.push("sent");
          return ask(path, options);
        };
        const save = Storage.prototype.setItem;
        Storage.prototype.setItem = function (key, value) {
          if (key === "mlc.stop-all") window.order.push("stored");
          save.call(this, key, value);
        };"""
    )
    open_list(phone_page, phone_hub, [worker_row("a"), worker_row("b")])
    answer_commands(phone_page, lambda route: None)
    phone_page.tap("#stop-all")
    expect(lines(phone_page, "sending")).to_have_count(2)
    assert phone_page.evaluate("order") == ["sent", "sent", "stored"]


@WITHOUT_SW
def test_a_reply_after_the_results_were_closed_changes_nothing(phone_hub, phone_page):  # noqa: F811
    open_list(phone_page, phone_hub, [worker_row("a", bot_state="stopped")])
    held = []
    answer_commands(phone_page, lambda route: held.append(route))
    phone_page.tap("#stop-all")
    expect(lines(phone_page, "sending")).to_have_count(1)
    phone_page.tap("#forget")
    expect(phone_page.locator("#error")).to_have_text("STOP ALL not confirmed for: a.")
    phone_page.fill("#token", phone_hub.token)
    phone_page.tap("#login button")
    expect(phone_page.locator("#fleet .card")).to_have_count(1, timeout=WAIT_MS)
    with phone_page.expect_request_finished(lambda r: "command" in r.url):
        held[0].fulfill(json={"ok": True})
    phone_page.wait_for_timeout(200)
    expect(note(phone_page)).to_be_hidden()
    assert phone_page.locator("#stop-results li").count() == 0


@WITHOUT_SW
def test_the_focus_ring_is_light_on_estop_and_retry(phone_hub, phone_page):  # noqa: F811
    phone_page.goto(f"{phone_hub.url}/app/worker.html?worker=a")
    expect(phone_page.locator("#estop-status")).to_have_text("Ready")
    phone_page.evaluate("document.getElementById('estop-retry').hidden = false")
    seen = set()
    for _ in range(20):
        phone_page.keyboard.press("Tab")
        name, ring = phone_page.evaluate(
            """() => {
              const at = document.activeElement;
              const { outlineStyle, outlineWidth, outlineColor } = getComputedStyle(at);
              return [at.id, `${outlineStyle} ${outlineWidth} ${outlineColor}`];
            }"""
        )
        if name in ("estop", "estop-retry"):
            seen.add(name)
            assert ring == "solid 3px rgb(246, 245, 248)", name
    assert seen == {"estop", "estop-retry"}


@WITHOUT_SW
def test_the_bar_space_follows_a_change_of_the_padding_alone(phone_hub, phone_page):  # noqa: F811
    phone_page.goto(f"{phone_hub.url}/app/worker.html?worker=a")
    expect(phone_page.locator("#estop-status")).to_have_text("Ready")
    space = "document.body.style.getPropertyValue('--bar')"
    height = "`${document.getElementById('estop-bar').offsetHeight}px`"
    phone_page.wait_for_function(f"() => {space} === {height}")
    before = phone_page.evaluate(space)
    phone_page.evaluate("document.getElementById('estop-bar').style.paddingBottom = '90px'")
    phone_page.wait_for_function(
        f"() => {space} === {height} && {space} !== '{before}'", timeout=3000
    )
