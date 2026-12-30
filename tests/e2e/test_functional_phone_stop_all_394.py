from contextlib import ExitStack

from e2e.test_dashboard_estop import bot_state, released, wait_released
from e2e.test_phone_app import (  # noqa: F401 - pytest fixtures
    WAIT_MS,
    WITHOUT_SW,
    card,
    count_posts,
    open_list,
    phone_hub,
    phone_page,
    tick,
    worker_row,
)
from e2e.test_phone_stop_all import (  # noqa: F401 - pytest fixtures
    NAMES,
    answer_commands,
    bots,
    connect,
    expect_outcome,
    fleet,
    hanging_agent,
    lines,
    log_in,
    note,
    ordered,
    status,
    worker_in,
)
from playwright.sync_api import expect

FLEET_LIMIT = 20
SLOW_FLEET_MS = 30_000


def test_a_killed_bot_behind_a_live_agent_is_failed_by_name(bots, tmp_path, phone_page):  # noqa: F811
    with fleet(bots, {}, tmp_path) as phone:
        connect(phone_page, phone, 2)
        expect(card(phone_page, 1)).to_have_attribute("data-kind", "running", timeout=WAIT_MS)
        bots[1].bot.kill()
        bots[1].bot.wait()
        before = len(released(bots[0]))
        phone_page.tap("#stop-all")
        wait_released(bots[0], before + 1)
        expect(lines(phone_page, "stopped")).to_have_text([f"{NAMES[0]}: stopped"])
        expect(lines(phone_page, "failed")).to_contain_text(
            f"{NAMES[1]}: FAILED", timeout=SLOW_FLEET_MS
        )
        expect(status(phone_page)).to_have_text("STOP ALL FAILED for 1: 1 of 2 stopped")
        assert bot_state(bots[0]) == "stopped"


def test_a_full_fleet_of_hanging_workers_still_gets_every_request(bots, tmp_path, phone_page):  # noqa: F811
    with ExitStack() as stack:
        count = FLEET_LIMIT - len(NAMES)
        hanging = {f"hang{i:02}": stack.enter_context(hanging_agent()) for i in range(count)}
        extra = {name: address for name, (address, _) in hanging.items()}
        with fleet(bots, extra, tmp_path) as phone:
            connect(phone_page, phone, FLEET_LIMIT)
            before = [len(released(bot)) for bot in bots]
            phone_page.tap("#stop-all")
            for bot, releases in zip(bots, before, strict=True):
                wait_released(bot, releases + 1)
            expect(lines(phone_page, "failed")).to_have_count(count, timeout=SLOW_FLEET_MS)
            missed = [n for n, (_, got) in hanging.items() if b"POST /command" not in b"".join(got)]
            assert missed == []
            expect(status(phone_page)).to_contain_text(f"FAILED for {count}: 2 of {FLEET_LIMIT}")


def test_a_hub_killed_after_the_list_loaded_fails_every_worker(bots, tmp_path, phone_page):  # noqa: F811
    with fleet(bots, {}, tmp_path) as phone:
        connect(phone_page, phone, 2)
        before = [len(released(bot)) for bot in bots]
        phone.hub.kill()
        phone.hub.wait()
        phone_page.tap("#stop-all")
        expect(lines(phone_page, "failed")).to_have_count(2, timeout=WAIT_MS)
        expect(status(phone_page)).to_have_text("STOP ALL FAILED for 2: 0 of 2 stopped")
        expect(phone_page.locator("#stop-retry")).to_have_text("Retry failed (2)")
        assert [len(released(bot)) for bot in bots] == before


@WITHOUT_SW
def test_a_retry_that_fails_again_for_the_last_worker_stays_failed(phone_hub, phone_page):  # noqa: F811
    open_list(phone_page, phone_hub, [worker_row(name, bot_state="stopped") for name in "abc"])
    broken = {"b", "c"}
    answer_commands(
        phone_page, lambda route: route.fulfill(json={"ok": worker_in(route) not in broken})
    )
    phone_page.tap("#stop-all")
    expect(lines(phone_page, "failed")).to_have_count(2)
    posts = count_posts(phone_page)
    broken.remove("b")
    phone_page.tap("#stop-retry")
    expect(status(phone_page)).to_have_text("STOP ALL FAILED for 1: 2 of 3 stopped")
    assert ordered(posts) == ["b", "c"]
    broken.clear()
    phone_page.tap("#stop-retry")
    expect_outcome(phone_page, "confirmed")
    assert ordered(posts) == ["b", "c", "c"]


@WITHOUT_SW
def test_the_next_tap_follows_the_newest_worker_list(phone_hub, phone_page):  # noqa: F811
    rows = [worker_row("a", bot_state="stopped"), worker_row("removed", bot_state="stopped")]
    open_list(phone_page, phone_hub, rows)
    answer_commands(phone_page, lambda route: route.fulfill(json={"ok": True}))
    phone_page.tap("#stop-all")
    expect(lines(phone_page, "stopped")).to_have_count(2)
    rows[1] = worker_row("added", status="unreachable", error="gone")
    tick(phone_page, 4)
    expect(card(phone_page, 1)).to_contain_text("added")
    posts = count_posts(phone_page)
    phone_page.tap("#stop-all")
    expect(lines(phone_page, "stopped")).to_have_text(["a: stopped", "added: stopped"])
    assert ordered(posts) == ["a", "added"]


@WITHOUT_SW
def test_an_early_tap_reported_as_not_sent_is_not_sent_after_a_new_login(
    phone_hub,  # noqa: F811
    phone_page,  # noqa: F811
):
    phone_page.route("**/api/fleet", lambda route: None)
    log_in(phone_page, phone_hub)
    posts = count_posts(phone_page)
    phone_page.tap("#stop-all")
    expect(status(phone_page)).to_contain_text("not sent yet")
    phone_page.tap("#forget")
    expect(phone_page.locator("#error")).to_have_text("STOP ALL FAILED: it was not sent.")
    phone_page.unroute("**/api/fleet")
    log_in(phone_page, phone_hub)
    expect(phone_page.locator("#fleet .card")).to_have_count(2, timeout=WAIT_MS)
    expect(note(phone_page)).to_be_hidden()
    assert posts == []


def test_opening_a_worker_right_after_the_tap_still_stops_every_bot(bots, tmp_path, phone_page):  # noqa: F811
    with fleet(bots, {}, tmp_path) as phone:
        connect(phone_page, phone, 2)
        before = [len(released(bot)) for bot in bots]
        phone_page.tap("#stop-all", no_wait_after=True)
        card(phone_page).tap()
        expect(phone_page.locator("#worker-name")).to_have_text(NAMES[0])
        for bot, releases in zip(bots, before, strict=True):
            wait_released(bot, releases + 1)
