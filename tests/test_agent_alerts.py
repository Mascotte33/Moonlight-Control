import json
import logging
import os
import threading
import time
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

import pytest
from fastapi.testclient import TestClient

from mlc.agent.alert_sender import TelegramSender, sender_from_env
from mlc.agent.alert_watcher import AlertDispatcher, AlertWatcher
from mlc.agent.alerts import AlertTracker, conditions
from mlc.agent.app import create_app
from mlc.sim.fake_bot import FakeBot, write_state_file

TOKEN = "123456:SECRET-token-value"  # noqa: S105 - fake token, never sent to Telegram
AGENT_TOKEN = "agent-" + "a" * 40


def snapshot(state="running", tripped=()):
    snap = FakeBot().step()
    snap["bot"]["state"] = state
    snap["safety"]["tripped"] = list(tripped)
    return snap


class FakeSender:
    def __init__(self, fail=None, block=None):
        self.sent = []
        self.fail = fail
        self.block = block
        self.got = threading.Event()

    def __call__(self, text):
        if self.block is not None:
            self.block.wait(5)
        self.sent.append(text)
        self.got.set()
        if self.fail is not None:
            raise self.fail


def wait_for(predicate, timeout=3.0):
    end = time.monotonic() + timeout
    while time.monotonic() < end:
        if predicate():
            return True
        time.sleep(0.02)
    return False


@pytest.mark.parametrize(
    ("snap", "status", "expected"),
    [
        (snapshot(), "ok", set()),
        (snapshot(tripped=["hp_critical"]), "ok", {"safety:hp_critical"}),
        (snapshot("error"), "ok", {"bot:error"}),
        (snapshot("stopped"), "ok", {"bot:stopped"}),
        (snapshot("paused"), "ok", set()),
        (snapshot(), "stale", {"status:stale"}),
        (None, "no_bot", {"status:no_bot"}),
        (None, "invalid", {"status:invalid"}),
        (None, "unreadable", {"status:unreadable"}),
    ],
)
def test_conditions_cover_every_alert_kind(snap, status, expected):
    assert conditions(snap, status) == frozenset(expected)


def test_one_message_per_change_not_per_snapshot():
    tracker = AlertTracker(clock=lambda: 0.0)
    assert tracker.observe(snapshot(), "ok") is None
    first = tracker.observe(snapshot(tripped=["stuck"]), "ok")
    assert first is not None and "stuck" in first
    for _ in range(10):
        assert tracker.observe(snapshot(tripped=["stuck"]), "ok") is None
    second = tracker.observe(snapshot(tripped=["stuck", "black_frame"]), "ok")
    assert second is not None and "black_frame" in second and "stuck" not in second


def test_new_safety_entry_is_not_repeated_across_a_blind_spell():
    tracker = AlertTracker(clock=lambda: 0.0)
    tracker.observe(snapshot(tripped=["stuck"]), "ok")
    assert "invalid" in tracker.observe(None, "invalid")
    assert tracker.observe(snapshot(tripped=["stuck"]), "ok") is None


def test_unreadable_state_alerts_once_and_keeps_safety_entries():
    tracker = AlertTracker(clock=lambda: 0.0)
    tracker.observe(snapshot(tripped=["stuck"]), "ok")
    assert tracker.observe(None, "unreadable") == (
        "Moonlight needs attention: agent status unreadable"
    )
    assert tracker.observe(None, "unreadable") is None
    assert tracker.observe(snapshot(tripped=["stuck"]), "ok") is None


def test_flapping_condition_is_held_by_cooldown():
    now = [0.0]
    tracker = AlertTracker(cooldown_s=60.0, clock=lambda: now[0])
    sent = []
    for i in range(20):
        now[0] = i
        sent.append(tracker.observe(snapshot(), "stale" if i % 2 == 0 else "ok"))
    assert len([m for m in sent if m]) == 1
    now[0] = 100.0
    assert tracker.observe(snapshot(), "stale") is not None


@pytest.mark.parametrize(
    "env",
    [
        {},
        {"MLC_TELEGRAM_TOKEN": TOKEN},
        {"MLC_TELEGRAM_CHAT_ID": "42"},
        {"MLC_TELEGRAM_TOKEN": " ", "MLC_TELEGRAM_CHAT_ID": "42"},
    ],
)
def test_alerts_off_unless_token_and_chat_set(env):
    assert sender_from_env(env) is None


def test_env_builds_sender_without_exposing_token():
    sender, secret = sender_from_env({"MLC_TELEGRAM_TOKEN": TOKEN, "MLC_TELEGRAM_CHAT_ID": "42"})
    assert secret == TOKEN and TOKEN not in repr(sender)


def test_non_http_api_is_refused():
    with pytest.raises(ValueError):
        TelegramSender(TOKEN, "42", "file:///etc")


def test_agent_runs_without_alerts(tmp_path):
    path = tmp_path / "state.json"
    write_state_file(path, snapshot("error"))
    with TestClient(create_app(path, token=AGENT_TOKEN)) as client:
        assert client.get("/health").json() == {"agent": "ok", "bot": "ok"}


