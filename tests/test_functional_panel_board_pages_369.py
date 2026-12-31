import json
import re
import shutil
import stat
import subprocess

import pytest
from test_panel_board import AGENTS, board_from, pwsh
from test_panel_stale import env, run_writer, status

__all__ = ["env"]


def page(numbers, more, cursor="c"):
    nodes = [
        {
            "status": {"name": "Todo"},
            "content": {
                "number": n,
                "title": f"Zażółć {n}",
                "url": "https://x",
                "labels": {"nodes": []},
            },
        }
        for n in numbers
    ]
    return {
        "data": {
            "node": {
                "field": {"options": [{"name": "Todo"}, {"name": "Done"}]},
                "items": {"pageInfo": {"hasNextPage": more, "endCursor": cursor}, "nodes": nodes},
            }
        }
    }


def serve_board(environ, stub, payload):
    bin_dir = environ["PATH"].split(":")[0]
    gh = f"{bin_dir}/gh"
    with open(gh) as f:
        body = f.read()
    body = body.replace(
        'if [ "$1" = "api" ] && [ "$2" = "graphql" ]; then exit 1; fi',
        'if [ "$1" = "api" ] && [ "$2" = "graphql" ]; then\n'
        '  [ -f "$STUB_DIR/board.json" ] || exit 1; cat "$STUB_DIR/board.json"; exit 0\nfi',
    )
    with open(gh, "w") as f:
        f.write(body)
    (stub / "board.json").write_text(json.dumps(payload))


def numbers(board):
    return [i["number"] for c in board["columns"] for i in c["items"]]


@pwsh
def test_get_board_asks_for_every_page_and_merges_131_items(tmp_path):
    pages = [page(range(1, 101), True), page(range(101, 132), False)]
    (tmp_path / "pages.json").write_text(json.dumps(pages))
    gh = tmp_path / "gh"
    gh.write_text(
        f'#!/bin/bash\nprintf "%s\\n" "$@" > {tmp_path}/args\ncat {tmp_path}/pages.json\n'
    )
    gh.chmod(gh.stat().st_mode | stat.S_IEXEC)
    script = (
        f"$env:PATH = '{tmp_path}:' + $env:PATH; & '{AGENTS / 'get-board.ps1'}'"
        " | ConvertTo-Json -Depth 6 -Compress"
    )
    out = subprocess.run(  # noqa: S603 - fixed argv
        [shutil.which("pwsh"), "-NoProfile", "-Command", script],
        capture_output=True,
        text=True,
        check=True,
        timeout=60,
    )
    board = json.loads(out.stdout)
    assert numbers(board) == list(range(1, 132))
    assert board["error"] == ""
    args = (tmp_path / "args").read_text()
    assert "--paginate" in args and "--slurp" in args
    assert "$endCursor: String" in args and "after: $endCursor" in args
    assert "hasNextPage endCursor" in args


@pwsh
@pytest.mark.parametrize("bad", [{"data": {"node": None}}, "junk", {}])
def test_malformed_later_page_keeps_the_other_rows(bad):
    board = board_from([page([1, 2], True), bad])
    assert numbers(board) == [1, 2]


@pwsh
def test_board_outage_and_recovery(env):
    environ, stub, state = env
    serve_board(environ, stub, [page([1], True), page([7], False)])
    run_writer(environ)
    good = status(state)["board"]
    assert numbers(good) == [1, 7] and good["error"] == ""
    assert len(good["columns"][0]["items"][1]["agents"]) == 2

    (stub / "board.json").unlink()
    (stub / "pulls_open.json").write_text("[[]]")
    for _ in range(3):
        run_writer(environ)
    kept = status(state)["board"]
    assert numbers(kept) == [1, 7]
    assert kept["columns"][0]["items"][0]["title"] == "Zażółć 1"
    assert kept["columns"][0]["items"][1]["agents"] == []
    assert re.fullmatch(
        r"gh api graphql exit code 1, showing the last good board from \d{4}-\d\d-\d\d \d\d:\d\d",
        kept["error"],
    )

    (stub / "board.json").write_text(json.dumps([page([9], False)]))
    run_writer(environ)
    fresh = status(state)["board"]
    assert numbers(fresh) == [9] and fresh["error"] == ""


@pwsh
@pytest.mark.parametrize("earlier", [None, "{not json", "{}", '{"board":null}', "[1]"])
def test_failed_board_read_without_a_usable_earlier_board(env, earlier):
    environ, _, state = env
    if earlier is not None:
        state.mkdir(parents=True)
        (state / "status.json").write_text(earlier)
    run_writer(environ)
    board = status(state)["board"]
    assert board["columns"] == []
    assert board["error"] == "gh api graphql exit code 1"
