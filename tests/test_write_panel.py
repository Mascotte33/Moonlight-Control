import json
import os
from datetime import datetime
from pathlib import Path

import pytest
from test_panel_board import pwsh
from test_panel_stale import GH_STUB, env, panel_data, run_writer, status

__all__ = ["env"]

COLUMNS = [{"name": "Todo", "items": [{"number": 7, "title": "Queued issue"}]}]
KEPT = "gh api graphql exit code 1, showing the last good board"


REAL_RERUN = json.loads(
    '{"check_suite_id":142877435645,"conclusion":"success",'
    '"head_sha":"9c996177d8a98d7bb6a8228a632b92a13e80253c","name":"CI",'
    '"run_attempt":2,"status":"completed"}'
)


def keep_board(environ, state, board, zone="UTC"):
    state.mkdir(parents=True, exist_ok=True)
    (state / "status.json").write_text(json.dumps({"board": board}))
    environ["TZ"] = zone
    run_writer(environ)
    run_writer(environ)
    return status(state)["board"]


@pwsh
@pytest.mark.parametrize(
    ("zone", "shown"),
    [("UTC", "2026-11-30 09:05"), ("Europe/Warsaw", "2026-11-30 10:05")],
)
def test_kept_board_says_how_old_it_is(env, zone, shown):
    environ, _, state = env
    read_at = "2026-11-30T09:05:00+00:00"
    board = keep_board(environ, state, {"columns": COLUMNS, "error": "", "read_at": read_at}, zone)
    assert board["error"] == f"{KEPT} from {shown}"
    assert datetime.fromisoformat(board["read_at"]) == datetime.fromisoformat(read_at)


@pwsh
def test_kept_board_from_before_read_times_is_still_shown(env):
    environ, _, state = env
    board = keep_board(environ, state, {"columns": COLUMNS, "error": ""})
    assert [c["name"] for c in board["columns"]] == ["Todo"]
    assert board["error"] == KEPT


@pwsh
@pytest.mark.parametrize("read_at", [None, "", "junk", 5, ["x"], {"a": 1}])
def test_kept_board_with_unusable_read_time_is_still_shown(env, read_at):
    environ, _, state = env
    board = keep_board(environ, state, {"columns": COLUMNS, "error": "", "read_at": read_at})
    assert [c["name"] for c in board["columns"]] == ["Todo"]
    assert board["error"] == KEPT


def serve_runs(env, suite, conclusion="failure"):
    environ, stub, state = env
    check = {
        "name": "python",
        "check_suite": {"id": REAL_RERUN["check_suite_id"]},
        "status": "completed",
        "conclusion": conclusion,
        "started_at": "2026-12-28T22:15:00Z",
    }
    (stub / "check_runs.json").write_text(json.dumps([{"check_runs": [check]}]))
    if suite is not None:
        (stub / "workflow_runs.json").write_text(json.dumps([{"workflow_runs": [suite]}]))
    gh = Path(environ["PATH"].split(os.pathsep)[0]) / "gh"
    gh.write_text(GH_STUB.replace("  *)", '  *"/actions/runs?"*) f=workflow_runs;;\n  *)', 1))
    run_writer(environ)
    return panel_data(state)


def rerun_card(env, attempt, run_status, conclusion="failure"):
    suite = {**REAL_RERUN, "status": run_status, "run_attempt": attempt}
    if attempt is None:
        del suite["run_attempt"]
    return serve_runs(env, suite, conclusion)["prs"][0]["ci"]


@pwsh
def test_failed_check_being_rerun_is_running_not_red(env):
    assert rerun_card(env, 2, "in_progress") == "running"


@pwsh
@pytest.mark.parametrize(
    ("attempt", "run_status"), [(2, "completed"), (1, "in_progress"), (None, "in_progress")]
)
def test_failed_check_without_a_live_rerun_stays_red(env, attempt, run_status):
    assert rerun_card(env, attempt, run_status) == "red"


@pwsh
def test_timed_out_check_being_rerun_is_running(env):
    assert rerun_card(env, 3, "queued", "timed_out") == "running"


@pwsh
def test_failed_workflow_run_read_marks_the_panel_stale(env):
    environ, _, state = env
    run_writer(environ)
    data = serve_runs(env, None)
    assert "actions/runs" in data["stale"]["reason"]
    assert data["prs"][0]["ci"] == "green"
