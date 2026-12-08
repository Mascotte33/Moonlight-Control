import ast
import json
import logging
import threading
import time
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path

import pytest
from fastapi.testclient import TestClient

from mlc.agent.alert_sender import TelegramSender
from mlc.agent.alert_watcher import AlertDispatcher, AlertWatcher
from mlc.agent.alerts import AlertTracker
from mlc.agent.app import create_app
from mlc.sim.fake_bot import FakeBot, write_state_file

TOKEN = "987654:FT-SECRET-token"  # noqa: S105 - fake token, never sent to Telegram
AGENT_TOKEN = "agent-" + "a" * 40
SRC = Path(__file__).resolve().parents[1] / "src" / "mlc" / "agent"
ALERT_FILES = ("alerts.py", "alert_sender.py", "alert_watcher.py")


def snapshot(state="running", tripped=(), age_s=0.0):
    snap = FakeBot().step()
    snap["bot"]["state"] = state
    snap["safety"]["tripped"] = list(tripped)
    snap["ts"] = time.time() - age_s
    return snap


class Recorder:
    def __init__(self, block=None):
        self.sent = []
        self.block = block

    def __call__(self, text):
        if self.block is not None:
            self.block.wait(5)
        self.sent.append(text)


def wait_for(predicate, timeout=3.0):
    end = time.monotonic() + timeout
    while time.monotonic() < end:
        if predicate():
            return True
        time.sleep(0.02)
    return False


class Unauthorized(BaseHTTPRequestHandler):
    def do_POST(self):
        self.rfile.read(int(self.headers["Content-Length"]))
        self.send_response(401)
        self.end_headers()
        self.wfile.write(b'{"ok":false,"description":"Unauthorized"}')

    def log_message(self, *args):
        pass


@pytest.fixture
def unauthorized_api():
    server = ThreadingHTTPServer(("127.0.0.1", 0), Unauthorized)
    threading.Thread(target=server.serve_forever, daemon=True).start()
    yield f"http://127.0.0.1:{server.server_address[1]}"
    server.shutdown()
    server.server_close()


def run_dispatcher(sender, caplog, *texts):
    dispatcher = AlertDispatcher(sender, TOKEN)
    dispatcher.start()
    with caplog.at_level(logging.INFO, logger="mlc.agent.alerts"):
        for text in texts:
            dispatcher.submit(text)
        assert wait_for(lambda: caplog.text.count("alert send failed") == len(texts))
        dispatcher.stop()
    return caplog.text


def test_telegram_401_is_logged_by_type_without_token(unauthorized_api, caplog):
    text = run_dispatcher(TelegramSender(TOKEN, "42", unauthorized_api), caplog, "a", "b")
    assert text.count("alert send failed: HTTPError") == 2
    assert TOKEN not in text and "FT-SECRET" not in text


def test_url_error_that_quotes_the_token_is_redacted(caplog):
    token = "12 34:FT-SECRET-with-space"  # noqa: S105 - fake token with a space, so http.client quotes the URL
    dispatcher = AlertDispatcher(TelegramSender(token, "42", "http://127.0.0.1:9"), token)
    dispatcher.start()
    with caplog.at_level(logging.INFO, logger="mlc.agent.alerts"):
        dispatcher.submit("x")
        assert wait_for(lambda: "alert send failed" in caplog.text)
        dispatcher.stop()
    assert "InvalidURL" in caplog.text and "***" in caplog.text
    assert "FT-SECRET" not in caplog.text


@pytest.mark.parametrize(
    ("setup", "expected"),
    [
        (lambda p: None, "agent status no_bot"),
        (lambda p: p.write_text("{not json"), "agent status invalid"),
        (lambda p: p.write_text(json.dumps({"schema_version": 1})), "agent status invalid"),
        (lambda p: write_state_file(p, snapshot(age_s=30)), "agent status stale"),
    ],
)
def test_agent_alerts_once_when_it_goes_blind(tmp_path, setup, expected):
    path = tmp_path / "state.json"
    setup(path)
    sender = Recorder()
    with TestClient(
        create_app(path, (sender, TOKEN), alert_interval_s=0.02, token=AGENT_TOKEN)
    ) as client:
        assert wait_for(lambda: sender.sent)
        for _ in range(5):
            client.get("/health")
        time.sleep(0.2)
    assert sender.sent == [f"Moonlight needs attention: {expected}"]


