import json
import os
import subprocess
from datetime import datetime
from pathlib import Path
from zoneinfo import ZoneInfo

import pytest
from test_panel_board import GRAPHQL, pwsh
from test_panel_board_functional import AGENTS, NODE, STUB
from test_panel_stale import GH_STUB, env, panel_data, run_writer, status

__all__ = ["env"]

GRAPHQL_FAILS = 'if [ "$1" = "api" ] && [ "$2" = "graphql" ]; then exit 1; fi'
GRAPHQL_FROM_FILE = (
    'if [ "$1" = "api" ] && [ "$2" = "graphql" ]; then '
    'cat "$STUB_DIR/board.json" 2>/dev/null; exit $?; fi'
)


def use_gh(environ, body):
    (Path(environ["PATH"].split(os.pathsep)[0]) / "gh").write_text(body)


def render_error(board):
    html = (AGENTS / "panel.html").read_text()
    source = html[html.index("function renderBoard") : html.index("const TABS")]
    script = (
        STUB
        + source
        + f"renderBoard({json.dumps(board)});\n"
        + 'console.log(JSON.stringify(nodes["bd-error"].textContent));\n'
    )
    res = subprocess.run(  # noqa: S603
        [NODE, "-e", script], capture_output=True, text=True, timeout=60
    )
    assert res.returncode == 0, res.stderr
    return json.loads(res.stdout)


@pwsh
@pytest.mark.skipif(NODE is None, reason="node not installed")
@pytest.mark.parametrize("zone", ["UTC", "Europe/Warsaw"])
def test_real_good_read_then_outage_shows_the_age_of_that_read(env, zone):
    environ, stub, state = env
    environ["TZ"] = zone
    use_gh(environ, GH_STUB.replace(GRAPHQL_FAILS, GRAPHQL_FROM_FILE))
    (stub / "board.json").write_text(json.dumps([GRAPHQL]))
    run_writer(environ)
    good = status(state)["board"]
    assert good["error"] == ""
    assert render_error(good) == ""
    read_at = datetime.fromisoformat(good["read_at"])

    (stub / "board.json").unlink()
    shown = read_at.astimezone(ZoneInfo(zone)).strftime("%Y-%m-%d %H:%M")
    expected = f"gh api graphql exit code 1, showing the last good board from {shown}"
    for _ in range(3):
        run_writer(environ)
        kept = status(state)["board"]
        assert datetime.fromisoformat(kept["read_at"]) == read_at
        assert kept["error"] == expected
        assert render_error(kept) == f"Board not refreshed: {expected}"


@pwsh
@pytest.mark.skipif(NODE is None, reason="node not installed")
def test_outage_with_no_earlier_board_says_unavailable(env):
    environ, _, state = env
    run_writer(environ)
    board = status(state)["board"]
    assert board["columns"] == [] and board["read_at"] is None
    assert render_error(board) == "Board unavailable: gh api graphql exit code 1"


@pwsh
@pytest.mark.skipif(NODE is None, reason="node not installed")
def test_board_cut_short_by_paging_says_so_in_the_panel(env):
    environ, stub, state = env
    use_gh(environ, GH_STUB.replace(GRAPHQL_FAILS, GRAPHQL_FROM_FILE))
    page = json.loads(json.dumps(GRAPHQL))
    page["data"]["node"]["items"]["pageInfo"] = {"hasNextPage": True, "endCursor": "c"}
    (stub / "board.json").write_text(json.dumps([page]))
    run_writer(environ)
    board = status(state)["board"]
    assert board["columns"] and board["read_at"]
    assert render_error(board) == "Board shown in part: board is incomplete, more pages exist"


def suite(number, attempt, run_status, **drop):
    row = {
        "check_suite_id": number,
        "name": f"W{number}",
        "run_attempt": attempt,
        "status": run_status,
    }
    return {k: v for k, v in row.items() if k not in drop}


def card_ci(env, suites, builder=False):
    environ, stub, state = env
    checks = [
        {
            "name": f"job{s}",
            "check_suite": {"id": s},
            "status": "completed",
            "conclusion": "failure",
            "started_at": "2026-12-28T22:15:00Z",
        }
        for s in (1, 2)
    ]
    (stub / "check_runs.json").write_text(json.dumps([{"check_runs": checks}]))
    (stub / "workflow_runs.json").write_text(json.dumps([{"workflow_runs": suites}]))
    if builder:
        issues = json.loads((stub / "issues_open.json").read_text())
        issues[0][0]["labels"] = [{"name": "in-progress"}]
        (stub / "issues_open.json").write_text(json.dumps(issues))
    use_gh(environ, GH_STUB.replace("  *)", '  *"/actions/runs?"*) f=workflow_runs;;\n  *)', 1))
    run_writer(environ)
    data = panel_data(state)
    assert "stale" not in data
    return data["builders"][0]["pr"]["ci"] if builder else data["prs"][0]["ci"]


@pwsh
@pytest.mark.parametrize("builder", [False, True])
def test_every_failed_suite_being_rerun_shows_running(env, builder):
    suites = [suite(1, 2, "in_progress"), suite(2, 2, "queued")]
    assert card_ci(env, suites, builder) == "running"


@pwsh
def test_one_failed_suite_not_being_rerun_keeps_the_card_red(env):
    assert card_ci(env, [suite(1, 2, "in_progress"), suite(2, 2, "completed")]) == "red"


@pwsh
@pytest.mark.parametrize("key", ["check_suite_id", "name", "run_attempt", "status"])
def test_workflow_run_row_missing_a_key_still_writes_the_panel(env, key):
    suites = [suite(1, 2, "in_progress"), suite(2, 2, "in_progress", **{key: True})]
    expected = "red" if key in ("check_suite_id", "run_attempt") else "running"
    assert card_ci(env, suites) == expected
