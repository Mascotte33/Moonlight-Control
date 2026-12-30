import importlib.util
import json
import os
import re
import subprocess
import sys
from pathlib import Path

import pytest
import yaml

CI = Path(__file__).parents[1] / "scripts" / "ci"
sys.path.insert(0, str(CI))


def load(name):
    spec = importlib.util.spec_from_file_location(name.replace("-", "_"), CI / f"{name}.py")
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


phase = load("phase")
metrics = load("pr-metrics")
link = load("issue-link")
size = load("pr-size")
escalation = load("pr-escalation")
costs = load("agent-costs")
backfill = load("metrics-backfill")
starts = load("phase-starts")
quality = load("quality-measures")
report = load("phase-report")
import report_data  # noqa: E402 - sibling script, not a package

INFO = {
    "number": 7,
    "title": "t",
    "created_at": "2026-11-24T10:00:00Z",
    "merged_at": "2026-11-24T12:00:00Z",
    "labels": [],
    "head": {"ref": "claude/issue-5"},
    "body": "",
    "changed_files": 3,
    "additions": 10,
    "deletions": 4,
}
ISSUE = {
    "created_at": "2026-11-24T08:00:00Z",
    "body": "Goal: x\n\n## Acceptance criteria\n- one\n- two\n\n## Files\n- a.py\n",
}


def ci_run(created, updated, conclusion="success"):
    return {"name": "CI", "conclusion": conclusion, "created_at": created, "updated_at": updated}


def test_phase_of_dates():
    assert phase.phase_of("2026-11-22T10:00:00Z") == 0
    assert phase.phase_of("2026-11-23T00:00:00Z") == 1
    assert phase.phase_of("2026-12-07T14:12:35Z") == 1
    assert phase.phase_of("2026-12-07T14:12:36Z") == 2
    assert phase.phase_of("2026-12-07T22:57:21Z") == 3
    assert phase.phase_of("2026-12-11T11:06:24Z") == 4
    assert phase.phase_of("2026-12-11T11:06:25Z") == 5
    assert phase.phase_of("2026-12-19T09:15:41Z") == 5
    assert phase.phase_of("2026-12-19T09:15:42Z") == 6
    assert phase.phase_of("2026-12-28T14:29:22Z") == 6
    assert phase.phase_of("2026-12-28T14:29:23Z") == 7
    assert phase.phase_of("2026-12-30T00:00:00Z") == 7


def test_pr_merged_around_milestone_4_creation_is_phase_3_before_and_4_after():
    before = dict(INFO, merged_at="2026-12-10T14:33:53Z")
    after = dict(INFO, merged_at="2026-12-10T14:33:55Z")
    assert metrics.summarize(before, [], [])["phase"] == 3
    assert metrics.summarize(after, [], [])["phase"] == 4
    assert phase.phase_of("2026-12-10T14:33:54Z") == 4


def test_row_carries_phase():
    assert metrics.summarize(INFO, [], [])["phase"] == 1


def test_time_fields():
    runs = [ci_run("2026-11-24T10:30:00Z", "2026-11-24T10:40:00Z")]
    comments = [
        {"body": "REVIEW: APPROVE", "user": {"type": "Bot"}, "created_at": "2026-11-24T11:00:00Z"}
    ]
    row = metrics.summarize(INFO, runs, comments, ISSUE)
    assert row["issue_to_merge_s"] == 4 * 3600
    assert row["queue_s"] == 2 * 3600
    assert row["ci_wait_s"] == 600
    assert row["verdict_wait_s"] == 1200


def test_time_fields_are_null_without_issue():
    row = metrics.summarize(INFO, [], [])
    assert row["issue_to_merge_s"] is None
    assert row["queue_s"] is None
    assert row["verdict_wait_s"] is None


def test_size_fields():
    row = metrics.summarize(INFO, [], [], ISSUE)
    assert row["files_changed"] == 3
    assert row["lines_changed"] == 14
    assert row["acceptance_criteria"] == 2


def test_criteria_counts_paragraph_when_no_list():
    assert size.count_criteria("## Acceptance criteria\nrunning it works\n") == 1
    assert size.count_criteria("no section") == 0


