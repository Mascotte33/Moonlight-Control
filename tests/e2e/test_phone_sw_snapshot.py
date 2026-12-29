import mimetypes
import re

import pytest
from e2e.test_dashboard_controls import wait_for
from e2e.test_phone_app import (  # noqa: F401 - pytest fixtures
    WAIT_MS,
    connect,
    phone_hub,
    phone_page,
)
from playwright.sync_api import expect

from mlc.agent.dashboard_route import DASHBOARD_DIR
from mlc.hub.phone_route import PHONE_DIR

WORKER = "/app/worker.html?worker=bot%2Fa%20%26%20b"
CONTROLLED = "navigator.serviceWorker.controller !== null"
SCRIPTS = 'Array.from(document.querySelectorAll("script[src]"), (s) => new URL(s.src).pathname)'
CACHED_NEW = """async () => {
  const cache = await caches.open("mlc-phone-shell");
  const reply = await cache.match("/app/shared/estop.js");
  return Boolean(reply) && (await reply.text()).includes("__new");
}"""

REGISTER_SECOND = "navigator.serviceWorker.register('sw.js?second').then(() => null)"
SECOND_CONTROLS = "navigator.serviceWorker.controller.scriptURL.endsWith('?second')"
SECOND_WAITS = "navigator.serviceWorker.getRegistration().then((r) => Boolean(r.waiting))"
SAY_TAKE_OVER = (
    "navigator.serviceWorker.getRegistration().then((r) => r.waiting.postMessage('take-over'))"
)


class Update:
    def __init__(self, page):
        self.held = []
        self.answers = {}
        page.context.route(re.compile(r"/app/"), self.answer)

    def answer(self, route):
        path = route.request.url.split("/app/")[1].split("?")[0]
        if path == "sw.js":
            route.continue_()
        elif self.answers.get(path) == "hold":
            self.held.append(route)
        elif self.answers.get(path) == "error":
            route.fulfill(status=500, body="broken")
        else:
            self.send_new(route)

    def send_new(self, route):
        path = route.request.url.split("/app/")[1].split("?")[0] or "index.html"
        shared = path.startswith("shared/")
        file = DASHBOARD_DIR / path.removeprefix("shared/") if shared else PHONE_DIR / path
        body = file.read_bytes()
        if path.endswith(".js"):
            body += b"\n(window.__new ||= []).push(new URL(document.currentScript.src).pathname);"
        elif path == "worker.html":
            body = body.replace(b"<body ", b'<body data-new="true" ')
        route.fulfill(content_type=mimetypes.guess_type(path)[0], body=body)


def install(page, phone):
    connect(page, phone)
    wait_for(lambda: page.evaluate(CONTROLLED), "no service worker took control")
    return Update(page)


def open_page(page, phone):
    page.goto(f"{phone.url}{WORKER}")
    assert page.evaluate(CONTROLLED)
    expect(page.locator("#estop-status")).to_have_text("Ready", timeout=WAIT_MS)


def assert_all_old(page):
    assert page.locator("body[data-new]").count() == 0
    assert page.evaluate("window.__new || []") == []


def assert_all_new(page):
    assert page.locator("body[data-new]").count() == 1
    assert page.evaluate("window.__new") == page.evaluate(SCRIPTS)


def test_an_update_that_arrives_in_time_is_used_for_the_whole_page(phone_hub, phone_page):  # noqa: F811
    install(phone_page, phone_hub)
    open_page(phone_page, phone_hub)
    assert_all_new(phone_page)


@pytest.mark.parametrize("answer", ["hold", "error"])
@pytest.mark.parametrize("path", ["shared/estop.js", "shared/logs.js"])
def test_one_late_or_broken_file_keeps_the_whole_page_on_the_old_version(
    phone_hub,  # noqa: F811
    phone_page,  # noqa: F811
    answer,
    path,
):
    update = install(phone_page, phone_hub)
    update.answers[path] = answer
    open_page(phone_page, phone_hub)
    assert_all_old(phone_page)
    if answer == "hold":
        assert len(update.held) == 1
        update.send_new(update.held.pop())
        wait_for(lambda: phone_page.evaluate(CACHED_NEW), "the late update was never cached")
        assert_all_old(phone_page)
    update.answers.clear()
    open_page(phone_page, phone_hub)
    assert_all_new(phone_page)


def test_an_update_that_lands_while_the_page_loads_does_not_reach_that_page(phone_hub, phone_page):  # noqa: F811
    update = install(phone_page, phone_hub)
    update.answers["shared/estop.js"] = "hold"
    open_page(phone_page, phone_hub)
    update.send_new(update.held.pop())
    wait_for(lambda: phone_page.evaluate(CACHED_NEW), "the late update was never cached")
    late = phone_page.evaluate("directFetch('/app/shared/logs.js').then((reply) => reply.text())")
    assert "__new" not in late


def test_a_new_service_worker_takes_over_a_page_that_has_loaded(phone_hub, phone_page):  # noqa: F811
    install(phone_page, phone_hub)
    open_page(phone_page, phone_hub)
    phone_page.wait_for_load_state("load")
    assert not phone_page.evaluate(SECOND_CONTROLS)
    phone_page.evaluate(REGISTER_SECOND)
    wait_for(lambda: phone_page.evaluate(SECOND_CONTROLS), "the new one never took over")


def test_a_new_service_worker_waits_until_a_loaded_page_lets_it_in(phone_hub, phone_page):  # noqa: F811
    install(phone_page, phone_hub).answers["register.js"] = "error"
    phone_page.evaluate(
        "caches.open('mlc-phone-shell').then((cache) => cache.delete('/app/register.js'))"
    )
    open_page(phone_page, phone_hub)
    phone_page.context.unroute(re.compile(r"/app/"))
    phone_page.evaluate(REGISTER_SECOND)
    wait_for(lambda: phone_page.evaluate(SECOND_WAITS), "the new one never installed")
    phone_page.wait_for_timeout(500)
    assert not phone_page.evaluate(SECOND_CONTROLS)
    phone_page.evaluate(SAY_TAKE_OVER)
    wait_for(lambda: phone_page.evaluate(SECOND_CONTROLS), "the new one never took over")
