import json
import os
import shutil
import subprocess
import sys
from pathlib import Path

import pytest
import yaml
from test_pr_metrics import INFO, pr_metrics

ROOT = Path(__file__).parents[1]
TOKENS = json.dumps({"role": "builder", "pr": 348, "cost_usd": 1.5}) + "\n"


def git(cwd, *args):
    done = subprocess.run(["git", *args], cwd=cwd, check=True, capture_output=True, text=True)  # noqa: S603, S607
    return done.stdout


def row(pr):
    return json.dumps({"pr": pr, "phase": 6, "agents": {}, "agent_runs": 0})


class Repo:
    def __init__(self, tmp_path, seed):
        self.tmp = tmp_path
        self.origin = tmp_path / "origin.git"
        git(tmp_path, "init", "-q", "--bare", "-b", "main", str(self.origin))
        self.work = self.clone("work")
        shutil.copytree(ROOT / "scripts" / "ci", self.work / "scripts" / "ci")
        self.commit(self.work, "main")
        if seed is not None:
            other = self.clone("seed")
            git(other, "checkout", "-q", "--orphan", "agent-data")
            git(other, "rm", "-rfq", "--ignore-unmatch", ".")
            (other / "metrics.jsonl").write_text(seed)
            self.commit(other, "agent-data")

    def clone(self, name):
        git(self.tmp, "clone", "-q", str(self.origin), str(self.tmp / name))
        return self.tmp / name

    def commit(self, clone, branch):
        git(clone, "add", "-A")
        git(clone, "-c", "user.name=t", "-c", "user.email=t@t", "commit", "-qm", "x")
        git(clone, "push", "-q", "origin", f"HEAD:{branch}")

    def hook(self, body):
        path = self.origin / "hooks" / "pre-receive"
        path.write_text(f"#!/bin/sh\n{body}\n")
        path.chmod(0o755)

    def reject(self, times):
        count = self.tmp / "pushes"
        count.write_text("")
        self.hook(f'echo x >> "{count}"\n[ "$(wc -l < "{count}")" -gt {times} ]')
        return count

    def run_step(self, new_rows):
        workflow = yaml.safe_load((ROOT / ".github/workflows/retro-data.yml").read_text("utf-8"))
        runner = self.tmp / "runner"
        runner.mkdir(exist_ok=True)
        script = workflow["jobs"]["collect"]["steps"][-1]["run"]
        script = script.replace("/tmp/", f"{runner}/")  # noqa: S108 the workflow's literal path
        script = script.replace("${{ github.event.pull_request.number }}", "7")
        (runner / "tokens.jsonl").write_text(TOKENS)
        (runner / "row.json").write_text(new_rows[0] + "\n")
        (runner / "missing.jsonl").write_text("".join(f"{r}\n" for r in new_rows[1:]))
        git(self.work, "checkout", "-qf", "main")
        env = {**os.environ, "PATH": f"{Path(sys.executable).parent}:{os.environ['PATH']}"}
        return subprocess.run(  # noqa: S603
            ["bash", "-e", "-c", script],  # noqa: S607
            cwd=self.work,
            env=env,
            capture_output=True,
            text=True,
        )

    def rows(self):
        text = git(self.origin, "show", "agent-data:metrics.jsonl")
        return [json.loads(line) for line in text.splitlines()]

    def prs(self):
        return [r["pr"] for r in self.rows()]


def test_a_push_rejected_once_still_records_each_row_once(tmp_path):
    repo = Repo(tmp_path, row(1) + "\n")
    pushes = repo.reject(1)
    done = repo.run_step([row(7), row(348)])
    assert done.returncode == 0, done.stderr
    assert repo.prs() == [1, 7, 348]
    assert len(pushes.read_text().splitlines()) == 2


def test_a_concurrent_push_loses_no_row_and_duplicates_none(tmp_path):
    repo = Repo(tmp_path, row(1) + "\n")
    other = repo.clone("other")
    git(other, "checkout", "-q", "agent-data")
    with (other / "metrics.jsonl").open("a") as metrics:
        metrics.write(f"{row(2)}\n{row(348)}\n")
    git(other, "add", "-A")
    git(other, "-c", "user.name=t", "-c", "user.email=t@t", "commit", "-qm", "other")
    git(other, "push", "-q", "origin", "HEAD:refs/heads/held")
    mark = tmp_path / "raced"
    repo.hook(
        f'[ -e "{mark}" ] && exit 0\ntouch "{mark}"\n'
        "unset GIT_QUARANTINE_PATH\n"
        "git update-ref refs/heads/agent-data refs/heads/held\nexit 1"
    )
    done = repo.run_step([row(7), row(348)])
    assert done.returncode == 0, done.stderr
    assert repo.prs() == [1, 2, 348, 7]


def test_three_rejected_pushes_fail_the_run(tmp_path):
    repo = Repo(tmp_path, row(1) + "\n")
    pushes = repo.reject(99)
    done = repo.run_step([row(7)])
    assert done.returncode == 1
    assert len(pushes.read_text().splitlines()) == 3
    assert repo.prs() == [1]


@pytest.mark.parametrize("rejected", [0, 1])
def test_the_first_row_ever_creates_the_branch(tmp_path, rejected):
    repo = Repo(tmp_path, None)
    repo.reject(rejected)
    done = repo.run_step([row(7)])
    assert done.returncode == 0, done.stderr
    assert repo.prs() == [7]