def test_agent_alerts_once_when_bot_errors(tmp_path):
    path = tmp_path / "state.json"
    write_state_file(path, snapshot())
    sender = FakeSender()
    with TestClient(
        create_app(path, (sender, TOKEN), alert_interval_s=0.02, token=AGENT_TOKEN)
    ) as client:
        assert client.get("/health").json()["bot"] == "ok"
        time.sleep(0.1)
        assert sender.sent == []
        write_state_file(path, snapshot("error"))
        assert sender.got.wait(3)
        time.sleep(0.2)
    assert len(sender.sent) == 1 and "bot state error" in sender.sent[0]


def test_agent_alerts_once_when_state_read_hangs(tmp_path):
    path = tmp_path / "state.fifo"
    os.mkfifo(path)
    sender = FakeSender()
    app = create_app(
        path, (sender, TOKEN), alert_interval_s=0.02, token=AGENT_TOKEN, state_read_timeout_s=0.1
    )
    with TestClient(app) as client:
        assert sender.got.wait(3)
        assert client.get("/health").json()["bot"] == "unreadable"
        time.sleep(0.3)
    assert sender.sent == ["Moonlight needs attention: agent status unreadable"]


def test_slow_send_never_blocks_the_api(tmp_path):
    path = tmp_path / "state.json"
    release = threading.Event()
    sender = FakeSender(block=release)
    try:
        with TestClient(
            create_app(path, (sender, TOKEN), alert_interval_s=0.02, token=AGENT_TOKEN)
        ) as client:
            time.sleep(0.1)
            start = time.monotonic()
            for _ in range(5):
                assert client.get("/health").json()["bot"] == "no_bot"
            assert time.monotonic() - start < 1.0
            assert sender.sent == []
            release.set()
    finally:
        release.set()


def test_full_queue_drops_instead_of_blocking():
    release = threading.Event()
    dispatcher = AlertDispatcher(FakeSender(block=release), maxsize=2)
    dispatcher.start()
    try:
        start = time.monotonic()
        results = [dispatcher.submit(f"m{i}") for i in range(10)]
        assert time.monotonic() - start < 0.5
        assert results.count(False) >= 7
    finally:
        release.set()
        dispatcher.stop()


def test_failed_send_is_logged_without_token_and_sending_continues(caplog):
    sender = FakeSender(
        fail=RuntimeError(f"https://api.telegram.org/bot{TOKEN}/sendMessage refused")
    )
    dispatcher = AlertDispatcher(sender, TOKEN)
    dispatcher.start()
    with caplog.at_level(logging.INFO, logger="mlc.agent.alerts"):
        dispatcher.submit("first")
        dispatcher.submit("second")
        assert wait_for(lambda: len(sender.sent) == 2)
        dispatcher.stop()
    assert "alert send failed: RuntimeError" in caplog.text
    assert TOKEN not in caplog.text and "SECRET" not in caplog.text


def test_watcher_survives_a_read_error(caplog):
    calls = []

    def read_state():
        calls.append(1)
        if len(calls) == 1:
            raise OSError(TOKEN)
        return None, "no_bot"

    sender = FakeSender()
    watcher = AlertWatcher(read_state, AlertDispatcher(sender, TOKEN), interval_s=0.02)
    with caplog.at_level(logging.WARNING, logger="mlc.agent.alerts"):
        watcher.start()
        assert sender.got.wait(3)
        watcher.stop()
    assert "alert check failed: OSError" in caplog.text and TOKEN not in caplog.text


class Capture(BaseHTTPRequestHandler):
    delay = 0.0
    requests: list = []

    def do_POST(self):
        time.sleep(self.delay)
        body = self.rfile.read(int(self.headers["Content-Length"]))
        type(self).requests.append((self.path, json.loads(body)))
        self.send_response(200)
        self.end_headers()
        self.wfile.write(b'{"ok":true}')

    def log_message(self, *args):
        pass


@pytest.fixture
def local_api():
    Capture.requests = []
    Capture.delay = 0.0
    server = ThreadingHTTPServer(("127.0.0.1", 0), Capture)
    thread = threading.Thread(target=server.serve_forever, daemon=True)
    thread.start()
    yield f"http://127.0.0.1:{server.server_address[1]}", Capture
    server.shutdown()
    server.server_close()


def test_telegram_sender_posts_send_message(local_api):
    url, handler = local_api
    TelegramSender(TOKEN, "42", url)("hello")
    assert handler.requests == [(f"/bot{TOKEN}/sendMessage", {"chat_id": "42", "text": "hello"})]


def test_telegram_sender_times_out(local_api):
    url, handler = local_api
    handler.delay = 1.0
    start = time.monotonic()
    with pytest.raises(OSError):
        TelegramSender(TOKEN, "42", url, timeout_s=0.2)("slow")
    assert time.monotonic() - start < 0.9
