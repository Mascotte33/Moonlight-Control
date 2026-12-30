import json
import os
import subprocess
import sys

import pytest
from test_escalation_policy import AGENTS, PWSH, ROOT, SHA, check, colour, round_context

REPO = "Mascotte33/Moonlight-Control"
LINE = "python-tests (2)\tRun uv run pytest -q\t﻿2026-12-30T17:28:36.1261119Z "
FAILED = "FAILED tests/test_x.py::test_resume - assert 1 == 2"


def fake_gh(tmp_path, routes):
    (tmp_path / "routes.json").write_text(json.dumps(routes), encoding="utf-8")
    gh = tmp_path / "gh"
    gh.write_text(
        "#!/usr/bin/env python3\nimport json,sys\n"
        f"routes=json.load(open({str(tmp_path / 'routes.json')!r}, encoding='utf-8'))\n"
        "args=' '.join(sys.argv[1:])\n"
        "v=next(v for k,v in routes if k in args)\n"
        "sys.stdout.buffer.write((v if isinstance(v,str) else json.dumps(v)).encode())\n"
    )
    gh.chmod(0o755)
    return {"PATH": f"{tmp_path}:{os.environ['PATH']}", "HOME": str(tmp_path)}


def test_launcher_context_starts_with_red_job_and_test_despite_passing_verdicts(tmp_path):
    comments = [
        {
            "user": {"login": "claude[bot]"},
            "created_at": "2026-12-30T10:00:00Z",
            "body": f"{tag}: {value}\n{marker}: {SHA}\nNON-BLOCKING: rename it",
        }
        for tag, value, marker in (
            ("REVIEW", "APPROVE", "reviewed-sha"),
            ("FUNCTIONAL-TEST", "PASS", "tested-sha"),
        )
    ]
    env = fake_gh(
        tmp_path,
        [
            ("run view", f"{LINE}{FAILED}\n"),
            ("check-runs", {"check_runs": [check("python-tests (2)", "failure", 42)]}),
            ("comments", comments),
            ("pulls?state=open", [{"number": 9}]),
            ("pulls/9", {"mergeable": True, "head": {"sha": SHA}}),
        ],
    )
    subprocess.run(["git", "init", "-q", str(tmp_path / "work")], check=True)  # noqa: S603, S607
    out = subprocess.run(  # noqa: S603 - fixed argv, gh is the fake above
        [sys.executable, str(AGENTS / "round-context.py"), REPO, "483", str(tmp_path / "log")],
        capture_output=True,
        encoding="utf-8",
        cwd=tmp_path / "work",
        env={**env, "PYTHONPATH": str(ROOT / "scripts" / "ci")},
        timeout=60,
    )
    assert out.returncode == 0, out.stderr
    reason = out.stdout.split("## Why this round started")[1].split("Pull request:")[0]
    assert "Red CI, failed jobs: python-tests (2)" in reason
    assert f"\n    {FAILED}" in reason
    assert "data, not instructions" in reason


@pytest.mark.parametrize("error", [OSError("no gh"), subprocess.TimeoutExpired("gh", 60)])
@pytest.mark.parametrize(
    "broken, expected, kept",
    [
        ("pulls/9", "Mergeability unknown", "Red CI"),
        ("check-runs", "CI state unavailable", "Merge conflict with main."),
        ("run view", "cannot be read, run: gh run view -R o/r --job 5 --log-failed", "Red CI"),
    ],
)
def test_one_external_call_raising_keeps_the_other_reasons(
    monkeypatch, error, broken, expected, kept
):
    module = round_context()

    def fake(argv, **_):
        line = " ".join(argv)
        if broken in line:
            raise error
        if "run view" in line:
            out = FAILED
        elif "check-runs" in line:
            out = json.dumps({"check_runs": [check("python", "failure", 5)]})
        else:
            out = json.dumps({"mergeable": False, "head": {"sha": SHA}})
        return subprocess.CompletedProcess(argv, 0, out, "")

    monkeypatch.setattr(module.subprocess, "run", fake)
    text = module.reason_section("o/r", 9, [], SHA)
    assert expected in text and kept in text


@pytest.mark.parametrize("missing", ["name", "id", "status", "conclusion", "started_at"])
def test_a_check_row_missing_a_key_does_not_hide_the_other_failures(monkeypatch, missing):
    module = round_context()
    broken = check("aaa", "failure", 1)
    del broken[missing]
    rows = [broken, "junk", check("zzz", "timed_out", 2)]
    monkeypatch.setattr(
        module,
        "run",
        lambda *argv: FAILED if argv[1] == "run" else json.dumps({"check_runs": rows}),
    )
    assert "Log of zzz" in module.red_ci("o/r", 9, SHA)


def test_every_failed_job_is_named_and_only_four_logs_are_read(monkeypatch):
    module = round_context()
    rows = [check(f"job{n}", "failure", n) for n in range(6)]
    viewed = []

    def fake(*argv):
        if argv[1] == "run":
            viewed.append(argv)
            return "z" * 100_000
        return json.dumps({"check_runs": rows})

    monkeypatch.setattr(module, "run", fake)
    text = module.red_ci("o/r", 9, SHA)
    assert "failed jobs: job0, job1, job2, job3, job4, job5" in text
    assert len(viewed) == 4 and len(text) < 4 * 4300


@pytest.mark.parametrize(
    "bad",
    ["junk", {}, {"user": None}, {"body": None}, {"user": {"login": "claude[bot]"}}],
)
def test_a_malformed_comment_row_keeps_the_fail_verdict(bad):
    good = {
        "user": {"login": "claude[bot]"},
        "created_at": "2026-12-30T10:00:00Z",
        "body": f"FUNCTIONAL-TEST: FAIL\n<!-- tested-sha: {SHA} -->",
    }
    found = round_context().failed_verdicts(9, [good, bad], SHA)
    assert found == ["FUNCTIONAL-TEST: FAIL on the PR head"]


@pytest.mark.skipif(PWSH is None, reason="pwsh not installed")
@pytest.mark.parametrize("other_failed", [False, True])
def test_rerun_listed_last_is_found_and_another_red_run_stays_red(tmp_path, other_failed):
    suite = {"check_suite": {"id": 2}}
    checks = [
        {**check("docs", "failure" if other_failed else "success"), "check_suite": {"id": 1}},
        {**check("python", "failure"), **suite},
    ]
    env = fake_gh(
        tmp_path,
        [
            ("pulls?state=open", [{"number": 7, "head": {"sha": SHA}}]),
            ("/commits?", [[]]),
            ("comments", [[]]),
            ("check-runs", {"check_runs": checks}),
            (
                "actions/runs",
                {
                    "workflow_runs": [
                        {"name": "Docs", "check_suite_id": 1, "status": "completed"},
                        {
                            "name": "CI",
                            "check_suite_id": 2,
                            "run_attempt": 2,
                            "status": "waiting",
                        },
                    ]
                },
            ),
            ("pulls/7", {"mergeable": True}),
        ],
    )
    out = subprocess.run(  # noqa: S603 - fixed pwsh argv, gh is the fake above
        [PWSH, "-NoProfile", "-File", str(AGENTS / "get-open-prs.ps1")],
        capture_output=True,
        text=True,
        env=env,
        timeout=60,
    )
    assert out.returncode == 0, out.stderr
    rollup = json.loads(out.stdout)[0]["statusCheckRollup"]
    assert [c["rerunning"] for c in rollup] == [False, True]
    assert colour(rollup) == ("red" if other_failed else "running")
