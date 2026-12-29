import json
import os
import subprocess
import sys
from pathlib import Path

import pytest

AGENTS = Path(__file__).parents[1] / "scripts" / "agents"
SCRIPT = AGENTS / "followup-issue.py"
HEAD = "a" * 40
NEWER = "b" * 40
ROLE = "infra/ansible/roles/base/tasks/main.yml:2 the handler is unused"
CODE = "scripts/agents/postman.ps1:51 the log is never rotated"
REVIEW_409 = """Review of the whole PR diff.

**BLOCKING**

None

**NON-BLOCKING**

1. `scripts/agents/followup-issue.py:115`: `fits_one_issue` does not separate findings that name a `.claude/` file. `claude-scope.ps1` then refuses the whole issue.
2. `tests/test_followup_issue.py:303`: the rerun after a partly failed split only asserts `!= []`.
3. `scripts/agents/followup-issue.py:89`: the file now also holds path extraction (lines 89-130).

REVIEW: APPROVE"""  # noqa: E501

FAKE_GH = """
import json, os, sys
from pathlib import Path

root = Path(os.environ["FAKE_GH_DIR"])
args = sys.argv[1:]
data = json.loads((root / "data.json").read_text())

def refuse():
    sys.stderr.write("gh: API rate limit exceeded (HTTP 403)\\n")
    raise SystemExit(1)

if args[0] != "api":
    refuse()
fields = [args[i + 1].split("=", 1) for i, a in enumerate(args) if a == "-f"]
target = args[1] if fields else args[-1]
if fields:
    kind = "create"
elif "/issues?" in target:
    kind = "list"
else:
    kind = target.rsplit("/", 1)[1]
if kind == data["refuse"]:
    if kind != "create" or data["creates_left"] == 0:
        refuse()
    data["creates_left"] -= 1
if kind == "create":
    data["issues"].append({
        "title": dict((k, v) for k, v in fields if k == "title")["title"],
        "body": dict((k, v) for k, v in fields if k == "body")["body"],
        "labels": [v for k, v in fields if k == "labels[]"],
    })
elif kind == "list":
    print(json.dumps(data["issues"]))
elif kind == "comments":
    print(json.dumps(data["comments"]))
else:
    print("[]")
(root / "data.json").write_text(json.dumps(data))
"""


def review(head, text):
    return {
        "body": f"{text}\n<!-- reviewed-sha: {head} -->",
        "user": {"login": "claude[bot]"},
        "created_at": "2026-12-29T09:24:52Z",
    }


def findings(*items):
    return "REVIEW: APPROVE\n\nNON-BLOCKING\n" + "\n".join(f"- {i}" for i in items)


@pytest.fixture
def repo(tmp_path):
    if os.name == "nt":
        pytest.skip("the fake gh is a POSIX executable")
    gh = tmp_path / "gh"
    gh.write_text(f"#!{sys.executable}\n{FAKE_GH}", encoding="utf-8")
    gh.chmod(0o755)
    store = tmp_path / "data.json"
    env = {
        **os.environ,
        "PATH": f"{tmp_path}{os.pathsep}{os.environ['PATH']}",
        "FAKE_GH_DIR": str(tmp_path),
    }

    class Repo:
        def __init__(self):
            self.save({"issues": [], "comments": [], "refuse": None, "creates_left": 0})

        def load(self):
            return json.loads(store.read_text())

        def save(self, data):
            store.write_text(json.dumps(data))

        def set(self, **changes):
            self.save({**self.load(), **changes})

        def run(self, head=HEAD):
            return subprocess.run(  # noqa: S603 - this interpreter and a repo script
                [sys.executable, str(SCRIPT), "409", head],
                capture_output=True,
                text=True,
                env=env,
                timeout=60,
            )

    return Repo()


def refused_by(script, body):
    return subprocess.run(  # noqa: S603 - fixed pwsh argv and a repo script
        ["pwsh", "-NoProfile", "-File", str(AGENTS / script), "-Body", body],  # noqa: S607
        capture_output=True,
        text=True,
        check=True,
        timeout=60,
    ).stdout.strip()


@pytest.mark.parametrize("call", ["comments", "list", "labels", "create"])
def test_each_refused_call_fails_with_the_gh_line_and_files_nothing(repo, call):
    repo.set(comments=[review(HEAD, findings(CODE))], refuse=call)
    done = repo.run()
    assert done.returncode != 0
    assert "gh: API rate limit exceeded (HTTP 403)" in done.stderr
    assert repo.load()["issues"] == []


def test_retry_after_a_split_fails_midway_files_only_the_rest(repo):
    repo.set(comments=[review(HEAD, findings(CODE, ROLE))], refuse="create", creates_left=1)
    assert repo.run().returncode != 0
    assert len(repo.load()["issues"]) == 1
    repo.set(refuse=None)
    assert repo.run().returncode == 0
    first, second = repo.load()["issues"]
    assert f"- {CODE}" in first["body"]
    assert f"- {ROLE}" not in first["body"]
    assert f"- {ROLE}" in second["body"]
    assert f"- {CODE}" not in second["body"]
    assert repo.run().returncode == 0
    assert len(repo.load()["issues"]) == 2


def test_newer_head_files_only_new_findings_even_after_a_crlf_edit(repo):
    repo.set(comments=[review(HEAD, findings(CODE))])
    assert repo.run().returncode == 0
    [issue] = repo.load()["issues"]
    edited = {**issue, "state": "closed", "body": issue["body"].replace("\n", "\r\n")}
    repo.set(issues=[edited], comments=[review(NEWER, findings(CODE))])
    assert repo.run(NEWER).returncode == 0
    assert len(repo.load()["issues"]) == 1
    repo.set(comments=[review(NEWER, findings(CODE, "the wording is unclear"))])
    assert repo.run(NEWER).returncode == 0
    newest = repo.load()["issues"][-1]["body"]
    assert "- [ ] Fixed: the wording is unclear" in newest
    assert CODE not in newest


def test_issue_filed_before_this_change_is_not_filed_again(repo):
    old = f"Intro\n\n- {CODE}\n\n<!-- followup-of: PR #409 head {HEAD} -->"
    repo.set(issues=[{"body": old}], comments=[review(NEWER, findings(CODE))])
    assert repo.run(NEWER).returncode == 0
    assert len(repo.load()["issues"]) == 1


def test_real_review_comment_of_this_pr_gives_a_queueable_issue(repo):
    repo.set(comments=[review(HEAD, REVIEW_409)])
    done = repo.run()
    assert done.returncode == 0, done.stderr
    [issue] = repo.load()["issues"]
    assert issue["labels"] == ["agent-ready"]
    body = issue["body"]
    assert body.count("- [ ] Fixed: ") == 3
    assert body.split("## Files\n")[1].split("\n\n")[0].splitlines() == [
        "- scripts/agents/followup-issue.py",
        "- tests/test_followup_issue.py",
    ]
    assert refused_by("claude-scope.ps1", body) == "False"
    assert refused_by("oversize-scope.ps1", body) == ""
