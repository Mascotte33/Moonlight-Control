import json
import os
import subprocess
import sys
from pathlib import Path

import pytest
from followup_rest import body_of
from followup_rest import created as created_issues

SCRIPT = Path(__file__).parents[1] / "scripts" / "agents" / "followup-issue.py"
HEAD = "d" * 40
MARKER = f"followup-of: PR #9 head {HEAD}"
REFUSED = "GraphQL: API rate limit already exceeded"

FAKE_GH = """
import json, os, sys
from pathlib import Path

root = Path(os.environ["FAKE_GH_DIR"])
args = sys.argv[1:]
with (root / "calls.jsonl").open("a") as log:
    log.write(json.dumps(args) + "\\n")
data = json.loads((root / "data.json").read_text())
def refuse():
    sys.stderr.write(data["reason"] + "\\n")
    raise SystemExit(1)

if args[0] != "api":
    refuse()
target = args[-1]
if "/issues?" in target:
    if data["list_refused"]:
        refuse()
    size = int(target.split("per_page=")[1].split("&")[0])
    rows = data["issues"]
    pages = [rows[i:i + size] for i in range(0, len(rows), size)] or [[]]
    for page in pages if "--paginate" in args else pages[:1]:
        print(json.dumps(page))
elif target.endswith("/comments"):
    print(json.dumps(data["comments"]))
elif args[1].endswith("/labels"):
    print("[]")
"""


@pytest.fixture
def run(tmp_path):
    if os.name == "nt":
        pytest.skip("the fake gh is a POSIX executable")
    gh = tmp_path / "gh"
    gh.write_text(f"#!{sys.executable}\n{FAKE_GH}", encoding="utf-8")
    gh.chmod(0o755)

    def start(issues, list_refused=False):
        review = f"REVIEW: APPROVE\n<!-- reviewed-sha: {HEAD} -->\nNON-BLOCKING: a.py:1 rename"
        data = {
            "issues": issues,
            "list_refused": list_refused,
            "reason": REFUSED,
            "comments": [
                {
                    "body": review,
                    "user": {"login": "github-actions[bot]"},
                    "created_at": "2026-12-28T10:00:00Z",
                }
            ],
        }
        (tmp_path / "data.json").write_text(json.dumps(data), encoding="utf-8")
        env = {
            **os.environ,
            "PATH": f"{tmp_path}{os.pathsep}{os.environ['PATH']}",
            "FAKE_GH_DIR": str(tmp_path),
        }
        done = subprocess.run(  # noqa: S603 - this interpreter and a repo script
            [sys.executable, str(SCRIPT), "9", HEAD],
            capture_output=True,
            text=True,
            env=env,
            timeout=60,
        )
        log = (tmp_path / "calls.jsonl").read_text(encoding="utf-8")
        calls = [json.loads(line) for line in log.splitlines()]
        return done, created_issues(calls)

    return start


def test_issue_is_created_when_github_refuses_search(run):
    done, created = run([])
    assert done.returncode == 0, done.stderr
    assert len(created) == 1
    assert MARKER in body_of(created[0])


def test_marker_on_the_last_of_many_issues_stops_a_duplicate(run):
    others = [{"body": f"issue {n}"} for n in range(400)]
    done, created = run([*others, {}, {"body": None}, {"body": f"x\n\n<!-- {MARKER} -->"}])
    assert done.returncode == 0, done.stderr
    assert created == []


def test_refused_listing_shows_the_reason_and_creates_nothing(run):
    done, created = run([], list_refused=True)
    assert done.returncode != 0
    assert REFUSED in done.stderr
    assert created == []
