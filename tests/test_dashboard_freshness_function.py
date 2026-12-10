from pathlib import Path

import pytest
from playwright.sync_api import sync_playwright

from mlc.agent.app import STALE_AFTER_S

SOURCE = Path(__file__).parents[1] / "src/mlc/agent/dashboard/staleness.js"
NOW_MS = 1_800_000_000_000
LIMITS = {"staleMs": 5000, "downMs": 15000}


@pytest.fixture(scope="module")
def judge():
    with sync_playwright() as pw:
        browser = pw.chromium.launch()
        page = browser.new_page()
        page.goto("about:blank")
        page.add_script_tag(content=SOURCE.read_text())

        def call(view, now_ms=NOW_MS, limits=None):
            args = [view, now_ms, limits or LIMITS]
            return page.evaluate("([v, n, l]) => freshness(v, n, l)", args)

        call.page = page
        yield call
        browser.close()


def view(open_=True, status="ok", age_s=1.0, seen_s=None):
    ts = None if age_s is None else (NOW_MS / 1000) - age_s
    seen = None if age_s is None else NOW_MS - (age_s if seen_s is None else seen_s) * 1000
    return {"open": open_, "status": status, "ts": ts, "seenAtMs": seen}


def test_fresh_snapshot_is_live(judge):
    assert judge(view(age_s=1.2)) == {"level": "LIVE", "reason": "", "ageS": 1}


def test_snapshot_older_than_the_threshold_is_stale(judge):
    assert judge(view(age_s=6)) == {"level": "STALE", "reason": "age", "ageS": 6}


def test_threshold_boundary(judge):
    assert judge(view(age_s=5))["level"] == "LIVE"
    assert judge(view(age_s=5.001))["level"] == "STALE"


def test_agent_reporting_stale_wins_over_a_young_timestamp(judge):
    assert judge(view(status="stale", age_s=0.5))["level"] == "STALE"


def test_browser_clock_behind_the_bot_cannot_make_old_data_current(judge):
    behind = view(age_s=-60, seen_s=7)
    assert judge(behind) == {"level": "STALE", "reason": "age", "ageS": 7}


def test_snapshot_seen_long_ago_on_an_open_socket_is_stale(judge):
    assert judge(view(age_s=0, seen_s=6))["level"] == "STALE"


def test_closed_socket_is_disconnected_and_keeps_the_age(judge):
    assert judge(view(open_=False, age_s=2)) == {
        "level": "DISCONNECTED",
        "reason": "agent",
        "ageS": 2,
    }


def test_closed_socket_without_data_has_no_age(judge):
    closed = {"open": False, "status": None, "ts": None, "seenAtMs": None}
    assert judge(closed) == {"level": "DISCONNECTED", "reason": "agent", "ageS": None}


@pytest.mark.parametrize("status", ["no_bot", "invalid", "unreadable", "something_new", None])
def test_bot_down_statuses_are_disconnected(judge, status):
    assert judge(view(status=status))["level"] == "DISCONNECTED"
    assert judge(view(status=status))["reason"] == "bot"


def test_missing_snapshot_is_disconnected_even_if_status_says_ok(judge):
    empty = {"open": True, "status": "ok", "ts": None, "seenAtMs": None}
    assert judge(empty) == {"level": "DISCONNECTED", "reason": "bot", "ageS": None}


def test_snapshot_older_than_the_down_limit_means_the_bot_is_down(judge):
    assert judge(view(age_s=15))["level"] == "STALE"
    assert judge(view(age_s=16)) == {"level": "DISCONNECTED", "reason": "bot", "ageS": 16}


def test_limits_come_from_the_caller(judge):
    tight = {"staleMs": 500, "downMs": 1000}
    assert judge(view(age_s=0.6), limits=tight)["level"] == "STALE"
    assert judge(view(age_s=1.1), limits=tight)["level"] == "DISCONNECTED"


def test_pure_same_input_same_output_and_input_untouched(judge):
    script = """([v, n, l]) => {
        const before = JSON.stringify(v);
        const a = freshness(v, n, l);
        const b = freshness(v, n, l);
        return [JSON.stringify(a) === JSON.stringify(b), JSON.stringify(v) === before];
    }"""
    assert judge.page.evaluate(script, [view(age_s=3), NOW_MS, LIMITS]) == [True, True]


def test_shipped_limits_match_the_agent_threshold(judge):
    limits = judge.page.evaluate("FRESHNESS_LIMITS")
    assert limits == {"staleMs": STALE_AFTER_S * 1000, "downMs": 15000}
    assert judge.page.evaluate("Object.isFrozen(FRESHNESS_LIMITS)")
