import json
import os
import re
import secrets
import signal
import time
from contextlib import ExitStack
from dataclasses import dataclass

import httpx
import pytest
from e2e.conftest import Stack, free_port, script, start
from e2e.test_dashboard_estop import bot_state, released, wait_released
from e2e.tls_proxy import https_front
from playwright.sync_api import expect, sync_playwright

WAIT_MS = 15_000
STALE_MS = 25_000
NAME = "bot/a & b"
PHONE = {"width": 375, "height": 812}


@dataclass
class Phone:
    url: str
    token: str
    bots: Stack
    hub: object


@pytest.fixture
def phone_hub(firmware_stack, tmp_path):
    port = free_port()
    token = secrets.token_hex(32)
    (tmp_path / "hub.token").write_text(token)
    (tmp_path / "hub.token").chmod(0o600)
    targets = [
        {"targets": [firmware_stack.url.removeprefix("http://")], "labels": {"worker": NAME}},
        {"targets": [f"127.0.0.1:{free_port()}"], "labels": {"worker": "gone"}},
    ]
    (tmp_path / "agents.json").write_text(json.dumps(targets))
    env = {k: v for k, v in os.environ.items() if not k.startswith("MLC_")} | {
        "MLC_HUB_BIND": "127.0.0.1",
        "MLC_HUB_PORT": str(port),
        "MLC_HUB_TOKEN_FILE": str(tmp_path / "hub.token"),
        "MLC_HUB_TARGETS": str(tmp_path / "agents.json"),
        "MLC_TOKEN": firmware_stack.token,
    }
    with ExitStack() as stack:
        log = tmp_path / "hub.out"
        proc = start(stack, [script("mlc-hub")], env, log)
        deadline = time.monotonic() + 20
        while True:
            assert proc.poll() is None, log.read_text()
            assert time.monotonic() < deadline, log.read_text()
            try:
                if httpx.get(f"http://127.0.0.1:{port}/app/", timeout=1).status_code == 200:
                    break
            except httpx.TransportError:
                time.sleep(0.05)
        url = stack.enter_context(https_front(port, tmp_path))
        yield Phone(url, token, firmware_stack, proc)


@pytest.fixture
def phone_page():
    with sync_playwright() as pw:
        browser = pw.chromium.launch(args=["--ignore-certificate-errors"])
        context = browser.new_context(viewport=PHONE, is_mobile=True, has_touch=True)
        page = context.new_page()
        page.problems = []
        page.on("pageerror", lambda error: page.problems.append(str(error)))
        try:
            yield page
            assert page.problems == []
        finally:
            context.close()
            browser.close()


def connect(page, phone):
    page.goto(f"{phone.url}/app/")
    page.fill("#token", phone.token)
    page.tap("#login button")
    expect(page.locator("#fleet .card")).to_have_count(2, timeout=WAIT_MS)


def card(page, index=0):
    return page.locator(".card").nth(index)


def open_worker(page, phone):
    connect(page, phone)
    card(page).tap()
    expect(page.locator("#worker-name")).to_have_text(NAME)
    expect(page.locator("#card")).to_have_attribute("data-kind", "running", timeout=WAIT_MS)


def assert_fits(page):
    assert page.evaluate("document.documentElement.scrollWidth") <= PHONE["width"]


def test_the_app_is_installable_over_https_and_keeps_only_the_shell(phone_hub, phone_page):
    open_worker(phone_page, phone_hub)
    assert phone_page.evaluate("isSecureContext && location.protocol") == "https:"
    scope = phone_page.evaluate("navigator.serviceWorker.ready.then((r) => r.scope)")
    assert scope == f"{phone_hub.url}/app/"
    session = phone_page.context.new_cdp_session(phone_page)
    manifest = session.send("Page.getAppManifest")
    assert manifest["url"] == f"{phone_hub.url}/app/manifest.webmanifest"
    assert manifest["errors"] == []
    assert session.send("Page.getInstallabilityErrors")["installabilityErrors"] == []
    phone_page.reload()
    expect(phone_page.locator("#logs-panel")).to_have_attribute(
        "data-outcome", re.compile("confirmed|failed"), timeout=WAIT_MS
    )
    cached = phone_page.evaluate(
        """async () => {
          const urls = [];
          for (const name of await caches.keys())
            for (const r of await (await caches.open(name)).keys())
              urls.push(new URL(r.url).pathname);
          return urls;
        }"""
    )
    assert len(cached) > 10
    assert all(path.startswith("/app/") for path in cached)


