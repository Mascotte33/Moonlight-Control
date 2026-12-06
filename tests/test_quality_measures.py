import importlib.util
import sys
from pathlib import Path

CI = Path(__file__).parents[1] / "scripts" / "ci"
sys.path.insert(0, str(CI))


def load(name):
    spec = importlib.util.spec_from_file_location(name.replace("-", "_"), CI / f"{name}.py")
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


fc = load("finding-class")
pm = load("post-merge")
qm = load("quality-measures")
metrics = load("pr-metrics")


def row(pr, day, **extra):
    return {"pr": pr, "title": f"t{pr}", "merged_at": f"{day}T10:00:00Z", **extra}


def test_classification_maps_each_class():
    assert fc.classify("estop does not release inputs") == "safety"
    assert fc.classify("feature map not updated") == "docs/feature map"
    assert fc.classify("no regression test for the bug") == "tests"
    assert fc.classify("ruff format fails, stray comment") == "style"
    assert fc.classify("something odd") == "other"
    assert fc.classify(None) == "other"


def test_blocking_findings_get_types_in_pr_metrics():
    body = "REVIEW: CHANGES-REQUESTED\n\nBLOCKING\n1. missing test for stop\n2. ruff lint fails\n"
    assert metrics.finding_types([body]) == {"tests": 1, "style": 1}
    assert metrics.count_blocking(body) == 2
    assert metrics.finding_types(["REVIEW: APPROVE"]) == {}


def test_window_is_seven_days():
    rows = [
        row(1, "2026-11-24"),
        {**row(2, "2026-12-01"), "title": "Fix crash from #1"},
        row(3, "2026-11-24"),
        {**row(4, "2026-12-02"), "title": "Fix #3"},
    ]
    assert pm.needing_followup(rows) == {1}


def test_window_ignores_unrelated_and_earlier_refs():
    rows = [
        row(1, "2026-11-24"),
        {**row(2, "2026-11-20"), "title": "Fix #1"},
        {**row(5, "2026-11-25"), "title": "Add #1"},
    ]
    assert pm.needing_followup(rows) == set()


def test_missing_sources_print_unknown_not_zero():
    table = qm.measures([row(1, "2026-11-24")], [], None, None, "phase")
    assert table[0]["infra_failures"] == "unknown"
    assert table[0]["finding_types"] == "unknown 1"


def test_unknown_when_no_rows_have_human_field():
    table = qm.measures([row(1, "2026-11-24")], [], None, None, "phase")
    assert table[0]["human_interventions"] == "unknown"


def test_known_zero_infra_with_source_and_counts():
    events = [
        {"day": "2026-11-24", "ref": "usage", "result": "PAUSED"},
        {"day": "2026-11-24", "ref": "PR #1", "result": "INFRA"},
        {"day": "2026-11-24", "ref": "issue #5", "result": "READY"},
    ]
    rows = [row(1, "2026-11-24", blocking_findings=0), row(2, "2026-11-25", blocking_findings=0)]
    table = {r["group"]: r for r in qm.measures(rows, [], None, events, "day")}
    assert table["2026-11-24"]["infra_failures"] == "2"
    assert table["2026-11-25"]["infra_failures"] == "0"


def test_interventions_count_by_reason():
    rows = [row(1, "2026-11-24", human_comments=2)]
    direct = [{"date": "2026-11-24", "by": "lead"}, {"date": "2026-11-24", "reason": "owner-fix"}]
    table = qm.measures(rows, [], direct, None, "day")
    assert table[0]["human_interventions"] == "lead 1, owner-fix 1, pr-comment 2"


def test_lesson_effect_repeats_and_unknown():
    lessons = [{"date": "2026-11-24", "title": "x", "type": "tests"}]
    rows = [
        row(1, "2026-11-25", finding_types={"tests": 2}),
        row(2, "2026-11-26", blocking_findings=3),
        row(3, "2026-11-23", finding_types={"tests": 1}),
    ]
    table = qm.lesson_table(rows, lessons)
    assert table[0]["repeats"] == "2 (unknown for 1 PRs)"
    assert qm.lesson_table([row(3, "2026-11-23")], lessons)[0]["repeats"] == "unknown"
    by_day = {r["group"]: r for r in qm.measures(rows, lessons, None, None, "day")}
    assert by_day["2026-11-25"]["lesson_repeats"] == "repeats 2"
    assert by_day["2026-11-23"]["lesson_repeats"] == "repeats 0"


def test_read_lessons_and_events(tmp_path):
    text = "## 2026-11-24 — HIL stop path skips release (PR #40)\n- What happened: x\n"
    assert qm.read_lessons(text)[0]["type"] == "safety"
    (tmp_path / "20261124-101010-111-wsl.msg").write_text("postman | wsl | FAILED | down | ")
    (tmp_path / "bad.msg").write_text("garbage")
    events = qm.read_events(tmp_path)
    assert events == [{"day": "2026-11-24", "ref": "wsl", "result": "FAILED"}]
    assert qm.read_events(None) is None


def test_malformed_rows_are_skipped():
    assert qm.read_rows('{"a": 1}\nnot json\n[1]\n') == [{"a": 1}]
    assert qm.merged_rows([{"merged_at": None}, {"pr": 1}]) == []


def test_classification_avoids_substring_false_positives():
    assert fc.classify("the author renamed things") == "other"
    assert fc.classify("an important change") == "other"
    assert fc.classify("release notes missing") == "other"
    assert fc.classify("stop does not release inputs") == "safety"


def test_inbox_reads_done_folder_and_bad_encoding(tmp_path):
    (tmp_path / "done").mkdir()
    (tmp_path / "done" / "20261124-101010-111-PR1.msg").write_bytes(
        b"postman | PR #1 | INFRA | caf\xe9 | "
    )
    events = qm.read_events(tmp_path)
    assert [e["result"] for e in events] == ["INFRA"]
    assert qm.infra_failures(events, "day") == {"2026-11-24": 1}


def test_known_zero_interventions_is_not_unknown():
    table = qm.measures(
        [row(1, "2026-11-24", human_comments=0, blocking_findings=0)], [], [], None, "day"
    )
    assert table[0]["human_interventions"] == "none"


def test_row_missing_human_comments_counts_unknown_not_zero():
    rows = [row(1, "2026-11-24", human_comments=2), row(2, "2026-11-24")]
    assert qm.interventions(rows, None, "day") == {"2026-11-24": {"pr-comment": 2, "unknown": 1}}


def test_regression_title_is_not_a_fix_and_other_lessons_do_not_repeat():
    rows = [row(1, "2026-11-24"), {**row(2, "2026-11-25"), "title": "Add regression test for #1"}]
    assert pm.needing_followup(rows) == set()
    lessons = [{"date": "2026-11-20", "title": "x", "type": "other"}]
    table = qm.measures(
        [row(3, "2026-11-25", finding_types={"other": 4})], lessons, None, None, "day"
    )
    assert table[0]["lesson_repeats"] == "repeats 0"
    assert (
        qm.lesson_table([row(3, "2026-11-25", finding_types={"other": 4})], lessons)[0]["repeats"]
        == "unknown"
    )
