from pathlib import Path

import pytest
from playwright.sync_api import sync_playwright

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
        yield lambda v, n=NOW_MS: page.evaluate("([v, n, l]) => freshness(v, n, l)", [v, n, LIMITS])
        browser.close()


def snap(status="ok", ts_age_s=1.0, seen_age_s=1.0, open_=True):
    return {
        "open": open_,
        "status": status,
        "ts": NOW_MS / 1000 - ts_age_s,
        "seenAtMs": NOW_MS - seen_age_s * 1000,
    }


def test_agent_stale_status_with_an_old_snapshot_is_bot_down(judge):
    assert judge(snap(status="stale", ts_age_s=20, seen_age_s=0)) == {
        "level": "DISCONNECTED",
        "reason": "bot",
        "ageS": 20,
    }


def test_snapshot_from_the_future_seen_just_now_has_zero_age_not_negative(judge):
    assert judge(snap(ts_age_s=-60, seen_age_s=0)) == {"level": "LIVE", "reason": "", "ageS": 0}


def test_old_ts_seen_just_now_after_a_reconnect_is_not_live(judge):
    assert judge(snap(ts_age_s=8, seen_age_s=0))["level"] == "STALE"
    assert judge(snap(ts_age_s=30, seen_age_s=0))["level"] == "DISCONNECTED"


@pytest.mark.parametrize("status", ["ok", "stale", "no_bot"])
def test_closed_socket_is_never_live_whatever_the_last_status(judge, status):
    result = judge(snap(status=status, ts_age_s=0, seen_age_s=0, open_=False))
    assert result == {"level": "DISCONNECTED", "reason": "agent", "ageS": 0}