def test_the_fleet_shows_state_and_a_dead_worker_apart(phone_hub, phone_page):
    connect(phone_page, phone_hub)
    expect(card(phone_page)).to_have_attribute("data-kind", "running", timeout=WAIT_MS)
    expect(card(phone_page)).to_contain_text(NAME)
    expect(card(phone_page)).to_contain_text("live_mode off")
    expect(card(phone_page, 1)).to_have_attribute("data-kind", "unreachable")
    expect(card(phone_page, 1)).to_contain_text("live_mode unknown")
    assert_fits(phone_page)


def test_the_token_is_entered_once_and_can_be_forgotten(phone_hub, phone_page):
    connect(phone_page, phone_hub)
    again = phone_page.context.new_page()
    again.goto(f"{phone_hub.url}/app/")
    expect(again.locator("#fleet .card")).to_have_count(2, timeout=WAIT_MS)
    again.tap("#forget")
    again.reload()
    expect(again.locator("#login")).to_be_visible()


@pytest.mark.parametrize("wrong", ["w" * 64, "żółw token"])
def test_a_wrong_token_shows_a_clear_error_and_is_not_kept(phone_hub, phone_page, wrong):
    phone_page.goto(f"{phone_hub.url}/app/")
    phone_page.fill("#token", wrong)
    phone_page.tap("#login button")
    expect(phone_page.locator("#error")).to_contain_text("token", timeout=WAIT_MS)
    expect(phone_page.locator("#login")).to_be_visible()
    assert phone_page.evaluate("localStorage.length") == 0


@pytest.mark.parametrize(
    ("button", "state"), [("estop", "stopped"), ("stop", "stopped"), ("pause", "paused")]
)
def test_every_stop_button_releases_all_inputs(phone_hub, phone_page, button, state):
    open_worker(phone_page, phone_hub)
    before = len(released(phone_hub.bots))
    phone_page.tap(f"#{button}")
    bar = "#estop-bar" if button == "estop" else "#control-bar"
    expect(phone_page.locator(bar)).to_have_attribute("data-outcome", "confirmed", timeout=WAIT_MS)
    wait_released(phone_hub.bots, before + 1)
    assert bot_state(phone_hub.bots) == state
    expect(phone_page.locator("#card")).to_have_attribute("data-kind", state, timeout=WAIT_MS)


def test_logs_come_through_the_hub_and_the_page_fits(phone_hub, phone_page):
    phone_hub.bots.log_file.write_text("first line\n" + "x" * 500 + "\n")
    open_worker(phone_page, phone_hub)
    expect(phone_page.locator("#log-lines")).to_contain_text("first line", timeout=WAIT_MS)
    assert_fits(phone_page)


def test_estop_works_while_the_card_is_stale(phone_hub, phone_page):
    phone_page.route("**/api/fleet", lambda route: route.abort())
    phone_page.goto(f"{phone_hub.url}/app/")
    phone_page.evaluate("(t) => localStorage.setItem('mlc.token', t)", phone_hub.token)
    phone_page.goto(f"{phone_hub.url}/app/worker.html?worker=bot%2Fa%20%26%20b")
    expect(phone_page.locator("#card")).to_contain_text("STALE")
    before = len(released(phone_hub.bots))
    phone_page.tap("#estop")
    expect(phone_page.locator("#estop-bar")).to_have_attribute(
        "data-outcome", "confirmed", timeout=WAIT_MS
    )
    wait_released(phone_hub.bots, before + 1)
    expect(phone_page.locator("#card")).to_contain_text("STALE")


def test_a_silent_hub_or_bot_is_never_shown_as_running(phone_hub, phone_page):
    connect(phone_page, phone_hub)
    expect(card(phone_page)).to_have_attribute("data-kind", "running", timeout=WAIT_MS)
    phone_hub.hub.send_signal(signal.SIGSTOP)
    try:
        expect(card(phone_page)).to_have_attribute("data-kind", "stale", timeout=STALE_MS)
        expect(card(phone_page)).to_contain_text("live_mode unknown")
    finally:
        phone_hub.hub.send_signal(signal.SIGCONT)
    expect(card(phone_page)).to_have_attribute("data-kind", "running", timeout=STALE_MS)
    phone_hub.bots.bot.kill()
    expect(card(phone_page)).to_have_attribute("data-kind", "stale", timeout=STALE_MS)


def test_estop_says_failed_when_the_hub_is_gone_and_the_app_still_opens(phone_hub, phone_page):
    open_worker(phone_page, phone_hub)
    phone_page.evaluate("navigator.serviceWorker.ready.then(() => null)")
    phone_page.reload()
    phone_hub.hub.kill()
    phone_page.reload()
    expect(phone_page.locator("#worker-name")).to_have_text(NAME)
    phone_page.tap("#estop")
    expect(phone_page.locator("#estop-bar")).to_have_attribute(
        "data-outcome", "failed", timeout=WAIT_MS
    )
    expect(phone_page.locator("#card")).not_to_have_attribute("data-kind", "running")
