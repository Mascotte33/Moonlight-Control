import os
import threading
import time

from fastapi.testclient import TestClient

from mlc.agent.app import create_app
from mlc.agent.bounded_read import MAX_HUNG_READS, BoundedRead

TOKEN = "t" * 32


def test_concurrent_callers_share_one_reader():
    release = threading.Event()
    calls = []

    def read():
        calls.append(1)
        release.wait(30)
        return "fresh"

    bounded = BoundedRead(read, 0.5, "fallback")
    results = []
    callers = [threading.Thread(target=lambda: results.append(bounded())) for _ in range(20)]
    try:
        for caller in callers:
            caller.start()
        for caller in callers:
            caller.join(5)
    finally:
        release.set()
    assert results == ["fallback"] * 20
    assert len(calls) == 1


def test_hung_readers_are_capped_and_a_recovered_source_is_read_again():
    stuck = threading.Event()
    healthy = threading.Event()
    calls = []

    def read():
        calls.append(1)
        if not healthy.is_set():
            stuck.wait(30)
        return "fresh"

    bounded = BoundedRead(read, 0.05, "fallback")
    try:
        assert [bounded() for _ in range(3 * MAX_HUNG_READS)] == ["fallback"] * 3 * MAX_HUNG_READS
        assert len(calls) == MAX_HUNG_READS
        healthy.set()
        assert bounded() == "fallback"
    finally:
        stuck.set()
    assert bounded() == "fresh"


def test_health_reports_unreadable_when_state_file_hangs(tmp_path):
    os.mkfifo(tmp_path / "state.fifo")
    app = create_app(tmp_path / "state.fifo", token=TOKEN, state_read_timeout_s=0.2)
    started = time.monotonic()
    body = TestClient(app).get("/health").json()
    assert time.monotonic() - started < 2
    assert body == {"agent": "ok", "bot": "unreadable"}


def test_one_read_hung_forever_does_not_lock_out_a_recovered_source():
    stuck = threading.Event()
    calls = []

    def read():
        calls.append(1)
        if len(calls) == 1:
            stuck.wait(30)
        return "fresh"

    bounded = BoundedRead(read, 0.05, "fallback")
    try:
        assert bounded() == "fallback"
        assert bounded() == "fresh"
        assert len(calls) == 2
    finally:
        stuck.set()