def test_escalation_rung_and_outcome():
    runs = [ci_run("1", "1", "failure"), ci_run("2", "2"), ci_run("3", "3"), ci_run("4", "4")]
    row = metrics.summarize(INFO, runs, [])
    assert row["escalation"] == {"rung": 2, "outcome": "merged"}
    stuck = dict(INFO, labels=[{"name": "needs-human"}])
    assert metrics.summarize(stuck, runs, [])["escalation"] == {"rung": 3, "outcome": "needs-human"}
    assert metrics.summarize(INFO, [ci_run("1", "1")], [])["escalation"]["rung"] == 0


def test_issue_number_from_branch_or_body():
    assert link.issue_number(INFO) == 5
    assert link.issue_number({"head": {"ref": "x"}, "body": "Closes #12"}) == 12
    assert link.issue_number({"head": {"ref": "x"}, "body": ""}) is None


def token_row(role, **kw):
    base = {
        "run_id": role,
        "role": role,
        "issue": None,
        "pr": None,
        "model": "claude-opus-5-5",
        "effort": "high",
        "input_tokens": 1,
        "output_tokens": 2,
        "cache_read_tokens": 3,
        "cache_write_tokens": 4,
        "cost_usd": 0.5,
    }
    return {**base, **kw}


def test_agents_filled_from_token_rows_and_agent_runs_counted():
    tokens = [
        token_row("builder", issue=5),
        token_row("builder", issue=5, run_id="b2", model="claude-sonnet-5-5"),
        token_row("reviewer", pr=7, input_tokens=None, cost_usd=0.25),
        token_row("builder", issue=99),
    ]
    row = metrics.summarize(INFO, [], [], ISSUE, tokens)
    builder = row["agents"]["builder"]
    assert builder["runs"] == 2
    assert builder["input_tokens"] == 2
    assert builder["output_tokens"] == 4
    assert builder["cache_read_tokens"] == 6
    assert builder["cache_write_tokens"] == 8
    assert builder["cost_usd"] == 1.0
    assert builder["models"] == ["claude-opus-5-5", "claude-sonnet-5-5"]
    assert builder["efforts"] == ["high"]
    assert row["agents"]["reviewer"]["cost_usd"] == 0.25
    assert row["agent_runs"] == 3


def test_agents_empty_without_token_rows_keeps_workflow_count():
    row = metrics.summarize(INFO, [{"name": "Independent review", "conclusion": "success"}], [])
    assert row["agents"] == {}
    assert row["agent_runs"] == 1


def test_read_token_rows_skips_garbage():
    text = json.dumps({"role": "lead"}) + "\nnope\n[1]\n"
    assert costs.read_token_rows(text) == [{"role": "lead"}]


def test_backfill_sets_phase_and_keeps_other_lines():
    old = json.dumps({"pr": 1, "merged_at": "2026-11-24T10:00:00Z"})
    new = json.dumps({"pr": 2, "merged_at": "2026-11-24T10:00:00Z", "phase": 9})
    out = backfill.backfill(f"{old}\ngarbage\n{new}\n")
    lines = out.splitlines()
    assert json.loads(lines[0])["phase"] == 1
    assert lines[1] == "garbage"
    assert json.loads(lines[2])["phase"] == 1
    assert backfill.backfill(out) == out


def pr_row(day, green, rounds, blocking=0, fail=0):
    return {
        "merged_at": f"{day}T10:00:00Z",
        "first_pass_ci": green,
        "fix_rounds": rounds,
        "blocking_findings": blocking,
        "functional_fail": fail,
    }


def test_aggregate_per_day_and_phase():
    rows = [
        pr_row("2026-11-24", True, 1),
        pr_row("2026-11-24", False, 3, 2, 1),
        pr_row("2026-11-25", True, 0),
    ]
    tokens = [
        {"date": "2026-11-24", "role": "builder", "cost_usd": 1.5},
        {"date": "2026-11-24", "role": "builder", "cost_usd": 0.5},
        {"date": "2026-11-25", "role": "lead", "cost_usd": 2.0},
        {"date": "2026-11-25", "role": "tester", "cost_usd": None},
    ]
    days = report.aggregate(rows, tokens, "day")
    assert days[0]["prs"] == 2
    assert days[0]["first_run_green"] == 1
    assert days[0]["fix_rounds"] == 4
    assert days[0]["fix_rounds_per_pr"] == 2.0
    assert days[0]["blocking_findings"] == 2
    assert days[0]["functional_fail"] == 1
    assert days[0]["cost"]["builder"] == 2.0
    assert days[1]["cost"]["lead"] == 2.0
    phases = report.aggregate(rows, tokens, "phase")
    assert phases[0]["group"] == 1
    assert phases[0]["prs"] == 3
    assert phases[0]["cost"] == {"lead": 2.0, "builder": 2.0, "tester": 0.0, "reviewer": 0.0}


