import json
import os
import shutil
import stat
import subprocess
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parent.parent
AGENTS = ROOT / "scripts" / "agents"

pwsh = pytest.mark.skipif(shutil.which("pwsh") is None, reason="pwsh not installed")

GH_STUB = """#!/bin/bash
echo "$@" >> "$STUB_DIR/calls.log"
if [ "$1" = "api" ] && [ "$2" = "graphql" ]; then exit 1; fi
if [ -f "$STUB_DIR/fail" ]; then echo "API rate limit exceeded" >&2; exit 1; fi
for a in "$@"; do last="$a"; done
case "$last" in
  *"/issues?state=open"*) f=issues_open;;
  *"/issues?state=all"*) f=issues_all;;
  *"/pulls?state=open"*) f=pulls_open;;
  *"/pulls?state=closed"*) f=pulls_closed;;
  *"/check-runs"*) f=check_runs;;
  *"/pulls/"*) f=pull_detail;;
  *"/comments") f=comments;;
  *"/milestones"*) f=milestones;;
  *) exit 1;;
esac
cat "$STUB_DIR/$f.json"
"""

FIXTURES = {
    "issues_open": [
        [
            {
                "number": 7,
                "title": "Queued issue",
                "labels": [{"name": "agent-ready"}],
                "html_url": "https://x/issues/7",
            },
            {
                "number": 8,
                "title": "A PR",
                "labels": [],
                "html_url": "https://x/pull/8",
                "pull_request": {},
            },
        ]
    ],
    "issues_all": [
        [
            {
                "number": 7,
                "title": "Queued issue",
                "state": "open",
                "milestone": {"title": "Phase 1"},
                "html_url": "https://x/issues/7",
            }
        ]
    ],
    "pulls_open": [
        [
            {
                "number": 8,
                "title": "A PR",
                "draft": True,
                "head": {"ref": "claude/issue-7", "sha": "abc"},
                "updated_at": "2026-11-30T10:00:00Z",
                "labels": [],
                "html_url": "https://x/pull/8",
            }
        ]
    ],
    "pull_detail": [{"number": 8, "mergeable": True}],
    "check_runs": [{"check_runs": [{"status": "completed", "conclusion": "success"}]}],
    "comments": [[]],
    "pulls_closed": [
        [
            {
                "number": 5,
                "title": "Merged one",
                "merged_at": "2026-11-29T10:00:00Z",
                "html_url": "https://x/pull/5",
            },
            {
                "number": 6,
                "title": "Closed only",
                "merged_at": None,
                "html_url": "https://x/pull/6",
            },
        ]
    ],
    "milestones": [[{"title": "Phase 1", "open_issues": 1, "closed_issues": 2}]],
}


@pytest.fixture
def env(tmp_path):
    stub = tmp_path / "stub"
    bin_dir = tmp_path / "bin"
    local = tmp_path / "local"
    for d in (stub, bin_dir, local):
        d.mkdir()
    for name, payload in FIXTURES.items():
        (stub / f"{name}.json").write_text(json.dumps(payload))
    for name, body in (("gh", GH_STUB), ("wsl.exe", "#!/bin/bash\nexit 1\n")):
        path = bin_dir / name
        path.write_text(body)
        path.chmod(path.stat().st_mode | stat.S_IEXEC)
    environ = dict(os.environ)
    environ.update(
        PATH=f"{bin_dir}{os.pathsep}{environ['PATH']}",
        STUB_DIR=str(stub),
        LOCALAPPDATA=str(local),
    )
    return environ, stub, local / "moonlight-control"


def run_writer(environ):
    subprocess.run(  # noqa: S603 - fixed argv
        [shutil.which("pwsh"), "-NoProfile", "-File", str(AGENTS / "write-panel.ps1")],
        env=environ,
        capture_output=True,
        text=True,
        timeout=120,
        check=True,
    )


def panel_data(state):
    text = (state / "panel-data.js").read_text()
    return json.loads(text[text.index("(") + 1 : text.rindex(")")])


def status(state):
    return json.loads((state / "status.json").read_text())


