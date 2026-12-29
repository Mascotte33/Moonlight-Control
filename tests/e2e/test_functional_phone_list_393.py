import pytest
from e2e.test_phone_app import (  # noqa: F401
    WAIT_MS,
    WITHOUT_SW,
    a_picture,
    asked,
    card,
    dimmed,
    open_list,
    phone_hub,
    phone_page,
    picture_of,
    tick,
    worker_row,
)
from playwright.sync_api import expect

WATCH = """
window.bright = [];
const look = () => {
  for (const card of document.querySelectorAll("#fleet .card")) {
    const image = card.querySelector('[data-field="picture"]');
    if (card.dataset.kind === "running" || image.hidden) continue;
    if (card.querySelector(".shot").dataset.old !== "true")
      window.bright.push(card.dataset.kind);
  }
};
new MutationObserver(look).observe(document.getElementById("fleet"),
  { subtree: true, childList: true, attributes: true });
"""


@WITHOUT_SW
@pytest.mark.parametrize(
    "change",
    [{"bot_state": "paused"}, {"bot_state": "error"}, {"state_age_s": 100}],
    ids=["paused", "error", "stale"],
)
def test_a_new_picture_of_a_worker_that_is_not_running_is_never_bright(
    phone_hub,  # noqa: F811
    phone_page,  # noqa: F811
    change,
):
    open_list(phone_page, phone_hub, [worker_row("a", **change)])
    phone_page.evaluate(WATCH)
    tick(phone_page, 35)
    assert len(asked(phone_page)) >= 2
    expect(picture_of(phone_page)).to_be_visible()
    assert dimmed(phone_page)
    assert phone_page.evaluate("window.bright") == []


@WITHOUT_SW
def test_a_hung_picture_is_asked_again_after_its_timeout(phone_hub, phone_page):  # noqa: F811
    held = []
    open_list(phone_page, phone_hub, [worker_row("a")], picture=lambda route: held.append(route))
    tick(phone_page, 35)
    assert len(held) >= 2
    expect(card(phone_page)).to_contain_text("RUNNING")


@WITHOUT_SW
def test_the_picture_is_dimmed_when_the_hub_stops_answering(phone_hub, phone_page):  # noqa: F811
    hold = [False]
    open_list(
        phone_page,
        phone_hub,
        [worker_row("a")],
        picture=lambda route: None if hold[0] else a_picture(route),
    )
    tick(phone_page, 2)
    expect(picture_of(phone_page)).to_be_visible()
    hold[0] = True
    phone_page.route("**/api/fleet", lambda route: None)
    tick(phone_page, 14)
    expect(card(phone_page)).to_have_attribute("data-kind", "stale", timeout=WAIT_MS)
    assert dimmed(phone_page)


@WITHOUT_SW
def test_a_401_returns_to_the_token_screen_and_releases_the_pictures(
    phone_hub,  # noqa: F811
    phone_page,  # noqa: F811
):
    open_list(phone_page, phone_hub, [worker_row("a"), worker_row("b")])
    tick(phone_page, 3)
    assert phone_page.evaluate("alive.size") == 2
    phone_page.route("**/api/fleet", lambda route: route.fulfill(status=401, json={}))
    tick(phone_page, 4)
    expect(phone_page.locator("#login")).to_be_visible()
    before = len(asked(phone_page))
    tick(phone_page, 20)
    assert len(asked(phone_page)) == before
    assert phone_page.evaluate("alive.size") == 0


@WITHOUT_SW
@pytest.mark.parametrize(
    "change",
    [{"bot_state": "stopped"}, {"bot_state": "paused"}, {"state_age_s": 100}],
    ids=["stopped", "paused", "stale"],
)
def test_a_picture_is_bright_again_only_once_a_new_one_lands_after_resume(
    phone_hub,  # noqa: F811
    phone_page,  # noqa: F811
    change,
):
    rows = [worker_row("a", **change)]
    hold = [False]
    open_list(
        phone_page,
        phone_hub,
        rows,
        picture=lambda route: None if hold[0] else a_picture(route),
    )
    tick(phone_page, 2)
    expect(picture_of(phone_page)).to_be_visible()
    assert dimmed(phone_page)
    hold[0] = True
    rows[0].clear()
    rows[0].update(worker_row("a"))
    tick(phone_page, 3)
    expect(card(phone_page)).to_have_attribute("data-kind", "running")
    assert dimmed(phone_page)
    hold[0] = False
    tick(phone_page, 32)
    expect(card(phone_page).locator(".shot")).to_have_attribute(
        "data-old", "false", timeout=WAIT_MS
    )
