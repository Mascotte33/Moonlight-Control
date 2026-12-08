import threading
import time
from concurrent.futures import Future
from itertools import pairwise

import pytest

from mlc.agent import bounded_read
from mlc.agent.bounded_read import MAX_HUNG_READS, MAX_RETRY_S, RETRY_AFTER_TIMEOUTS, BoundedRead


class PendingFuture(Future):
    def result(self, timeout=None):
        if not self.done():
            raise TimeoutError
        return super().result(timeout)


@pytest.fixture
def fake_reads(monkeypatch):
    clock = {"now": 1000.0}
    started = []

    def start(call, name):
        future = PendingFuture()
        future.set_running_or_notify_cancel()
        started.append((clock["now"], future))
        return future

    monkeypatch.setattr(bounded_read.time, "monotonic", lambda: clock["now"])
    monkeypatch.setattr(bounded_read, "start_daemon", start)
    return clock, started


def drive(bounded, clock, seconds, step=0.5):
    end = clock["now"] + seconds
    while clock["now"] < end:
        assert bounded() == "fallback"
        clock["now"] += step


def test_a_source_hung_for_a_day_leaks_at_most_one_reader_per_retry_cap(fake_reads):
    clock, started = fake_reads
    bounded = BoundedRead(lambda: "x", 1.0, "fallback")
    drive(bounded, clock, 24 * 3600, step=2.0)
    starts = [t for t, _ in started]
    gaps = [b - a for a, b in pairwise(starts)]
    assert all(gap <= MAX_RETRY_S + 2.0 for gap in gaps)
    assert all(gap >= MAX_RETRY_S for gap in gaps[MAX_HUNG_READS + 4 :])
    assert len(starts) <= MAX_HUNG_READS + 5 + 24 * 3600 / MAX_RETRY_S


def test_first_retry_past_the_cap_waits_twenty_timeouts_then_doubles(fake_reads):
    clock, started = fake_reads
    bounded = BoundedRead(lambda: "x", 1.0, "fallback")
    drive(bounded, clock, 400, step=0.25)
    starts = [t - started[0][0] for t, _ in started]
    retries = [b - a for a, b in pairwise(starts[MAX_HUNG_READS - 1 :])]
    expected = [RETRY_AFTER_TIMEOUTS * 2**n for n in range(4)]
    assert retries[:4] == pytest.approx(expected, abs=0.3)


def test_a_finished_read_resets_the_back_off(fake_reads):
    clock, started = fake_reads
    bounded = BoundedRead(lambda: "x", 1.0, "fallback")
    drive(bounded, clock, 200)
    for _, future in started:
        future.set_result("fresh")
    count = len(started)
    assert bounded() == "fallback"
    clock["now"] += 1.5
    assert bounded() == "fallback"
    assert len(started) == count + 2


def test_callers_past_the_cap_each_wait_at_most_one_timeout():
    stuck = threading.Event()

    def read():
        stuck.wait(30)
        return "fresh"

    timeout = 0.05
    bounded = BoundedRead(read, timeout, "fallback")
    try:
        for _ in range(MAX_HUNG_READS + 1):
            assert bounded() == "fallback"
        waits = []

        def call():
            start = time.monotonic()
            assert bounded() == "fallback"
            waits.append(time.monotonic() - start)

        threads = [threading.Thread(target=call) for _ in range(30)]
        for thread in threads:
            thread.start()
        for thread in threads:
            thread.join(5)
        assert len(waits) == 30
        assert max(waits) < timeout + 0.5
    finally:
        stuck.set()