@pwsh
def test_rest_reads_produce_same_fields(env):
    environ, stub, state = env
    run_writer(environ)
    data = panel_data(state)
    assert "stale" not in data
    assert [q["number"] for q in data["queue"]] == [7]
    assert data["queue"][0]["url"] == "https://x/issues/7"
    assert [d["number"] for d in data["done"]] == [5]
    assert data["done"][0]["mergedAt"].startswith("2026-11-29")
    card = data["prs"][0]
    assert card["number"] == 8 and card["draft"] is True and card["ci"] == "green"
    assert card["tester"] == "pending" and card["reviewer"] == "pending"
    assert data["phase"] == {"title": "Phase 1", "done": 2, "total": 3}
    assert "stale" not in status(state)
    calls = (stub / "calls.log").read_text()
    assert "issue list" not in calls and "pr list" not in calls
    assert "gh pr" not in calls


@pwsh
def test_failing_read_keeps_previous_files_and_sets_stale(env):
    environ, stub, state = env
    run_writer(environ)
    good_data = panel_data(state)
    good_status = status(state)
    (stub / "fail").write_text("")
    run_writer(environ)
    data = panel_data(state)
    stale = data.pop("stale")
    assert data == good_data
    assert (
        "exit code 1: API rate limit exceeded" in stale["reason"]
        and stale["since"] == good_data["updated"]
    )
    kept = status(state)
    assert kept.pop("stale")["reason"] == stale["reason"]
    assert kept == good_status
    assert [q["number"] for q in data["queue"]] == [7]


@pwsh
def test_failure_with_no_previous_files_writes_nothing_empty(env):
    environ, stub, state = env
    (stub / "fail").write_text("")
    run_writer(environ)
    assert not (state / "panel-data.js").exists()
    assert not (state / "status.json").exists()


@pwsh
def test_following_good_run_clears_stale(env):
    environ, stub, state = env
    run_writer(environ)
    (stub / "fail").write_text("")
    run_writer(environ)
    assert "stale" in panel_data(state)
    (stub / "fail").unlink()
    run_writer(environ)
    assert "stale" not in panel_data(state)
    assert "stale" not in status(state)


def test_panel_html_shows_stale_banner():
    html = (AGENTS / "panel.html").read_text()
    assert 'id="stale-banner"' in html
    assert "GitHub unreachable: " in html
    assert "renderStale(snapshot && snapshot.stale)" in html


def test_writer_has_no_graphql_list_reads():
    text = (AGENTS / "write-panel.ps1").read_text()
    assert "gh issue list" not in text and "gh pr list" not in text


@pwsh
def test_repeated_failures_keep_single_stale_key_and_original_since(env):
    environ, stub, state = env
    run_writer(environ)
    since = panel_data(state)["updated"]
    (stub / "fail").write_text("")
    for _ in range(3):
        run_writer(environ)
    for text in ((state / "panel-data.js").read_text(), (state / "status.json").read_text()):
        assert text.count('"stale":') == 1
    assert panel_data(state)["stale"]["since"] == since
    assert status(state)["stale"]["since"] == since
    assert not list(state.glob("*.tmp"))


@pwsh
def test_failed_board_read_keeps_the_last_good_board(env):
    environ, _, state = env
    run_writer(environ)
    saved = status(state)
    columns = [{"name": "Todo", "items": [{"number": 7, "title": "Queued issue"}]}]
    saved["board"] = {"columns": columns, "error": ""}
    (state / "status.json").write_text(json.dumps(saved))
    for _ in range(2):
        run_writer(environ)
    board = status(state)["board"]
    assert [(c["name"], [i["number"] for i in c["items"]]) for c in board["columns"]] == [
        ("Todo", [7])
    ]
    assert len(board["columns"][0]["items"][0]["agents"]) == 2
    assert board["error"].count("showing the last good board") == 1


@pwsh
def test_replaced_cancelled_run_does_not_turn_the_panel_card_red(env):
    environ, stub, state = env
    runs = [
        {
            "name": "feature-docs",
            "check_suite": {"id": suite},
            "status": "completed",
            "conclusion": conclusion,
            "started_at": f"2026-12-28T22:15:{second}Z",
        }
        for suite, conclusion, second in ((1, "cancelled", 26), (2, "success", 30))
    ]
    (stub / "check_runs.json").write_text(json.dumps([{"check_runs": runs}]))
    suites = [{"name": "Feature docs", "check_suite_id": suite} for suite in (1, 2)]
    (stub / "workflow_runs.json").write_text(json.dumps([{"workflow_runs": suites}]))
    gh = Path(environ["PATH"].split(os.pathsep)[0]) / "gh"
    gh.write_text(GH_STUB.replace("  *)", '  *"/actions/runs?"*) f=workflow_runs;;\n  *)', 1))
    run_writer(environ)
    assert panel_data(state)["prs"][0]["ci"] == "green"
