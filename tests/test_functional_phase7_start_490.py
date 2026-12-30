import json
import subprocess
import sys
from pathlib import Path

CI = Path(__file__).parents[1] / "scripts" / "ci"
BEFORE = "2026-12-28T14:29:22Z"
START = "2026-12-28T14:29:23Z"


def row(number, merged_at):
    return {
        "pr": number,
        "merged_at": merged_at,
        "phase": 6,
        "first_pass_ci": True,
        "fix_rounds": 0,
        "blocking_findings": 0,
        "functional_fail": 0,
    }


def write_rows(path, rows):
    path.write_text("".join(json.dumps(r) + "\n" for r in rows), encoding="utf-8")


def run(script, *args):
    command = [sys.executable, str(CI / script), *map(str, args)]
    return subprocess.run(command, check=True, capture_output=True, text=True).stdout  # noqa: S603 - this interpreter and a repo script


def test_backfill_relabels_a_stored_phase_6_row_merged_at_the_phase_7_start(tmp_path):
    path = tmp_path / "metrics.jsonl"
    write_rows(path, [row(1, BEFORE), row(2, "2026-12-29T00:00:00Z"), row(3, START)])
    run("metrics-backfill.py", path)
    stored = [json.loads(line) for line in path.read_text(encoding="utf-8").splitlines()]
    assert {r["pr"]: r["phase"] for r in stored} == {1: 6, 2: 7, 3: 7}


def test_phase_report_command_puts_prs_and_token_costs_on_their_side_of_the_start(tmp_path):
    metrics = tmp_path / "metrics.jsonl"
    tokens = tmp_path / "tokens.jsonl"
    write_rows(metrics, [row(1, BEFORE), row(2, START)])
    write_rows(
        tokens,
        [
            {"date": "2026-12-28", "timestamp": BEFORE, "role": "builder", "cost_usd": 1.0},
            {"date": "2026-12-28", "timestamp": START, "role": "builder", "cost_usd": 2.0},
        ],
    )
    table = run("phase-report.py", metrics, "--tokens", tokens).split("\n\n")[0]
    cells = {line.split(" | ")[0]: line.split(" | ") for line in table.splitlines()[1:]}
    assert {phase: (c[1], c[8]) for phase, c in cells.items()} == {
        "6": ("1", "1.00"),
        "7": ("1", "2.00"),
    }
