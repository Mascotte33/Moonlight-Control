import importlib
import sys
from pathlib import Path

ROOT = Path(__file__).parents[1]
sys.path.insert(0, str(ROOT / "scripts" / "ci"))
import report_process  # noqa: E402 - sibling script, not a package
from phase import PHASE_STARTS, phase_of  # noqa: E402 - sibling script, not a package

phase_pr = importlib.import_module("phase-pr")

PHASE_6_CHANGES = (335, 336, 337, 338, 339, 340, 341, 349, 351)
MOVED_TO_PHASE_7 = (422, 451, 453)


def issue(created_at):
    return {"created_at": created_at}


def test_next_phase_start_is_derived_after_the_last_pinned_start():
    phases = {
        7: [issue("2026-12-28T14:29:23Z")],
        8: [issue("2027-01-04T08:00:00Z"), issue("2026-12-28T14:00:00Z")],
    }
    later = phase_pr.derived_starts(phases)
    assert later == [(8, "2027-01-04T08:00:00Z")]
    assert dict(PHASE_STARTS)[6] == "2026-12-19T09:15:42Z"
    assert dict(PHASE_STARTS)[7] == "2026-12-28T14:29:23Z"
    assert phase_of("2027-01-04T07:59:59Z", later) == 7
    assert phase_of("2027-01-04T08:00:00Z", later) == 8


def test_process_log_rows_count_in_the_phase_that_made_them():
    changes = report_process.parse_changes((ROOT / "docs/plan.md").read_text(encoding="utf-8"))
    by_pr = {int(c["change"].split()[0][1:]): c for c in changes if c["change"].startswith("#")}
    assert {by_pr[n]["phase"] for n in PHASE_6_CHANGES} == {"6"}
    assert {by_pr[n]["phase"] for n in MOVED_TO_PHASE_7} == {"7"}
    for number in PHASE_6_CHANGES + MOVED_TO_PHASE_7:
        assert phase_of(f"{by_pr[number]['date']}T23:59:59Z") >= 6