def test_render_lists_each_group_with_cost_columns():
    rows = report.aggregate([pr_row("2026-11-24", True, 1)], [], "day")
    text = report.render("day", rows)
    assert "2026-11-24 | 1 | 1 of 1 | 1 | 1.0 | 0 | 0 |" in text
    assert "lead $" in text


def test_report_counts_a_day(tmp_path):
    rows = [pr_row("2026-11-30", True, 2)] * 12
    path = tmp_path / "m.jsonl"
    path.write_text("\n".join(json.dumps(r) for r in rows))
    days = report.aggregate(report.read_rows(path.read_text()), [], "day")
    assert (days[0]["prs"], days[0]["first_run_green"], days[0]["fix_rounds"]) == (12, 12, 24)


def test_workflow_passes_tokens_and_backfills():
    text = (Path(__file__).parents[1] / ".github/workflows/retro-data.yml").read_text()
    assert "pr-metrics.py" in text
    assert "tokens.jsonl > " in text
    assert "metrics-backfill.py metrics.jsonl" in text


def test_token_row_without_role_is_skipped():
    rows = costs.read_token_rows('{"pr": 7}\n{"role": "tester", "pr": 7}\n')
    assert list(costs.agent_costs(rows, 7, None)) == ["tester"]


def test_unreadable_issue_still_produces_a_row(monkeypatch, capsys):
    def fake_gh(path):
        if "/issues/5" in path and not path.endswith("/comments"):
            raise subprocess.CalledProcessError(1, "gh")
        if path.endswith("/pulls/7"):
            return [INFO]
        if "/actions/runs" in path:
            return [{"workflow_runs": []}]
        return [[]]

    monkeypatch.setenv("GITHUB_REPOSITORY", "o/r")
    monkeypatch.setattr(metrics, "gh", fake_gh)
    metrics.main("7")
    row = json.loads(capsys.readouterr().out)
    assert row["pr"] == 7
    assert row["issue_to_merge_s"] is None


def test_report_skips_rows_without_a_date():
    rows = [pr_row("2026-11-24", True, 1), {"pr": 1}]
    days = report.aggregate(rows, [{"role": "lead", "cost_usd": 1}], "day")
    assert [d["prs"] for d in days] == [1]


def stale_row():
    return {**pr_row("2026-12-10", True, 0), "merged_at": "2026-12-10T21:18:28Z", "phase": 3}


def test_stale_stored_phase_counts_in_the_merge_phase_in_report_data():
    assert list(report_data.by_phase([stale_row()])) == [4]
    assert report_data.by_day([stale_row()])[0]["phase"] == 4
    assert list(report_data.build([stale_row()], [])["phases"]) == ["4"]


def test_stale_stored_phase_counts_in_the_merge_phase_in_phase_report():
    groups = report.aggregate([stale_row()], [], "phase")
    assert [(g["group"], g["prs"]) for g in groups] == [(4, 1)]


def test_backfill_rewrites_a_stale_stored_phase():
    out = backfill.backfill(json.dumps(stale_row()) + "\n")
    assert json.loads(out)["phase"] == 4
    assert backfill.backfill(out) == out


def test_committed_report_and_readme_close_out_phase_4():
    root = Path(__file__).parents[1]
    readme = (root / "README.md").read_text(encoding="utf-8")
    data = json.loads((root / "docs/experiment.json").read_text(encoding="utf-8"))
    assert data["phases"]["4"]["prs"] >= 8
    assert any(c["change"].startswith("#242 ") and c["phase"] == "4" for c in data["changes"])
    assert "### Phase 4: Dashboard MVP" in readme
    assert "| Phase 4 | " in readme
    assert "not built" not in readme


