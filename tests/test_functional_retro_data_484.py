import json
import os
import subprocess
import sys

import pytest
import yaml
from test_pr_metrics import INFO
from test_retro_data_push import ROOT, TOKENS, Repo, git, row

FAKE_GH = """
import json, os, sys

path = sys.argv[-1]
mode = os.environ["FAKE_GH_MODE"]
if path.startswith("search/issues"):
    if mode == "search-fails":
        sys.exit("HTTP 403: rate limit")
    if mode == "search-without-items":
        print(json.dumps([{"message": "no items"}]))
    else:
        print(json.dumps([{"items": [{"number": 7}, {"number": 1}, {"number": 348}]}]))
elif "/actions/runs" in path:
    print(json.dumps([{"workflow_runs": []}]))
elif path.endswith(("/comments", "/commits")):
    print("[[]]")
else:
    info = json.loads(os.environ["FAKE_GH_INFO"])
    info.update(number=int(path.rsplit("/", 1)[1]), head={"ref": "x"})
    print(json.dumps([info]))
"""


def run_workflow(repo, mode):
    workflow = yaml.safe_load((ROOT / ".github/workflows/retro-data.yml").read_text("utf-8"))
    runner = repo.tmp / "runner"
    runner.mkdir(exist_ok=True)
    bin_dir = repo.tmp / "bin"
    bin_dir.mkdir(exist_ok=True)
    gh = bin_dir / "gh"
    gh.write_text(f"#!{sys.executable}\n{FAKE_GH}")
    gh.chmod(0o755)
    path = f"{bin_dir}:{os.path.dirname(sys.executable)}:{os.environ['PATH']}"
    env = {
        **os.environ,
        "PATH": path,
        "GITHUB_REPOSITORY": "o/r",
        "FAKE_GH_MODE": mode,
        "FAKE_GH_INFO": json.dumps(INFO),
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


def seeded(tmp_path):
    repo = Repo(tmp_path, row(1) + "\n")
    other = repo.clone("tokens")
    git(other, "checkout", "-q", "agent-data")
    (other / "tokens.jsonl").write_text(TOKENS)
    repo.commit(other, "agent-data")
    return repo


def test_the_real_steps_add_the_merged_and_the_missing_row_once(tmp_path):
    repo = seeded(tmp_path)
    repo.reject(1)
    log = run_workflow(repo, "ok")
    assert repo.prs() == [1, 7, 348]
    assert "push attempt 1 of 3 failed" in log
    assert repo.rows()[2]["agents"]["builder"]["cost_usd"] == 1.5
    assert git(repo.origin, "show", "agent-data:tokens.jsonl") == TOKENS
    head = git(repo.origin, "rev-parse", "agent-data")
    run_workflow(repo, "ok")
    assert git(repo.origin, "rev-parse", "agent-data") == head


@pytest.mark.parametrize(
    ("mode", "reason"),
    [("search-fails", "CalledProcessError"), ("search-without-items", "KeyError: 'items'")],
)
def test_a_broken_search_warns_and_still_records_the_merged_pr(tmp_path, mode, reason):
    repo = seeded(tmp_path)
    log = run_workflow(repo, mode)
    assert "::warning::could not add all missing metrics rows" in log
    assert reason in log
    assert repo.prs() == [1, 7]


def test_a_token_export_pushed_mid_run_survives_the_retry(tmp_path):
    repo = seeded(tmp_path)
    other = repo.clone("export")
    git(other, "checkout", "-q", "agent-data")
    newer = TOKENS + json.dumps({"role": "tester", "pr": 7, "cost_usd": 2.0}) + "\n"
    (other / "tokens.jsonl").write_text(newer)
    git(other, "add", "-A")
    git(other, "-c", "user.name=t", "-c", "user.email=t@t", "commit", "-qm", "export")
    git(other, "push", "-q", "origin", "HEAD:refs/heads/held")
    mark = tmp_path / "raced"
    repo.hook(
        f'[ -e "{mark}" ] && exit 0\ntouch "{mark}"\n'
        "unset GIT_QUARANTINE_PATH\n"
        "git update-ref refs/heads/agent-data refs/heads/held\nexit 1"
    )
    done = repo.run_step([row(7)])
    assert done.returncode == 0, done.stderr
    assert repo.prs() == [1, 7]
    assert git(repo.origin, "show", "agent-data:tokens.jsonl") == newer
