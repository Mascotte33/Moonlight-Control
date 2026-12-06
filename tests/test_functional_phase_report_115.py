import importlib.util
import json
import sys
from pathlib import Path

import pytest

ROOT = Path(__file__).parents[1]
CI = ROOT / "scripts" / "ci"
sys.path.insert(0, str(CI))

import report_data  # noqa: E402
import report_process  # noqa: E402
import report_review  # noqa: E402

spec = importlib.util.spec_from_file_location("report_generate_f", CI / "report-generate.py")
gen = importlib.util.module_from_spec(spec)
spec.loader.exec_module(gen)


def test_mixed_garbage_lines_keep_good_rows():
    good = json.dumps({"merged_at": "2026-12-01T00:00:00Z", "first_pass_ci": True})
    text = "\n".join(["[]", "null", "7", '"s"', "{bad", '{"pr": 1}', '{"merged_at": 5}', good, ""])
    assert len(report_data.read_rows(text)) == 1


@pytest.mark.parametrize(
    "agents", [None, [], "x", {"builder": None}, {"builder": {"cost_usd": None}}]
)
def test_malformed_agents_do_not_crash_stats(agents):
    row = {"merged_at": "2026-12-01T00:00:00Z", "agents": agents, "fix_rounds": None}
    assert report_data.stats([row])["cost"]["builder"] == 0


def test_empty_metrics_produces_outputs(tmp_path):
    (tmp_path / "docs").mkdir()
    (tmp_path / "docs/plan.md").write_text("## Process changes log\n")
    (tmp_path / "scripts/ci").mkdir(parents=True)
    (tmp_path / "scripts/ci/review-page.html").write_text("__DATA__")
    (tmp_path / "README.md").write_text("x\n")
    report = gen.generate(tmp_path, "")
    assert report["phases"] == {}
    assert (tmp_path / "docs/report/cost.svg").exists()


def test_plan_without_log_section_gives_no_changes():
    assert report_process.parse_changes("# Plan\n| Date |\n") == []


def test_review_payload_cannot_close_script_tag():
    out = report_review.render_review("__DATA__", {"a": "</script><b>"}, 1)
    assert "</script>" not in out
