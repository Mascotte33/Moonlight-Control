import importlib.util
import json
import sys
from pathlib import Path

CI = Path(__file__).parents[1] / "scripts" / "ci"
sys.path.insert(0, str(CI))


def load(name):
    spec = importlib.util.spec_from_file_location(name.replace("-", "_"), CI / f"{name}.py")
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


qm = load("quality-measures")
pm = load("post-merge")

GOOD = {"pr": 1, "title": "a", "merged_at": "2026-12-01T10:00:00Z", "blocking_findings": 0}


def groups(rows, by="day"):
    return {r["group"] for r in qm.measures(rows, [], None, None, by)}


def test_row_missing_pr_does_not_lose_other_rows():
    bad = {"title": "x", "merged_at": "2026-12-02T10:00:00Z"}
    assert "2026-12-01" in groups([GOOD, bad])


def test_row_with_bad_merged_at_in_fix_title_does_not_lose_other_rows():
    bad = {"pr": 2, "title": "fix #1", "merged_at": "garbage-date!"}
    assert "2026-12-01" in groups([GOOD, bad])


def test_row_with_non_numeric_human_comments_does_not_lose_other_rows():
    bad = {**GOOD, "pr": 2, "human_comments": "x"}
    assert "2026-12-01" in groups([GOOD, bad])


def test_row_with_non_dict_finding_types_does_not_lose_other_rows():
    bad = {**GOOD, "pr": 2, "finding_types": [1], "blocking_findings": 1}
    assert "2026-12-01" in groups([GOOD, bad])


def test_non_dict_and_garbage_lines_are_skipped():
    text = "\n".join(["[1]", "garbage", "5", json.dumps(GOOD)])
    assert qm.read_rows(text) == [GOOD]


def test_post_merge_survives_row_missing_keys():
    rows = [GOOD, {"pr": 2, "title": "fix #1", "merged_at": "2026-12-03T00:00:00Z"}, {"x": 1}]
    assert pm.needing_followup(rows) == {1}
