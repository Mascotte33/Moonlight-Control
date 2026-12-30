from contextlib import ExitStack

import pytest
from e2e.test_dashboard_estop import released, wait_released
from e2e.test_phone_app import (  # noqa: F401 - pytest fixtures
    WAIT_MS,
    WITHOUT_SW,
    count_posts,
    open_list,
    phone_hub,
    phone_page,
    worker_row,
)
from e2e.test_phone_stop_all import (  # noqa: F401 - pytest fixtures
    answer_commands,
    bots,
    connect,
    expect_outcome,
    fleet,
    hanging_agent,
    lines,
    log_in,
    note,
    reopen,
    status,
    worker_in,
)
from playwright.sync_api import expect

HANGING = 12
NOT_CONFIRMED = "NOT CONFIRMED, the page was left before the answer"


def test_requests_still_queued_in_the_browser_are_named_after_a_reload(
    bots,  # noqa: F811
    tmp_path,
    phone_page,  # noqa: F811
):
    with ExitStack() as stack:
        hanging = {f"hang{i}": stack.enter_context(hanging_agent()) for i in range(HANGING)}
        extra = {name: address for name, (address, _) in hanging.items()}
        with fleet(bots, extra, tmp_path) as phone:
            connect(phone_page, phone, HANGING + 2)
            before = [len(released(bot)) for bot in bots]
            phone_page.tap("#stop-all")
            for bot, count in zip(bots, before, strict=True):
                wait_released(bot, count + 1)
            expect(lines(phone_page, "stopped")).to_have_count(2, timeout=WAIT_MS)
            assert lines(phone_page, "sending").count() == HANGING
            posts = count_posts(phone_page)
            reopen(phone_page)
            phone_page.wait_for_timeout(500)
            never_reached = [
                name for name, (_, got) in hanging.items() if b"POST /command" not in b"".join(got)
            ]
            assert never_reached
            shown = lines(phone_page, "failed").all_inner_texts()
            assert sorted(text.split(": ")[0] for text in shown) == sorted(hanging)
            expect(status(phone_page)).to_contain_text(
                f"STOP ALL FAILED for {HANGING}: 2 of {HANGING + 2} stopped"
            )
            assert posts == []


@pytest.mark.parametrize("leave", ["reload", "open-worker"])
def test_a_request_cancelled_by_leaving_is_not_blamed_on_a_healthy_hub(
    bots,  # noqa: F811
    tmp_path,
    phone_page,  # noqa: F811
    leave,
):
    with (
        hanging_agent() as (address, _),
        fleet(bots, {"hang": address}, tmp_path) as phone,
    ):
        connect(phone_page, phone, 3)
        phone_page.tap("#stop-all")
        expect(lines(phone_page, "stopped")).to_have_count(2, timeout=WAIT_MS)
        assert lines(phone_page, "sending").count() == 1
        if leave == "reload":
            phone_page.reload()
        else:
            phone_page.locator("#fleet .card").last.tap()
            phone_page.wait_for_url("**/worker.html*")
            phone_page.tap('a[aria-label="Back to the fleet"]')
        expect(status(phone_page)).to_contain_text("before this page was opened")
        expect(lines(phone_page, "failed")).to_have_text([f"hang: {NOT_CONFIRMED}"])


@WITHOUT_SW
def test_a_retry_cancelled_by_a_reload_is_not_confirmed(phone_hub, phone_page):  # noqa: F811
    rows = [worker_row(name, bot_state="stopped") for name in ["fine", "last"]]
    open_list(phone_page, phone_hub, rows)
    answer_commands(phone_page, lambda r: r.fulfill(json={"ok": worker_in(r) == "fine"}))
    phone_page.tap("#stop-all")
    expect(lines(phone_page, "failed")).to_have_text(["last: FAILED, refused by the bot"])
    answer_commands(phone_page, lambda route: None)
    phone_page.tap("#stop-retry")
    expect(lines(phone_page, "sending")).to_have_text(["last: waiting"])
    reopen(phone_page)
    expect(lines(phone_page, "failed")).to_contain_text(["last: "])
    expect(lines(phone_page, "stopped")).to_have_text(["fine: stopped"])
    expect_outcome(phone_page, "failed")


@WITHOUT_SW
@pytest.mark.parametrize(
    ("early", "text"),
    [(True, "STOP ALL FAILED: it was not sent."), (False, "STOP ALL not confirmed for: a.")],
    ids=["not-sent", "not-confirmed"],
)
def test_a_token_refused_after_the_reload_still_names_the_stop(
    phone_hub,  # noqa: F811
    phone_page,  # noqa: F811
    early,
    text,
):
    if early:
        phone_page.route("**/api/fleet", lambda route: None)
        log_in(phone_page, phone_hub)
        phone_page.tap("#stop-all")
        expect(status(phone_page)).to_contain_text("not sent yet")
    else:
        open_list(phone_page, phone_hub, [worker_row("a")])
        answer_commands(phone_page, lambda route: None)
        phone_page.tap("#stop-all")
        expect(lines(phone_page, "sending")).to_have_count(1)
    phone_page.route("**/api/fleet", lambda route: route.fulfill(status=401, json={}))
    phone_page.reload()
    expect(phone_page.locator("#login")).to_be_visible()
    expect(phone_page.locator("#error")).to_contain_text(text)


