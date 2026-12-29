import re
import time

import pytest
from e2e.conftest import run_stack
from e2e.test_dashboard_estop import released, wait_released
from e2e.test_dashboard_panels import png
from e2e.test_phone_app import (  # noqa: F401 - pytest fixtures
    NAME,
    PHONE,
    WAIT_MS,
    WITHOUT_SW,
    assert_fits,
    open_with_estop_script_held,
    open_worker,
    phone_hub,
    phone_page,
)
from playwright.sync_api import expect

WORKER = "/app/worker.html?worker=bot%2Fa%20%26%20b"
LOOK = """() => {
  const canvas = document.createElement("canvas").getContext("2d", { willReadFrequently: true });
  const rgba = (css) => {
    canvas.clearRect(0, 0, 1, 1);
    canvas.fillStyle = css;
    canvas.fillRect(0, 0, 1, 1);
    const [r, g, b, a] = canvas.getImageData(0, 0, 1, 1).data;
    return [r, g, b, a / 255];
  };
  const lum = (c) => c.slice(0, 3)
    .map((v) => v / 255)
    .map((v) => (v <= 0.04045 ? v / 12.92 : ((v + 0.055) / 1.055) ** 2.4))
    .reduce((sum, v, i) => sum + v * [0.2126, 0.7152, 0.0722][i], 0);
  const over = (top, under) => [0, 1, 2].map((i) => top[i] * top[3] + under[i] * (1 - top[3]));
  const ground = (element) => {
    const layers = [];
    for (let at = element; at; at = at.parentElement) {
      const picture = at.id === "screenshot-panel" && at.querySelector("img").checkVisibility();
      if (picture) { layers.push([255, 255, 255, 1]); break; }
      const colour = rgba(getComputedStyle(at).backgroundColor);
      layers.push(colour);
      if (colour[3] === 1) break;
    }
    return layers.reverse().reduce((under, top) => over(top, under), [255, 255, 255]);
  };
  const texts = [];
  for (const element of document.querySelectorAll("body *")) {
    const own = [...element.childNodes].some((n) => n.nodeType === 3 && n.textContent.trim());
    const box = element.getBoundingClientRect();
    if (!own || box.width < 2 || !element.checkVisibility()) continue;
    const style = getComputedStyle(element);
    const pair = [lum(rgba(style.color)), lum(ground(element))].sort((a, b) => b - a);
    texts.push({
      name: element.id || element.dataset.field || element.tagName,
      size: parseFloat(style.fontSize),
      contrast: (pair[0] + 0.05) / (pair[1] + 0.05),
    });
  }
  const targets = [...document.querySelectorAll("a, button")]
    .filter((element) => element.checkVisibility())
    .map((element) => {
      const box = element.getBoundingClientRect();
      return { name: element.id || element.className, width: box.width, height: box.height };
    });
  return { texts, targets };
}"""


@pytest.fixture
def firmware_stack(request):
    yield from run_stack(firmware=True, scenario=getattr(request, "param", "hunt"))


def fleet_row(**changes):
    row = {"name": NAME, "status": "ok", "bot_status": "ok", "bot_state": "running"}
    return row | {"live_mode": False, "state_age_s": 0, "error": None} | changes


def open_with(page, phone, row):
    page.route("**/api/fleet", lambda route: route.fulfill(json={"workers": [row]}))
    page.route(
        "**/api/worker/screenshot?*",
        lambda route: route.fulfill(status=200, body=png(64, 36), content_type="image/png"),
    )
    page.goto(f"{phone.url}/app/")
    page.evaluate("(t) => localStorage.setItem('mlc.token', t)", phone.token)
    page.goto(f"{phone.url}{WORKER}")
    expect(page.locator("#screenshot-img")).to_be_visible(timeout=WAIT_MS)


def assert_readable(page):
    look = page.evaluate(LOOK)
    assert len(look["texts"]) > 8
    assert [text for text in look["texts"] if text["contrast"] < 4.5] == []
    small = [t for t in look["targets"] if t["width"] < 44 or t["height"] < 44]
    assert small == []
    assert_button_labels_fit(page)
    return look


def assert_estop_under_the_finger(page):
    hit = page.evaluate(
        """() => {
          const box = document.getElementById("estop").getBoundingClientRect();
          const inside = box.top >= 0 && box.bottom <= innerHeight && box.right <= innerWidth;
          const at = document.elementFromPoint(box.x + box.width / 2, box.y + box.height / 2);
          return inside && at !== null && at.closest("#estop") !== null;
        }"""
    )
    assert hit


def assert_button_labels_fit(page):
    spilled = page.evaluate(
        """() => [...document.querySelectorAll("button")]
          .filter((button) => button.checkVisibility() && button.textContent.trim())
          .filter((button) => {
            const range = document.createRange();
            range.selectNodeContents(button.lastChild);
            const text = range.getBoundingClientRect();
            const box = button.getBoundingClientRect();
            const inside = text.left >= box.left + 4 && text.right <= box.right - 4 &&
              text.top >= box.top && text.bottom <= box.bottom;
            return !inside || range.getClientRects().length !== 1;
          })
          .map((button) => button.id)"""
    )
    assert spilled == []


