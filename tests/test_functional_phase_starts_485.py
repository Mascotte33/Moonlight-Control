import importlib.util
import json
import os
import shutil
import subprocess
import sys
from pathlib import Path

import pytest

ROOT = Path(__file__).parents[1]
CI = ROOT / "scripts" / "ci"
sys.path.insert(0, str(CI))

import phase  # noqa: E402 - sibling script, not a package

BOUNDARY_STAMPS = (
    "2026-12-19T09:15:41Z",
    "2026-12-19T09:15:42Z",
    "2026-12-28T14:29:23Z",
    "2027-01-06T00:00:00Z",
)


def load(path):
    spec = importlib.util.spec_from_file_location(path.stem.replace("-", "_") + "_485", path)
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


def metrics_file(tmp_path):
    rows = [
        {
            "pr": i,
            "merged_at": stamp,
            "phase": 5,
            "first_pass_ci": True,
            "fix_rounds": 0,
            "blocking_findings": 0,
            "functional_fail": 0,
            "human_comments": 1,
        }
        for i, stamp in enumerate(BOUNDARY_STAMPS, 1)
    ]
    path = tmp_path / "metrics.jsonl"
    path.write_text("".join(json.dumps(r) + "\n" for r in rows))
    return path


def run(script, *args, starts, **env):
    return subprocess.run(  # noqa: S603
        [sys.executable, str(CI / script), *map(str, args)],
        capture_output=True,
        text=True,
        timeout=60,
        env={**os.environ, "MLC_PHASE_STARTS": str(starts), **env},
    )


def bad_starts(tmp_path, kind):
    path = tmp_path / "starts.json"
    if kind == "corrupt":
        path.write_text('[[8, "2027-01-05T08:00:00Z"], [9')
    if kind == "bad-last-entry":
        path.write_text('[[8, "2027-01-05T08:00:00Z"], {"n": 9}]')
    return path


def phase_counts(table):
    rows = [line.split(" | ") for line in table.split("\n\n")[0].splitlines()[1:]]
    return {r[0]: r[1] for r in rows}


KINDS = ["missing", "corrupt", "bad-last-entry"]


@pytest.mark.parametrize("kind", KINDS)
def test_phase_report_falls_back_and_still_reports(tmp_path, kind):
    done = run("phase-report.py", metrics_file(tmp_path), starts=bad_starts(tmp_path, kind))
    assert done.returncode == 0, done.stderr
    assert "using PHASE_STARTS" in done.stderr
    assert phase_counts(done.stdout) == {"5": "1", "6": "1", "7": "2"}


@pytest.mark.parametrize("kind", KINDS)
def test_quality_measures_falls_back_and_still_reports(tmp_path, kind):
    done = run("quality-measures.py", metrics_file(tmp_path), starts=bad_starts(tmp_path, kind))
    assert done.returncode == 0, done.stderr
    assert "using PHASE_STARTS" in done.stderr
    table = done.stdout.split("\n\n")[0].splitlines()[1:]
    assert [line.split(" | ")[0] for line in table] == ["5", "6", "7"]


@pytest.mark.parametrize("kind", KINDS)
def test_backfill_falls_back_and_still_corrects_rows(tmp_path, kind):
    path = metrics_file(tmp_path)
    done = run("metrics-backfill.py", path, starts=bad_starts(tmp_path, kind))
    assert done.returncode == 0, done.stderr
    assert "using PHASE_STARTS" in done.stderr
    assert [json.loads(line)["phase"] for line in path.read_text().splitlines()] == [5, 6, 7, 7]


def report_root(tmp_path):
    root = tmp_path / "root"
    (root / "docs").mkdir(parents=True)
    (root / "scripts" / "ci").mkdir(parents=True)
    for name in ("README.md", "docs/plan.md", "scripts/ci/review-page.html"):
        shutil.copy(ROOT / name, root / name)
    return root


@pytest.mark.parametrize(
    ("text", "expected", "warns"),
    [
        ('[[8, "2027-01-05T08:00:00Z"]]', {"5": 1, "6": 1, "7": 1, "8": 1}, False),
        ("nope", {"5": 1, "6": 1, "7": 2}, True),
    ],
)
def test_report_generator_groups_by_the_saved_starts_or_falls_back(tmp_path, text, expected, warns):
    starts = tmp_path / "starts.json"
    starts.write_text(text)
    root = report_root(tmp_path)
    done = run("report-generate.py", metrics_file(tmp_path), "--root", root, starts=starts)
    assert done.returncode == 0, done.stderr
    assert ("using PHASE_STARTS" in done.stderr) is warns
    report = json.loads((root / "docs/experiment.json").read_text())
    assert {p: s["prs"] for p, s in report["phases"].items()} == expected