def test_committed_report_and_readme_close_out_phase_5():
    root = Path(__file__).parents[1]
    readme = (root / "README.md").read_text(encoding="utf-8")
    data = json.loads((root / "docs/experiment.json").read_text(encoding="utf-8"))
    assert data["phases"]["5"]["prs"] >= 15
    assert "### Phase 5: Releases and rollback" in readme
    assert "| Phase 5 | " in readme


def test_committed_report_and_readme_close_out_phase_6():
    root = Path(__file__).parents[1]
    readme = (root / "README.md").read_text(encoding="utf-8")
    data = json.loads((root / "docs/experiment.json").read_text(encoding="utf-8"))
    assert data["phases"]["6"]["prs"] >= 20
    assert "Phases 0 to 6 are done" in readme
    assert "### Phase 6: Observability" in readme
    assert "| Phase 6 | " in readme


def test_report_command_splits_prs_at_the_phase_7_start(tmp_path):
    root = Path(__file__).parents[1]
    (tmp_path / "docs").mkdir()
    (tmp_path / "docs/plan.md").write_text((root / "docs/plan.md").read_text(encoding="utf-8"))
    (tmp_path / "README.md").write_text(
        "<!-- phase-report:start -->\n<!-- phase-report:end -->\n", encoding="utf-8"
    )
    rows = [
        {**pr_row("2026-12-28", True, 0), "pr": 1, "merged_at": "2026-12-28T14:29:22Z"},
        {**pr_row("2026-12-28", True, 0), "pr": 2, "merged_at": "2026-12-28T14:29:23Z"},
    ]
    path = tmp_path / "m.jsonl"
    path.write_text("".join(json.dumps(r) + "\n" for r in rows), encoding="utf-8")
    command = [sys.executable, str(CI / "report-generate.py"), str(path), "--root", str(tmp_path)]
    subprocess.run(command, check=True)  # noqa: S603 - this interpreter and a repo script
    data = json.loads((tmp_path / "docs/experiment.json").read_text(encoding="utf-8"))
    assert {number: group["prs"] for number, group in data["phases"].items()} == {"6": 1, "7": 1}


def test_readme_phase_5_cost_equals_the_table():
    readme = (Path(__file__).parents[1] / "README.md").read_text(encoding="utf-8")
    section = readme.split("### Phase 5:")[1].split("\n### ")[0]
    text = re.search(
        r"\*\*Cost, about \$(\d+)\*\*: builders ([\d.]+), tester ([\d.]+), reviewer ([\d.]+)\.",
        section,
    )
    total, *parts = (float(value) for value in text.groups())
    table = re.search(r"^\| Phase 5 \|.*\| ([\d.]+) \|$", readme, re.MULTILINE)
    data = json.loads((Path(__file__).parents[1] / "docs/experiment.json").read_text("utf-8"))
    cost = data["phases"]["5"]["cost"]
    assert parts == [cost["builder"], cost["tester"], cost["reviewer"]]
    assert total == round(float(table.group(1)))


def test_readme_names_the_phase_5_close_out_prs_in_phase_6():
    readme = (Path(__file__).parents[1] / "README.md").read_text(encoding="utf-8")
    section = readme.split("### Phase 6:")[1].split("\n### ")[0]
    assert "#310" in section and "#311" in section


ROOT = Path(__file__).parents[1]
LATER = ((8, "2027-01-05T08:00:00Z"),)


def agent_tokens():
    path = ROOT / "scripts" / "agents" / "agent-tokens.py"
    spec = importlib.util.spec_from_file_location("agent_tokens_phase", path)
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


def issue(number, created, title="Phase 8", **extra):
    return {"number": number, "created_at": created, "milestone": {"title": title}, **extra}


ISSUES = [
    issue(356, "2026-12-28T14:29:23Z", title="Phase 7"),
    issue(600, "2027-01-05T08:00:00Z"),
    issue(601, "2027-01-05T09:00:00Z"),
    issue(599, "2027-01-04T00:00:00Z", pull_request={}),
    issue(90, "2026-12-17T11:42:02Z", title="Project end"),
    {"number": 1, "created_at": "2026-12-29T00:00:00Z", "milestone": None},
]


