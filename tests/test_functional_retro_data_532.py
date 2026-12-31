import json
import os
import shutil
import subprocess
import sys

import pytest
import yaml
from test_pr_metrics import INFO
from test_retro_data_push import ROOT, Repo, git

FAKE_GH = """
import json, os, sys, time

path = sys.argv[-1]
broken = json.loads(os.environ["FAKE_GH_BROKEN"])
pr = broken.get("pr")
issue = pr and pr + 1000
current = os.environ["FAKE_GH_MARK"]
if "/pulls/" in path and not path.endswith("/commits"):
    open(current, "w").write(path.rsplit("/", 1)[1])
asked = int(open(current).read()) if os.path.exists(current) else 0
hit = asked == pr and {
    "issue": path.endswith(f"/issues/{issue}"),
    "commits": path.endswith("/commits"),
    "workflow_runs": "event=workflow_run" in path,
}.get(broken.get("lookup"), False)
if hit:
    if broken["how"] == "hang":
        time.sleep(30)
    sys.stderr.write(f"gh: Broken (HTTP {broken['how']})\\n")
    sys.exit(1)
if path.startswith("search/issues"):
    print(json.dumps([{"items": [{"number": n} for n in (7, 1, 348)]}]))
elif "/actions/runs" in path:
    print(json.dumps([{"workflow_runs": []}]))
elif path.endswith(("/comments", "/commits")):
    print("[[]]")
elif "/pulls/" in path:
    info = json.loads(os.environ["FAKE_GH_INFO"])
    number = int(path.rsplit("/", 1)[1])
    info.update(number=number, head={"ref": "x"}, body=f"Closes #{number + 1000}")
    print(json.dumps([info]))
else:
    print(json.dumps([{"number": asked + 1000, "created_at": "2026-11-20T10:00:00Z"}]))
"""


def rows(repo):
    text = git(repo.tmp, f"--git-dir={repo.origin}", "show", "agent-data:metrics.jsonl")
    return [json.loads(line) for line in text.splitlines()]


def prs(repo):
    return [r["pr"] for r in rows(repo)]


def repo_with_short_timeout(tmp_path):
    repo = Repo(tmp_path, "")
    script = repo.work / "scripts" / "ci" / "pr-metrics.py"
    source = script.read_text("utf-8")
    assert "GH_TIMEOUT_S = 120\n" in source
    script.write_text(source.replace("GH_TIMEOUT_S = 120\n", "GH_TIMEOUT_S = 5\n"))
    repo.commit(repo.work, "main")
    gh = tmp_path / "bin" / "gh"
    gh.parent.mkdir()
    gh.write_text(f"#!{sys.executable}\n{FAKE_GH}")
    gh.chmod(0o755)
    return repo


def merge(repo, broken):
    workflow = yaml.safe_load((ROOT / ".github/workflows/retro-data.yml").read_text("utf-8"))
    runner = repo.tmp / "runner"
    runner.mkdir(exist_ok=True)
    env = {
        **os.environ,
        "PATH": f"{repo.tmp / 'bin'}:{os.path.dirname(sys.executable)}:{os.environ['PATH']}",
        "GITHUB_REPOSITORY": "o/r",
        "FAKE_GH_BROKEN": json.dumps(broken),
        "FAKE_GH_INFO": json.dumps(INFO),
        "FAKE_GH_MARK": str(repo.tmp / "asked"),
    }
    git(repo.work, "checkout", "-qf", "main")
    log = ""
    for step in workflow["jobs"]["collect"]["steps"][1:]:
        script = step["run"].replace("/tmp/", f"{runner}/")  # noqa: S108 the workflow's literal path
        script = script.replace("${{ github.event.pull_request.number }}", "7")
        done = subprocess.run(  # noqa: S603
            ["bash", "-e", "-c", script],  # noqa: S607
            cwd=repo.work,
            env=env,
            capture_output=True,
            text=True,
            timeout=60,
        )
        assert done.returncode == 0, done.stderr
        log += done.stdout + done.stderr
    return log


BROKEN = [
    ("issue", "hang", "TimeoutExpired"),
    ("commits", "hang", "TimeoutExpired"),
    ("workflow_runs", "hang", "TimeoutExpired"),
    ("issue", "502", "CalledProcessError"),
]


@pytest.mark.parametrize("pr", [1, 348], ids=["first", "last"])
@pytest.mark.parametrize(("lookup", "how", "error"), BROKEN)
def test_catch_up_leaves_out_only_the_broken_pr_and_retries_it(tmp_path, pr, lookup, how, error):
    repo = repo_with_short_timeout(tmp_path)
    other = {1: 348, 348: 1}[pr]
    log = merge(repo, {"pr": pr, "lookup": lookup, "how": how})
    assert f"::warning::no metrics row for PR #{pr}: {error}" in log
    assert sorted(prs(repo)) == sorted([7, other])
    merge(repo, {})
    assert sorted(prs(repo)) == [1, 7, 348]
    assert {r["pr"]: r["issue"] for r in rows(repo)}[pr] == pr + 1000


@pytest.mark.parametrize("lookup", ["issue", "commits", "workflow_runs"])
def test_a_hung_lookup_for_the_merged_pr_still_pushes_its_row(tmp_path, lookup):
    repo = repo_with_short_timeout(tmp_path)
    merge(repo, {"pr": 7, "lookup": lookup, "how": "hang"})
    assert sorted(prs(repo)) == [1, 7, 348]


@pytest.mark.parametrize("status", ["404", "410"])
def test_a_gone_issue_still_gets_a_caught_up_row(tmp_path, status):
    repo = repo_with_short_timeout(tmp_path)
    log = merge(repo, {"pr": 348, "lookup": "issue", "how": status})
    assert "no metrics row" not in log
    assert sorted(prs(repo)) == [1, 7, 348]


def test_one_failed_fetch_skips_the_catch_up_and_keeps_the_stored_rows(tmp_path):
    repo = repo_with_short_timeout(tmp_path)
    merge(repo, {})
    before = rows(repo)
    git(repo.work, "checkout", "-qf", "main")
    git(repo.work, "update-ref", "-d", "refs/remotes/origin/agent-data")
    failed = tmp_path / "fetch-failed"
    shim = tmp_path / "bin" / "git"
    shim.write_text(
        f"#!{sys.executable}\n"
        "import os, pathlib, sys\n"
        f"mark = pathlib.Path({str(failed)!r})\n"
        "if sys.argv[1] == 'fetch' and not mark.exists():\n"
        "    mark.touch()\n"
        "    sys.exit(128)\n"
        f"os.execv({shutil.which('git')!r}, ['git', *sys.argv[1:]])\n"
    )
    shim.chmod(0o755)
    log = merge(repo, {})
    assert failed.exists()
    assert "::warning::origin/agent-data is absent, skipping the catch-up" in log
    assert rows(repo) == before