def scroll_to(page, share):
    page.wait_for_function(
        """() => document.body.style.getPropertyValue("--bar") ===
          `${document.getElementById("estop-bar").offsetHeight}px`"""
    )
    page.evaluate("(s) => scrollTo(0, s * document.documentElement.scrollHeight)", share)
    page.wait_for_timeout(100)


@pytest.mark.parametrize(
    ("changes", "kind", "word"),
    [
        ({}, "running", "Running"),
        ({"bot_state": "paused"}, "paused", "Paused"),
        ({"bot_state": "starting"}, "busy", "Starting"),
        ({"bot_state": "stopping"}, "busy", "Stopping"),
        ({"bot_state": "stopped"}, "stopped", "Stopped"),
        ({"bot_state": "error"}, "error", "Error"),
        ({"status": "stale"}, "stale", "Stale"),
        ({"status": "unreachable"}, "unreachable", "Unreachable"),
    ],
)
def test_every_state_is_a_readable_word_and_the_largest_text(
    phone_hub,  # noqa: F811
    phone_page,  # noqa: F811
    changes,
    kind,
    word,
):
    open_with(phone_page, phone_hub, fleet_row(**changes))
    expect(phone_page.locator("#card")).to_have_attribute("data-kind", kind, timeout=WAIT_MS)
    state = phone_page.locator('#card [data-field="state"]')
    assert state.inner_text().lower() == word.lower()
    unknown = kind in ("stale", "unreachable")
    live = phone_page.locator('#card [data-field="live"]')
    expect(live).to_have_text("live_mode unknown" if unknown else "live_mode off")
    picture = phone_page.locator("#screenshot-img")
    dimmed = picture.evaluate("(img) => getComputedStyle(img).filter")
    assert dimmed == ("grayscale(1) brightness(0.4)" if unknown else "none")
    texts = {text["name"]: text["size"] for text in assert_readable(phone_page)["texts"]}
    assert texts.pop("state") > max(texts.values())
    assert_fits(phone_page)


@pytest.mark.parametrize(
    ("live", "words"),
    [(True, "LIVE MODE ON"), (False, "live_mode off"), (None, "live_mode unknown")],
)
def test_live_mode_is_said_in_words(phone_hub, phone_page, live, words):  # noqa: F811
    open_with(phone_page, phone_hub, fleet_row(live_mode=live))
    expect(phone_page.locator("#card")).to_have_attribute("data-kind", "running", timeout=WAIT_MS)
    assert phone_page.locator('#card [data-field="live"]').inner_text() == words
    assert_readable(phone_page)


def test_a_picture_is_dimmed_as_soon_as_the_hub_stops_answering(phone_hub, phone_page):  # noqa: F811
    open_with(phone_page, phone_hub, fleet_row())
    expect(phone_page.locator("#card")).to_have_attribute("data-kind", "running", timeout=WAIT_MS)
    phone_page.route("**/api/fleet", lambda route: route.abort())
    expect(phone_page.locator("#card")).to_have_attribute("data-kind", "stale", timeout=25_000)
    expect(phone_page.locator("#screenshot-img")).to_have_css(
        "filter", "grayscale(1) brightness(0.4)"
    )


def last_line_gap(page):
    return page.evaluate(
        """() => {
          const range = document.createRange();
          const text = document.getElementById("log-lines").firstChild;
          range.setStart(text, text.length - 1);
          range.setEnd(text, text.length);
          const bar = document.getElementById("estop-bar").getBoundingClientRect();
          return bar.top - range.getBoundingClientRect().bottom;
        }"""
    )


def test_estop_stays_under_the_finger_and_the_last_line_clears_the_bar(phone_hub, phone_page):  # noqa: F811
    lines = [f"line {number} " + "x" * (number % 90) for number in range(200)]
    phone_hub.bots.log_file.write_text("\n".join(lines) + "\n")
    open_worker(phone_page, phone_hub)
    expect(phone_page.locator("#log-lines")).to_contain_text("line 199", timeout=WAIT_MS)
    for share in (0, 0.5, 1):
        scroll_to(phone_page, share)
        assert_estop_under_the_finger(phone_page)
    assert last_line_gap(phone_page) > 0
    phone_page.route("**/api/worker/command?*", lambda route: route.abort())
    phone_page.tap("#pause")
    expect(phone_page.locator("#control-retry")).to_be_visible(timeout=WAIT_MS)
    phone_page.tap("#estop")
    expect(phone_page.locator("#estop-retry")).to_be_visible(timeout=WAIT_MS)
    scroll_to(phone_page, 1)
    assert last_line_gap(phone_page) > 0
    assert_estop_under_the_finger(phone_page)
    assert_readable(phone_page)
    assert_fits(phone_page)
    phone_page.unroute("**/api/worker/command?*")
    before = len(released(phone_hub.bots))
    phone_page.tap("#estop")
    expect(phone_page.locator("#estop-bar")).to_have_attribute(
        "data-outcome", "confirmed", timeout=WAIT_MS
    )
    wait_released(phone_hub.bots, before + 1)
    assert_readable(phone_page)