@pytest.mark.parametrize(
    ("stamp", "number"),
    [
        ("2026-12-19T09:15:41Z", 5),
        ("2026-12-19T09:15:42Z", 6),
        ("2026-12-28T14:29:22Z", 6),
        ("2026-12-28T14:29:23Z", 7),
        ("2027-01-05T07:59:59Z", 7),
        ("2027-01-05T08:00:00Z", 8),
    ],
)
def test_derived_starts_set_the_row_phase_at_each_boundary(stamp, number):
    info = dict(INFO, merged_at=stamp)
    assert metrics.summarize(info, [], [], later=LATER)["phase"] == number


def test_backfill_corrects_rows_that_were_counted_as_an_earlier_phase():
    rows = [
        {"pr": 1, "merged_at": "2026-12-20T00:00:00Z", "phase": 5},
        {"pr": 2, "merged_at": "2026-12-29T00:00:00Z", "phase": 5},
        {"pr": 3, "merged_at": "2027-01-06T00:00:00Z", "phase": 7},
    ]
    text = "".join(json.dumps(r) + "\n" for r in rows)
    out = backfill.backfill(text, later=LATER).splitlines()
    assert [json.loads(line)["phase"] for line in out] == [6, 7, 8]


def test_new_phase_comes_from_the_milestones_without_a_code_change(monkeypatch, capsys):
    items = [*ISSUES, issue(700, "2027-02-01T08:00:00Z", title="Phase 9")]
    monkeypatch.setenv("GITHUB_REPOSITORY", "o/r")
    monkeypatch.setattr(starts.phase_close, "fetch", lambda path: items)
    starts.main()
    text = capsys.readouterr().out
    assert phase.parse_starts(text) == (
        (8, "2027-01-05T08:00:00Z"),
        (9, "2027-02-01T08:00:00Z"),
    )


def test_load_starts_reads_the_file_named_in_the_environment(monkeypatch, tmp_path):
    path = tmp_path / "s.json"
    path.write_text('[[8, "2027-01-05T08:00:00Z"]]')
    monkeypatch.setenv("MLC_PHASE_STARTS", str(path))
    assert phase.load_starts() == LATER


@pytest.mark.parametrize(
    "text",
    [None, "", "nope", "{}", "[7]", '[["7", "x"]]', "[[7]]", "[[7, 5]]", '[[true, "x"]]'],
)
def test_unreadable_starts_fall_back_and_say_so(monkeypatch, tmp_path, capsys, text):
    path = tmp_path / "s.json"
    if text is not None:
        path.write_text(text)
    monkeypatch.setenv("MLC_PHASE_STARTS", str(path))
    assert phase.load_starts() == ()
    assert "using PHASE_STARTS" in capsys.readouterr().err


def fake_git(monkeypatch, outcomes):
    calls = []

    def run(command, **kwargs):
        calls.append((command[3], kwargs))
        outcome = outcomes[command[3]]
        if isinstance(outcome, Exception):
            raise outcome
        return subprocess.CompletedProcess(command, 0, stdout=outcome)

    monkeypatch.delenv("MLC_PHASE_STARTS")
    monkeypatch.setattr(phase.subprocess, "run", run)
    return calls


def test_starts_are_read_from_agent_data_after_a_fetch(monkeypatch):
    calls = fake_git(monkeypatch, {"fetch": "", "show": '[[8, "2027-01-05T08:00:00Z"]]'})
    assert phase.load_starts() == LATER
    assert [c[0] for c in calls] == ["fetch", "show"]
    assert all(kwargs["timeout"] for _, kwargs in calls)


def test_a_hung_fetch_uses_the_last_fetched_starts_and_says_so(monkeypatch, capsys):
    hung = subprocess.TimeoutExpired("git", 30)
    fake_git(monkeypatch, {"fetch": hung, "show": '[[8, "2027-01-05T08:00:00Z"]]'})
    assert phase.load_starts() == LATER
    assert "may be old" in capsys.readouterr().err


@pytest.mark.parametrize(
    "error",
    [
        subprocess.CalledProcessError(128, "git"),
        subprocess.TimeoutExpired("git", 30),
        FileNotFoundError("git"),
    ],
)
def test_no_starts_on_agent_data_falls_back(monkeypatch, capsys, error):
    fake_git(monkeypatch, {"fetch": "", "show": error})
    assert phase.load_starts() == ()
    assert "using PHASE_STARTS" in capsys.readouterr().err


