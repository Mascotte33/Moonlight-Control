import importlib.util
import sys
from pathlib import Path

spec = importlib.util.spec_from_file_location(
    "pr_fix_rounds", Path(__file__).parent.parent / "scripts" / "ci" / "pr-fix-rounds.py"
)
rounds = importlib.util.module_from_spec(spec)
sys.path.insert(0, str(Path(__file__).parent.parent / "scripts" / "ci"))
spec.loader.exec_module(rounds)


def verdict(login, at, body="FUNCTIONAL-TEST: PASS"):
    return {"user": {"login": login} if login else None, "created_at": at, "body": body}


def commit(date):
    return {"parents": [1], "commit": {"author": {"date": date, "name": "human"}}}


def test_offset_and_z_compared_as_instants():
    comments = [verdict("claude[bot]", "2026-01-01T10:00:00Z")]
    assert rounds.fix_rounds([commit("2026-01-01T11:30:00+01:00")], comments) == 1
    assert rounds.fix_rounds([commit("2026-01-01T10:30:00+00:00")], comments) == 1
    assert rounds.fix_rounds([commit("2026-01-01T10:30:00+01:00")], comments) == 0


def test_untrusted_and_missing_user_verdicts_ignored():
    comments = [verdict("mallory", "2026-01-01T09:00:00Z"), verdict(None, "2026-01-01T09:00:00Z")]
    assert rounds.fix_rounds([commit("2026-01-01T10:00:00Z")], comments) == 0


def test_untrusted_fail_not_counted():
    fail = "FUNCTIONAL-TEST: FAIL"
    assert rounds.functional_fails([verdict("mallory", "2026-01-01T09:00:00Z", fail)]) == 0
    assert (
        rounds.functional_fails([verdict("github-actions[bot]", "2026-01-01T09:00:00Z", fail)]) == 1
    )


def test_bad_or_naive_timestamps_skipped():
    comments = [verdict("claude[bot]", "bad"), verdict("claude[bot]", "2026-01-01T09:00:00")]
    assert rounds.verdict_times(comments) == []
    assert rounds.fix_rounds([commit(None), commit("2026-01-01T10:00:00")], comments) == 0