@WITHOUT_SW
def test_a_stop_unfinished_when_the_token_was_lost_is_shown_after_login(phone_hub, phone_page):  # noqa: F811
    open_list(phone_page, phone_hub, [worker_row("a")])
    answer_commands(phone_page, lambda route: None)
    phone_page.tap("#stop-all")
    expect(lines(phone_page, "sending")).to_have_count(1)
    phone_page.evaluate("localStorage.removeItem('mlc.token')")
    phone_page.reload()
    expect(phone_page.locator("#login")).to_be_visible()
    phone_page.fill("#token", phone_hub.token)
    phone_page.tap("#login button")
    expect(lines(phone_page, "failed")).to_contain_text(["a: "])


@WITHOUT_SW
def test_the_browser_back_button_never_shows_a_cancelled_stop_as_sent(phone_hub, phone_page):  # noqa: F811
    open_list(phone_page, phone_hub, [worker_row("a")])
    answer_commands(phone_page, lambda route: None)
    phone_page.tap("#stop-all")
    expect_outcome(phone_page, "sending")
    phone_page.goto(f"{phone_hub.url}/app/worker.html?worker=a")
    phone_page.go_back()
    expect_outcome(phone_page, "failed")
    expect(lines(phone_page, "failed")).to_contain_text(["a: "])
    expect(status(phone_page)).to_contain_text("before this page was opened")


@WITHOUT_SW
def test_a_confirmed_stop_is_not_claimed_again_after_a_reload(phone_hub, phone_page):  # noqa: F811
    open_list(phone_page, phone_hub, [worker_row("a", bot_state="stopped")])
    answer_commands(phone_page, lambda route: route.fulfill(json={"ok": True}))
    phone_page.tap("#stop-all")
    expect_outcome(phone_page, "confirmed")
    reopen(phone_page)
    expect(note(phone_page)).to_be_hidden()


CONTRAST = """() => {
  const light = (text) => {
    const [r, g, b] = text.match(/[0-9.]+/g).slice(0, 3).map((v) => {
      const c = v / 255;
      return c <= 0.04045 ? c / 12.92 : ((c + 0.055) / 1.055) ** 2.4;
    });
    return 0.2126 * r + 0.7152 * g + 0.0722 * b;
  };
  const at = document.activeElement;
  if (!at.id) return ["", 0];
  let under = at.parentElement;
  const fill = () => getComputedStyle(under).backgroundColor;
  while (fill() === "rgba(0, 0, 0, 0)") under = under.parentElement;
  const pair = [getComputedStyle(at).outlineColor, fill()].map(light);
  return [at.id, (Math.max(...pair) + 0.05) / (Math.min(...pair) + 0.05)];
}"""


def ring_contrasts(page, wanted):
    found = {}
    for _ in range(30):
        page.keyboard.press("Tab")
        name, ratio = page.evaluate(CONTRAST)
        if name in wanted:
            found[name] = ratio
    assert set(found) == wanted
    return found


@WITHOUT_SW
def test_the_ring_has_contrast_on_a_really_failed_estop(phone_hub, phone_page):  # noqa: F811
    answer_commands(phone_page, lambda route: route.fulfill(status=502, json={}))
    log_in(phone_page, phone_hub)
    expect(phone_page.locator("#fleet .card").first).to_be_visible(timeout=WAIT_MS)
    phone_page.goto(f"{phone_hub.url}/app/worker.html?worker=a")
    expect(phone_page.locator("#estop-status")).to_have_text("Ready")
    phone_page.tap("#estop")
    expect(phone_page.locator("#estop-retry")).to_be_visible(timeout=WAIT_MS)
    for name, ratio in ring_contrasts(phone_page, {"estop", "estop-retry"}).items():
        assert ratio >= 3, (name, ratio)


@WITHOUT_SW
def test_the_last_line_scrolls_clear_of_a_bar_whose_padding_grew(phone_hub, phone_page):  # noqa: F811
    phone_page.goto(f"{phone_hub.url}/app/worker.html?worker=a")
    expect(phone_page.locator("#estop-status")).to_have_text("Ready")
    phone_page.evaluate(
        """() => {
          document.getElementById("log-lines").textContent = "line\\n".repeat(80) + "last";
          document.getElementById("estop-bar").style.paddingBottom = "120px";
        }"""
    )
    phone_page.wait_for_function(
        """() => {
          scrollTo(0, document.documentElement.scrollHeight);
          const box = (id) => document.getElementById(id).getBoundingClientRect();
          return scrollY > 0 && box("log-lines").bottom <= box("estop-bar").top;
        }""",
        timeout=3000,
    )