def test_the_second_run_adds_nothing_and_the_added_row_has_agent_costs(tmp_path):
    repo = Repo(tmp_path, row(1))
    assert repo.run_step([row(7), row(348)]).returncode == 0
    head = git(repo.origin, "rev-parse", "agent-data")
    done = repo.run_step([row(7), row(348)])
    assert done.returncode == 0, done.stderr
    assert git(repo.origin, "rev-parse", "agent-data") == head
    assert repo.prs() == [1, 7, 348]
    assert repo.rows()[2]["agents"]["builder"]["cost_usd"] == 1.5


def test_junk_new_rows_are_not_appended(tmp_path):
    repo = Repo(tmp_path, row(1) + "\n")
    junk = ['{"pr": 9', "[]", '{"title": "no pr"}', '{"pr": "8"}', row(5), row(5)]
    assert repo.run_step([row(7), *junk]).returncode == 0
    assert repo.prs() == [1, 7, 5]


def fake_search(items, broken=(), error=None):
    def gh(path):
        if path.startswith("search/issues"):
            assert "is:merged+merged:%3E%3D" in path
            return [{"items": items[:2]}, {"items": items[2:]}]
        if "/actions/runs" in path:
            return [{"workflow_runs": []}]
        if path.endswith(("/comments", "/commits")):
            return [[]]
        pr = int(path.rsplit("/", 1)[1])
        if pr in broken:
            raise error
        return [{**INFO, "number": pr, "head": {"ref": "x"}}]

    return gh


def missing_rows(tmp_path, monkeypatch, capsys, gh):
    metrics = tmp_path / "metrics.jsonl"
    metrics.write_text("garbage\n" + row(1) + "\n")
    tokens = tmp_path / "tokens.jsonl"
    tokens.write_text(TOKENS)
    monkeypatch.setenv("GITHUB_REPOSITORY", "o/r")
    monkeypatch.setattr(pr_metrics, "gh", gh)
    pr_metrics.missing(str(metrics), str(tokens), "7")
    out = capsys.readouterr()
    return [json.loads(line) for line in out.out.splitlines()], out.err


def test_only_merged_prs_without_a_row_are_built(tmp_path, monkeypatch, capsys):
    items = [{"number": 1}, {"number": 7}, {}, {"number": "9"}, {"number": 348}]
    rows, _ = missing_rows(tmp_path, monkeypatch, capsys, fake_search(items))
    assert [r["pr"] for r in rows] == [348]
    assert rows[0]["agents"]["builder"]["cost_usd"] == 1.5


@pytest.mark.parametrize(
    "error",
    [
        subprocess.CalledProcessError(1, "gh"),
        subprocess.TimeoutExpired("gh", 120),
        ValueError("not JSON"),
        KeyError("number"),
    ],
)
def test_one_unreadable_pr_does_not_hide_the_others(tmp_path, monkeypatch, capsys, error):
    gh = fake_search([{"number": 2}, {"number": 3}, {"number": 4}], broken={3}, error=error)
    rows, err = missing_rows(tmp_path, monkeypatch, capsys, gh)
    assert [r["pr"] for r in rows] == [2, 4]
    assert "PR #3" in err


def test_the_search_covers_the_last_14_days(tmp_path, monkeypatch, capsys):
    seen = []

    class Clock(pr_metrics.datetime):
        @classmethod
        def now(cls, tz=None):
            return cls(2026, 12, 30, 12, tzinfo=tz)

    monkeypatch.setattr(pr_metrics, "datetime", Clock)

    def gh(path):
        seen.append(path)
        return [{"items": []}]

    missing_rows(tmp_path, monkeypatch, capsys, gh)
    assert "merged:%3E%3D2026-12-16&" in seen[0]


def test_every_gh_call_has_a_deadline(monkeypatch):
    seen = {}

    def run(argv, **kwargs):
        seen.update(kwargs)
        return subprocess.CompletedProcess(argv, 0, stdout="[]")

    monkeypatch.setattr(pr_metrics.subprocess, "run", run)
    pr_metrics.gh("x")
    assert seen["timeout"] == 120


def test_a_failed_catch_up_still_reaches_the_push():
    workflow = yaml.safe_load((ROOT / ".github/workflows/retro-data.yml").read_text("utf-8"))
    steps = [s.get("run", "") for s in workflow["jobs"]["collect"]["steps"]]
    catch_up = next(s for s in steps if "--missing" in s)
    assert '|| echo "::warning::' in catch_up
    assert steps.index(catch_up) == len(steps) - 2
    assert "agent-data:metrics.jsonl > /tmp/metrics.jsonl" in steps[1]


STARTS = '[[7, "2026-12-28T14:29:23Z"]]'


def test_the_push_stores_the_starts_and_corrects_old_rows(tmp_path, monkeypatch):
    old = json.dumps({"pr": 1, "merged_at": "2026-12-29T00:00:00Z", "phase": 5})
    repo = Repo(tmp_path, old + "\n")
    path = tmp_path / "runner" / "phase-starts.json"
    path.parent.mkdir()
    path.write_text(STARTS)
    monkeypatch.setenv("MLC_PHASE_STARTS", str(path))
    done = repo.run_step([row(7)])
    assert done.returncode == 0, done.stderr
    assert repo.rows()[0]["phase"] == 7
    assert git(repo.origin, "show", "agent-data:phase-starts.json") == STARTS