def test_one_tap_sends_estop_while_the_worker_is_unreachable(phone_hub, phone_page):  # noqa: F811
    asked = []
    phone_page.on("dialog", lambda dialog: (asked.append(dialog.message), dialog.dismiss()))
    sent = []
    phone_page.on("request", lambda r: sent.append(r.url) if r.method == "POST" else None)
    open_with(phone_page, phone_hub, fleet_row(status="unreachable"))
    expect(phone_page.locator("#card")).to_have_attribute(
        "data-kind", "unreachable", timeout=WAIT_MS
    )
    assert_estop_under_the_finger(phone_page)
    before = len(released(phone_hub.bots))
    phone_page.tap("#estop")
    expect(phone_page.locator("#estop-bar")).to_have_attribute(
        "data-outcome", "confirmed", timeout=WAIT_MS
    )
    wait_released(phone_hub.bots, before + 1)
    assert (len(sent), asked) == (1, [])


@WITHOUT_SW
def test_estop_is_under_the_finger_and_readable_before_its_script_loads(phone_hub, phone_page):  # noqa: F811
    held = open_with_estop_script_held(phone_page, phone_hub)
    assert_estop_under_the_finger(phone_page)
    phone_page.tap("#estop", no_wait_after=True)
    expect(phone_page.locator("#estop-status")).to_contain_text("not sent yet")
    expect(phone_page.locator("#estop-status")).to_be_in_viewport()
    assert_readable(phone_page)
    held[0].continue_()
    expect(phone_page.locator("#estop-bar")).to_have_attribute(
        "data-outcome", "confirmed", timeout=WAIT_MS
    )


@WITHOUT_SW
def test_the_not_sent_warning_never_covers_estop(phone_hub, phone_page):  # noqa: F811
    held = open_with_estop_script_held(phone_page, phone_hub, ["shared/early_estop.js"])
    phone_page.tap("#estop", no_wait_after=True)
    warning = phone_page.locator("#estop-unsent")
    expect(warning).to_be_visible()
    assert_estop_under_the_finger(phone_page)
    box = warning.bounding_box()
    assert box["y"] + box["height"] <= phone_page.locator("#estop").bounding_box()["y"]
    assert_readable(phone_page)
    assert_fits(phone_page)
    held[0].continue_()
    expect(phone_page.locator("#estop-bar")).to_have_attribute(
        "data-outcome", "confirmed", timeout=WAIT_MS
    )


@WITHOUT_SW
def test_the_outcome_colours_the_estop_note(phone_hub, phone_page):  # noqa: F811
    held = open_with_estop_script_held(phone_page, phone_hub)
    note = phone_page.locator("#estop-note")
    expect(note).to_have_css("background-color", "rgba(0, 0, 0, 0)")
    phone_page.tap("#estop", no_wait_after=True)
    expect(note).to_have_css("background-color", "rgb(255, 184, 77)")
    held[0].continue_()
    expect(note).to_have_css("background-color", "rgb(123, 224, 164)", timeout=WAIT_MS)


def test_the_bar_and_the_back_button_stay_out_of_the_safe_area(phone_hub, phone_page):  # noqa: F811
    open_worker(phone_page, phone_hub)
    session = phone_page.context.new_cdp_session(phone_page)
    insets = {"top": 47, "bottom": 60, "left": 30, "right": 30}
    session.send("Emulation.setSafeAreaInsetsOverride", {"insets": insets})
    deadline = time.monotonic() + WAIT_MS / 1000
    while phone_page.locator(".round").first.bounding_box()["y"] < insets["top"]:
        assert time.monotonic() < deadline, "the back button is under the status bar"
        phone_page.wait_for_timeout(50)
    estop = phone_page.locator("#estop").bounding_box()
    assert estop["y"] + estop["height"] <= PHONE["height"] - insets["bottom"]
    assert estop["x"] + estop["width"] <= PHONE["width"] - insets["right"]
    assert phone_page.locator("#controls").bounding_box()["x"] >= insets["left"]
    assert_fits(phone_page)


def test_the_back_button_opens_the_fleet(phone_hub, phone_page):  # noqa: F811
    open_worker(phone_page, phone_hub)
    phone_page.get_by_role("link", name="Back to the fleet").tap()
    expect(phone_page).to_have_url(re.compile(r"/app/$"))
    expect(phone_page.locator("#fleet .card")).to_have_count(2, timeout=WAIT_MS)