def usage_session(*stamps):
    return {"messages": [(stamp, 10 * (i + 1)) for i, stamp in enumerate(stamps)]}


def test_token_totals_split_phase_5_into_5_6_and_7():
    tokens = agent_tokens()
    session = usage_session(
        "2026-12-12T00:00:00Z",
        "2026-12-20T00:00:00Z",
        "2026-12-29T00:00:00Z",
        "2027-01-06T00:00:00Z",
    )
    old = tokens.phase_totals([session])
    new = tokens.phase_totals([session], LATER)
    assert {k: v["tokens"] for k, v in new.items()} == {"5": 10, "6": 20, "7": 30, "8": 40}
    assert sum(v["tokens"] for v in new.values()) == sum(v["tokens"] for v in old.values())


def test_agent_tokens_main_uses_the_saved_starts(monkeypatch, tmp_path, capsys):
    path = tmp_path / "s.json"
    path.write_text('[[8, "2027-01-05T08:00:00Z"]]')
    monkeypatch.setenv("MLC_PHASE_STARTS", str(path))
    log = tmp_path / "a.jsonl"
    message = {
        "type": "assistant",
        "timestamp": "2027-01-06T00:00:00Z",
        "message": {"id": "m1", "usage": {"input_tokens": 5}},
    }
    prompt = {"type": "user", "message": {"content": "You are the lead agent"}}
    log.write_text(json.dumps(prompt) + "\n" + json.dumps(message) + "\n")
    tokens = agent_tokens()
    monkeypatch.setattr(tokens, "LEAD_GLOB", str(log))
    monkeypatch.setattr(tokens, "BUILDER_GLOB", str(tmp_path / "none"))
    monkeypatch.setattr(tokens, "CACHE", str(tmp_path / "cache.json"))
    monkeypatch.setattr(tokens, "finished_runs", lambda workflow: [])
    tokens.main()
    assert list(json.loads(capsys.readouterr().out)["lead"]["by_phase"]) == ["8"]


def run_script(name, *args, starts_path):
    return subprocess.run(  # noqa: S603
        [sys.executable, str(CI / name), *args],
        capture_output=True,
        text=True,
        check=True,
        env={**os.environ, "MLC_PHASE_STARTS": str(starts_path)},
    ).stdout


@pytest.mark.parametrize("name", ["phase-report.py", "quality-measures.py"])
def test_report_scripts_group_by_the_saved_starts(tmp_path, name):
    path = tmp_path / "s.json"
    path.write_text('[[8, "2027-01-05T08:00:00Z"]]')
    rows = tmp_path / "m.jsonl"
    row = {**pr_row("2027-01-06", True, 0), "human_comments": 1}
    rows.write_text(json.dumps(row) + "\n")
    out = run_script(name, str(rows), starts_path=path)
    phase_table = out.split("day |")[0]
    assert "\n8 | " in phase_table


def test_phase_report_splits_token_cost_at_the_derived_start():
    tokens = [
        {"date": "2027-01-05", "timestamp": f"2027-01-05T{time}Z", "role": role, "cost_usd": 1.0}
        for time, role in (("07:00:00", "lead"), ("09:00:00", "lead"), ("10:00:00", "tester"))
    ]
    rows = [pr_row("2026-12-29", True, 0), pr_row("2027-01-06", True, 0)]
    groups = report.aggregate(rows, tokens, "phase", LATER)
    assert [(g["group"], g["cost"]["lead"], g["cost"]["tester"]) for g in groups] == [
        (7, 1.0, 0.0),
        (8, 1.0, 1.0),
    ]


def step_named(marker):
    workflow = yaml.safe_load((ROOT / ".github/workflows/retro-data.yml").read_text("utf-8"))
    steps = workflow["jobs"]["collect"]["steps"]
    return next(s["run"] for s in steps if marker in s.get("run", ""))


