import json
import subprocess
import sys
from pathlib import Path

from test_phase_metrics import backfill, costs, escalation, phase

ROOT = Path(__file__).parents[1]


def test_backfill_is_idempotent_and_keeps_bad_lines():
    text = (
        '{"pr": 1, "merged_at": "2026-11-20T00:00:00Z"}\nnot json\n'
        '{"pr": 2, "merged_at": "2026-11-25T00:00:00Z"}\n'
    )
    once = backfill.backfill(text)
    assert backfill.backfill(once) == once
    lines = once.splitlines()
    assert json.loads(lines[0])["phase"] == 0
    assert lines[1] == "not json"
    assert json.loads(lines[2])["phase"] == 1


def test_token_rows_skip_unparsable_lines_and_non_dicts():
    rows = costs.read_token_rows('garbage\n[1]\n{"role": "builder", "pr": 3}\n')
    assert rows == [{"role": "builder", "pr": 3}]


def test_agent_costs_match_by_pr_or_issue_and_ignore_null_cost():
    rows = [
        {"role": "builder", "issue": 5, "cost_usd": 1.25, "input_tokens": 10},
        {"role": "tester", "pr": 7, "cost_usd": None},
        {"role": "builder", "pr": 99, "cost_usd": 9},
    ]
    agents = costs.agent_costs(rows, 7, 5)
    assert agents["builder"]["cost_usd"] == 1.25
    assert agents["builder"]["input_tokens"] == 10
    assert agents["tester"]["cost_usd"] == 0.0


def test_phase_report_cli_runs_on_metrics_without_tokens(tmp_path):
    path = tmp_path / "m.jsonl"
    path.write_text(
        '{"merged_at": "2026-11-24T10:00:00Z", "first_pass_ci": true, "fix_rounds": 1,'
        ' "blocking_findings": 0, "functional_fail": 0}\n'
    )
    out = subprocess.run(  # noqa: S603 - fixed argv, test fixture path
        [sys.executable, "-I", str(ROOT / "scripts/ci/phase-report.py"), str(path)],
        capture_output=True,
        text=True,
        check=True,
    ).stdout
    assert "1 of 1" in out and "2026-11-24" in out


def test_escalation_rungs():
    assert escalation.escalation({"labels": []}, 5)["rung"] == 2
    stuck = escalation.escalation({"labels": [{"name": "needs-human"}]}, 0)
    assert stuck == {"rung": 3, "outcome": "needs-human"}


def test_unpriced_model_has_null_cost_and_phase_boundary():
    sys.path.insert(0, str(ROOT / "scripts/agents"))
    import model_price

    split = dict.fromkeys(("input", "output", "cache_write", "cache_read"), 1000)
    assert model_price.cost_usd("claude-haiku-5-5", split) is None
    assert model_price.cost_usd("claude-opus-5-5", split) > 0
    assert phase.phase_of("2026-11-22T23:59:59Z") == 0