def fake_gh(tmp_path, body):
    bin_dir = tmp_path / "bin"
    bin_dir.mkdir()
    (bin_dir / "gh").write_text(f"#!/bin/sh\n{body}\n")
    (bin_dir / "gh").chmod(0o755)
    return f"{bin_dir}:{os.environ['PATH']}"


def derive(tmp_path, body):
    path = fake_gh(tmp_path, body)
    return run("phase-starts.py", starts="unused", PATH=path, GITHUB_REPOSITORY="o/r")


def test_a_new_milestone_reaches_the_rows_through_the_derived_file(tmp_path):
    items = [
        {"number": 600, "created_at": "2027-01-05T08:00:00Z", "milestone": {"title": "Phase 8"}},
        {"number": 700, "created_at": "2027-02-01T00:00:00Z", "milestone": {"title": "Phase 9"}},
    ]
    answer = tmp_path / "answer.json"
    answer.write_text(json.dumps([[items[0]], [items[1]]]))
    derived = derive(tmp_path, f"cat '{answer}'")
    assert derived.returncode == 0, derived.stderr
    starts = tmp_path / "starts.json"
    starts.write_text(derived.stdout)
    path = metrics_file(tmp_path)
    done = run("metrics-backfill.py", path, starts=starts)
    assert done.returncode == 0, done.stderr
    assert done.stderr == ""
    assert [json.loads(line)["phase"] for line in path.read_text().splitlines()] == [5, 6, 7, 8]


@pytest.mark.parametrize(
    ("body", "reason"),
    [
        ("echo 'HTTP 403' >&2; exit 1", "HTTP 403"),
        ("echo '[[]]'", "GitHub returned no issues"),
        ("""echo '[[{"number": 1}, 7]]'""", "AttributeError"),
    ],
)
def test_a_failed_derive_prints_no_starts_and_names_why(tmp_path, body, reason):
    done = derive(tmp_path, body)
    assert done.returncode != 0
    assert done.stdout == ""
    assert reason in done.stderr


def test_lead_and_builder_old_phase_5_total_splits_into_5_6_and_7(monkeypatch, tmp_path):
    tokens = load(ROOT / "scripts" / "agents" / "agent-tokens.py")
    stamps = ("2026-12-12T00:00:00Z", "2026-12-20T00:00:00Z", "2026-12-29T00:00:00Z")
    session = {"messages": [(stamp, 10**i) for i, stamp in enumerate(stamps)]}
    new = tokens.phase_totals([session])
    with monkeypatch.context() as patch:
        patch.setattr(sys.modules["phase"], "PHASE_STARTS", phase.PHASE_STARTS[:5])
        old = tokens.phase_totals([session])
    assert list(old) == ["5"]
    assert {k: v["tokens"] for k, v in new.items()} == {"5": 1, "6": 10, "7": 100}
    assert sum(v["tokens"] for v in new.values()) == old["5"]["tokens"]


def test_agent_tokens_command_falls_back_and_says_so(monkeypatch, tmp_path, capsys):
    tokens = load(ROOT / "scripts" / "agents" / "agent-tokens.py")
    log = tmp_path / "a.jsonl"
    log.write_text(
        json.dumps({"type": "user", "message": {"content": "You are the lead agent"}})
        + "\n"
        + json.dumps(
            {
                "type": "assistant",
                "timestamp": "2027-01-06T00:00:00Z",
                "message": {"id": "m1", "usage": {"input_tokens": 5}},
            }
        )
        + "\n"
    )
    monkeypatch.setenv("MLC_PHASE_STARTS", str(tmp_path / "none.json"))
    monkeypatch.setattr(tokens, "LEAD_GLOB", str(log))
    monkeypatch.setattr(tokens, "BUILDER_GLOB", str(tmp_path / "no-builder"))
    monkeypatch.setattr(tokens, "CACHE", str(tmp_path / "cache.json"))
    monkeypatch.setattr(tokens, "finished_runs", lambda workflow: [])
    tokens.main()
    out = capsys.readouterr()
    assert json.loads(out.out)["lead"]["by_phase"] == {"7": {"tokens": 5, "sessions": 1}}
    assert "using PHASE_STARTS" in out.err
