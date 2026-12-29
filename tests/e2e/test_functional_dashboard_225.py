import os
import secrets
import shutil
import socket
import tempfile
import threading
import urllib.parse
from contextlib import ExitStack
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path

import pytest
from conftest import Stack, script, start, wait_healthy
from own_port import start_on_own_port
from playwright.sync_api import expect

LIVE_S = 10_000


@pytest.fixture
def killable_stack():
    root = Path(tempfile.mkdtemp(prefix="mlcft", dir="/tmp"))  # noqa: S108 - AF_UNIX socket paths are limited to 107 bytes
    token = secrets.token_hex(32)
    dropped = ("MLC_", "DISPLAY", "WAYLAND_DISPLAY", "XDG_SESSION_TYPE")
    env = {k: v for k, v in os.environ.items() if not k.startswith(dropped)}
    env |= {"NO_PROXY": "127.0.0.1", "no_proxy": "127.0.0.1"}
    agent_env = env | {
        "MLC_BIND": "127.0.0.1",
        "MLC_TOKEN": token,
        "MLC_STATE_FILE": str(root / "state.json"),
        "MLC_COMMAND_ENDPOINT": f"ipc://{root}/command",
    }
    bot = [
        script("mlc-fake-bot"),
        "--scenario=hunt",
        "--rate=20",
        f"--state-endpoint=ipc://{root}/telemetry",
        f"--command-endpoint=ipc://{root}/command",
        f"--state-file={root / 'state.json'}",
    ]
    logs = [root / "bot.out", root / "agent.out"]
    with ExitStack() as stack:
        stack.callback(shutil.rmtree, root, ignore_errors=True)
        bot_proc = start(stack, bot, env, logs[0])

        def launch(port):
            return start(stack, [script("mlc-agent")], agent_env | {"MLC_PORT": str(port)}, logs[1])

        agent, port = start_on_own_port(launch, logs[1])
        url = f"http://127.0.0.1:{port}"
        procs = [bot_proc, agent]
        wait_healthy(url, procs, logs)
        yield Stack(url, token, logs), procs


class Recorder(BaseHTTPRequestHandler):
    seen: list

    def do_GET(self):
        self.server.seen.append((self.path, dict(self.headers)))
        self.send_response(200)
        self.send_header("Access-Control-Allow-Origin", "*")
        self.send_header("Content-Type", "application/json")
        self.end_headers()
        self.wfile.write(b'{"status": "ok"}')

    def log_message(self, *args):
        pass


@pytest.fixture
def other_host():
    server = ThreadingHTTPServer(("127.0.0.1", 0), Recorder)
    server.seen = []
    thread = threading.Thread(target=server.serve_forever, daemon=True)
    thread.start()
    yield server
    server.shutdown()
    server.server_close()


def login(page, stack, token):
    page.goto(f"{stack.url}/dashboard/")
    page.fill("#token", token)
    page.click("button[type=submit]")


def test_state_redirect_to_another_host_does_not_carry_the_token(
    dashboard_stack, browser_page, other_host
):
    target = f"http://127.0.0.1:{other_host.server_address[1]}/collect"
    browser_page.route(
        "**/state",
        lambda route: route.fulfill(
            status=302, headers={"Location": target, "Cache-Control": "no-store"}
        ),
    )
    login(browser_page, dashboard_stack, dashboard_stack.token)
    expect(browser_page.locator("#error")).to_be_visible(timeout=LIVE_S)
    expect(browser_page.locator("#board")).to_be_hidden()
    leaked = [
        h for _, headers in other_host.seen for h in headers.values() if dashboard_stack.token in h
    ]
    assert leaked == []
    assert browser_page.evaluate("sessionStorage.length") == 0


def test_wrong_token_in_plain_or_percent_encoded_form_never_shows_in_error_text(
    dashboard_stack, browser_page
):
    wrong = secrets.token_hex(16) + "/+="
    login(browser_page, dashboard_stack, wrong)
    expect(browser_page.locator("#error")).to_contain_text("Wrong token", timeout=LIVE_S)
    text = browser_page.locator("body").inner_text()
    for form in (wrong, urllib.parse.quote(wrong, safe=""), dashboard_stack.token):
        assert form not in text


def test_agent_401_body_never_echoes_the_presented_token(dashboard_stack):
    import httpx

    wrong = secrets.token_hex(32)
    reply = httpx.get(f"{dashboard_stack.url}/state", headers={"Authorization": f"Bearer {wrong}"})
    assert reply.status_code == 401
    for form in (wrong, urllib.parse.quote(wrong, safe="")):
        assert form not in reply.text
        assert form not in str(reply.headers)


def test_agent_killed_mid_stream_shows_disconnected(killable_stack, browser_page):
    stack, procs = killable_stack
    login(browser_page, stack, stack.token)
    expect(browser_page.locator("#bot-status")).to_have_text("ok", timeout=LIVE_S)
    procs[1].kill()
    procs[1].wait(5)
    expect(browser_page.locator("#bot-status")).to_have_text("disconnected", timeout=LIVE_S)


def test_agent_down_before_login_shows_unreachable_and_keeps_no_token(killable_stack, browser_page):
    stack, procs = killable_stack
    browser_page.goto(f"{stack.url}/dashboard/")
    procs[1].kill()
    procs[1].wait(5)
    browser_page.fill("#token", stack.token)
    browser_page.click("button[type=submit]")
    expect(browser_page.locator("#error")).to_contain_text("unreachable", timeout=LIVE_S)
    expect(browser_page.locator("#board")).to_be_hidden()
    assert browser_page.evaluate("sessionStorage.length") == 0


def test_bot_killed_is_not_shown_as_ok(killable_stack, browser_page):
    stack, procs = killable_stack
    login(browser_page, stack, stack.token)
    expect(browser_page.locator("#bot-status")).to_have_text("ok", timeout=LIVE_S)
    procs[0].kill()
    procs[0].wait(5)
    expect(browser_page.locator("#bot-status")).not_to_have_text("ok", timeout=LIVE_S)


def raw_get(url, path, method="GET"):
    host, port = url.removeprefix("http://").split(":")
    with socket.create_connection((host, int(port)), timeout=5) as sock:
        sock.sendall(
            f"{method} {path} HTTP/1.1\r\nHost: {host}\r\nConnection: close\r\n\r\n".encode()
        )
        data = b""
        while chunk := sock.recv(65536):
            data += chunk
    return data.decode(errors="replace")


@pytest.mark.parametrize(
    "path",
    [
        "/dashboard/../state",
        "/dashboard/%2e%2e/state",
        "/dashboard/..%2fstate",
        "/dashboard//../../state",
        "/dashboard/;/../state",
        "/dashboard%2fstate",
        "/dashboard/%2e%2e/%2e%2e/%2e%2e/%2e%2e/pyproject.toml",
        "/dashboard/../../../../../../etc/passwd",
        "/DASHBOARD/",
        "//state",
    ],
)
def test_unnormalised_paths_on_the_real_server_never_leak(dashboard_stack, path):
    reply = raw_get(dashboard_stack.url, path)
    status = reply.split("\r\n", 1)[0]
    assert status.split()[1] in ("401", "404"), status
    for leak in ('"snapshot"', "root:", "[project]"):
        assert leak not in reply


@pytest.mark.parametrize("method", ["OPTIONS", "TRACE", "POST", "DELETE"])
def test_non_read_methods_on_the_real_server_need_the_token(dashboard_stack, method):
    assert raw_get(dashboard_stack.url, "/dashboard/", method).split()[1] == "401"