def derive(tmp_path, gh_body, previous):
    bin_dir, work = tmp_path / "bin", tmp_path / "work"
    bin_dir.mkdir()
    work.mkdir()
    (bin_dir / "gh").write_text(f"#!/bin/sh\n{gh_body}\n")
    (bin_dir / "git").write_text(
        f"#!/bin/sh\n{'printf %s ' + repr(previous) if previous else 'exit 128'}\n"
    )
    for tool in bin_dir.iterdir():
        tool.chmod(0o755)
    target = tmp_path / "starts.json"
    script = step_named("phase-starts.py").replace("/tmp/phase-starts", str(target)[:-5])  # noqa: S108
    python_dir = Path(sys.executable).parent
    env = {
        **os.environ,
        "PATH": f"{bin_dir}:{python_dir}:{os.environ['PATH']}",
        "GITHUB_REPOSITORY": "o/r",
    }
    subprocess.run(["bash", "-e", "-c", script], cwd=ROOT, env=env, check=True)  # noqa: S603, S607
    return target


def test_workflow_step_writes_the_derived_starts(tmp_path):
    answer = tmp_path / "answer.json"
    answer.write_text(json.dumps([ISSUES]))
    target = derive(tmp_path, f"cat '{answer}'", None)
    assert phase.parse_starts(target.read_text()) == LATER


BROKEN_GH = [
    "exit 1",
    "echo not-json",
    "echo '{}'",
    "echo '[[]]'",
    """echo '[{"message": "x"}]'""",
]


@pytest.mark.parametrize("gh_body", BROKEN_GH)
def test_workflow_step_keeps_the_previous_starts_when_github_fails(tmp_path, gh_body):
    target = derive(tmp_path, gh_body, '[[8, "2027-01-05T08:00:00Z"]]')
    assert phase.parse_starts(target.read_text()) == LATER


def test_workflow_step_without_any_starts_leaves_no_file(tmp_path):
    assert not derive(tmp_path, "exit 1", None).exists()


def test_workflow_may_read_issues_and_names_the_starts_file():
    workflow = yaml.safe_load((ROOT / ".github/workflows/retro-data.yml").read_text("utf-8"))
    assert workflow["permissions"]["issues"] == "read"
    assert workflow["jobs"]["collect"]["env"]["MLC_PHASE_STARTS"] == "/tmp/phase-starts.json"  # noqa: S108


def saved_later(monkeypatch, tmp_path):
    path = tmp_path / "s.json"
    path.write_text('[[8, "2027-01-05T08:00:00Z"]]')
    monkeypatch.setenv("MLC_PHASE_STARTS", str(path))


def test_pr_metrics_command_and_catch_up_use_the_saved_starts(monkeypatch, tmp_path, capsys):
    merged = dict(INFO, merged_at="2027-01-06T00:00:00Z")

    def fake_gh(path):
        if "search/issues" in path:
            return [{"items": [{"number": 7}]}]
        if path.endswith("/pulls/7"):
            return [merged]
        if "/actions/runs" in path:
            return [{"workflow_runs": []}]
        return [[]]

    saved_later(monkeypatch, tmp_path)
    monkeypatch.setenv("GITHUB_REPOSITORY", "o/r")
    monkeypatch.setattr(metrics, "gh", fake_gh)
    empty = tmp_path / "m.jsonl"
    empty.write_text("")
    metrics.main("7")
    metrics.missing(str(empty), "", "8")
    rows = [json.loads(line) for line in capsys.readouterr().out.splitlines()]
    assert [r["phase"] for r in rows] == [8, 8]


def test_report_generator_command_uses_the_saved_starts(monkeypatch, tmp_path):
    generator = load("report-generate")
    seen = []
    saved_later(monkeypatch, tmp_path)
    rows = tmp_path / "m.jsonl"
    rows.write_text("")
    monkeypatch.setattr(generator, "generate", lambda root, text, later: seen.append(later))
    monkeypatch.setattr(sys, "argv", ["report-generate.py", str(rows)])
    generator.main()
    assert seen == [LATER]


def test_issues_missing_keys_do_not_hide_the_phase_start():
    items = [
        {},
        {"number": 2, "milestone": {}},
        {"number": 3, "milestone": {"title": "Phase 8"}},
        issue(600, "2027-01-05T08:00:00Z"),
    ]
    assert phase.derived_starts(phase.milestone_phases(items)) == [LATER[0]]


def test_a_bad_last_entry_rejects_the_whole_file():
    with pytest.raises(ValueError, match="bad entry"):
        phase.parse_starts('[[8, "2027-01-05T08:00:00Z"], [9]]')
