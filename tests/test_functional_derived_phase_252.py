import importlib.util
import json
import sys
from pathlib import Path

CI = Path(__file__).resolve().parent.parent / "scripts" / "ci"
sys.path.insert(0, str(CI))


def load(name):
    spec = importlib.util.spec_from_file_location(name.replace("-", "_"), CI / f"{name}.py")
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


report_data = load("report_data")
backfill = load("metrics-backfill")
phase_close = load("phase-close")
phase = load("phase")

LATE = "2099-01-01T00:00:00Z"
FIRST = phase.PHASE_STARTS[0][1]


def test_report_data_counts_a_row_in_a_derived_phase_start_despite_stored_phase():
    rows = [
        {"pr": 1, "merged_at": "2099-01-02T00:00:00Z", "phase": 1},
        {"pr": 2, "merged_at": FIRST, "phase": 99},
    ]
    later = ((50, LATE),)
    groups = report_data.build(rows, [], later)["phases"]
    assert groups["50"]["prs"] == 1
    assert sum(g["prs"] for g in groups.values()) == 2


def test_report_data_ignores_rows_without_a_usable_merged_at():
    text = "\n".join(
        [
            "not json",
            "[1]",
            json.dumps({"pr": 1, "phase": 3}),
            json.dumps({"pr": 2, "phase": 3, "merged_at": 5}),
            json.dumps({"pr": 3, "merged_at": FIRST}),
        ]
    )
    rows = report_data.read_rows(text)
    assert [r["pr"] for r in rows] == [3]
    assert report_data.build(rows, [])["phases"]


def test_backfill_survives_bad_lines_and_rewrites_the_good_rows():
    text = "\n".join(
        [
            "garbage",
            "[1]",
            json.dumps({"pr": 1, "phase": 99}),
            json.dumps({"pr": 2, "merged_at": FIRST, "phase": 99}),
        ]
    )
    out = backfill.backfill(text)
    out = out[0] if isinstance(out, tuple) else out
    lines = [json.loads(x) for x in out.splitlines() if x.startswith("{")]
    assert {r["pr"]: r["phase"] for r in lines} == {1: 99, 2: phase.phase_of(FIRST)}


def test_retro_list_uses_derived_starts_and_skips_rows_without_merged_at():
    rows = [
        {"pr": 10, "needs_retro": True, "merged_at": "2099-02-01T00:00:00Z", "phase": 3},
        {"pr": 11, "needs_retro": True, "merged_at": 7, "phase": 50},
        {"pr": 12, "needs_retro": True, "phase": 50},
        {"pr": 13, "needs_retro": True, "merged_at": FIRST, "phase": 50},
    ]
    assert phase_close.retros(50, [], rows, "", ((50, LATE),)) == [10]