def test_new_safety_entry_on_live_agent_alerts_once(tmp_path):
    path = tmp_path / "state.json"
    write_state_file(path, snapshot())
    sender = Recorder()
    with TestClient(
        create_app(path, (sender, TOKEN), alert_interval_s=0.02, token=AGENT_TOKEN)
    ) as client:
        time.sleep(0.1)
        write_state_file(path, snapshot(tripped=["hp_critical"]))
        assert wait_for(lambda: sender.sent)
        for _ in range(3):
            write_state_file(path, snapshot(tripped=["hp_critical"]))
            assert (
                "hp_critical"
                in client.get("/state", headers={"Authorization": f"Bearer {AGENT_TOKEN}"}).text
            )
            time.sleep(0.05)
    assert sender.sent == ["Moonlight needs attention: safety tripped hp_critical"]


def test_simultaneous_conditions_share_one_message():
    tracker = AlertTracker(clock=lambda: 0.0)
    message = tracker.observe(snapshot("error", ["stuck", "hp_critical"]), "stale")
    assert message is not None
    for part in ("bot state error", "safety tripped hp_critical", "safety tripped stuck", "stale"):
        assert part in message
    assert tracker.observe(snapshot("error", ["stuck", "hp_critical"]), "stale") is None


def test_condition_that_clears_and_returns_after_cooldown_alerts_again():
    now = [0.0]
    tracker = AlertTracker(cooldown_s=60.0, clock=lambda: now[0])
    assert tracker.observe(snapshot("stopped"), "ok")
    now[0] = 30.0
    assert tracker.observe(snapshot(), "ok") is None
    now[0] = 61.0
    assert (
        tracker.observe(snapshot("stopped"), "ok") == "Moonlight needs attention: bot state stopped"
    )


def test_malformed_snapshot_then_good_one_still_alerts(caplog):
    reads = iter([({"bot": {}}, "ok"), ("not a dict", "ok"), (snapshot("error"), "ok")])
    last = (snapshot("error"), "ok")
    sender = Recorder()
    watcher = AlertWatcher(
        lambda: next(reads, last), AlertDispatcher(sender, TOKEN), interval_s=0.02
    )
    with caplog.at_level(logging.WARNING, logger="mlc.agent.alerts"):
        watcher.start()
        assert wait_for(lambda: sender.sent)
        time.sleep(0.1)
        watcher.stop()
    assert sender.sent == ["Moonlight needs attention: bot state error"]
    assert caplog.text.count("alert check failed") == 2


def test_shutdown_with_full_queue_and_hung_sender_returns(tmp_path):
    path = tmp_path / "state.json"
    hang = threading.Event()
    sender = Recorder(block=hang)
    start = time.monotonic()
    try:
        with TestClient(
            create_app(path, (sender, TOKEN), alert_interval_s=0.01, token=AGENT_TOKEN)
        ) as client:
            assert client.get("/health").json()["bot"] == "no_bot"
            time.sleep(0.1)
        assert time.monotonic() - start < 4.0
        names = {t.name for t in threading.enumerate()}
        assert "mlc-alert-watcher" not in names
    finally:
        hang.set()


def test_full_dispatcher_stop_does_not_hang():
    hang = threading.Event()
    dispatcher = AlertDispatcher(Recorder(block=hang), maxsize=1)
    dispatcher.start()
    try:
        for i in range(5):
            dispatcher.submit(str(i))
        start = time.monotonic()
        dispatcher.stop(timeout_s=0.3)
        assert time.monotonic() - start < 1.0
    finally:
        hang.set()


@pytest.mark.parametrize("name", ALERT_FILES)
def test_alert_code_sends_no_game_input_and_binds_nothing(name):
    source = (SRC / name).read_text()
    tree = ast.parse(source)
    imported = {
        node.module if isinstance(node, ast.ImportFrom) else alias.name
        for node in ast.walk(tree)
        if isinstance(node, (ast.Import, ast.ImportFrom))
        for alias in node.names
    }
    assert not any(m and ("serial" in m or "command" in m or "socket" in m) for m in imported)
    assert "0.0.0.0" not in source and "live_mode" not in source  # noqa: S104 - asserting absence
