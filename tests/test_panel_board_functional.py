import json
import os
import shutil
import subprocess

import pytest
from test_panel_board import AGENTS, board_from, pwsh

NODE = shutil.which("node")

STUB = (
    "const mk = (tag) => ({ tag, children: [], append(...c) { this.children.push(...c); },"
    " replaceChildren() { this.children = []; }, setAttribute() {},"
    " style: { setProperty() {} } });\n"
    "const el = (tag, cls, text) => { const e = mk(tag); e.textContent = text; return e; };\n"
    'const nodes = { "bd-error": mk("p"), "bd-cols": mk("div") };\n'
    "globalThis.document = { getElementById: (id) => nodes[id], createTextNode: (t) => t };\n"
)


def project(options, nodes):
    return {"data": {"node": {"field": {"options": options}, "items": {"nodes": nodes}}}}


def item(status, number, url="https://github.com/o/r/issues/1", labels=()):
    return {
        "status": {"name": status} if status else None,
        "content": {
            "number": number,
            "title": f"t{number}",
            "url": url,
            "labels": {"nodes": [{"name": n} for n in labels]},
        },
    }


@pwsh
def test_single_item_and_single_option_stay_arrays():
    board = board_from(project([{"name": "Todo"}], [item("Todo", 1, labels=["a"])]))
    assert isinstance(board["columns"], list) and len(board["columns"]) == 1
    col = board["columns"][0]
    assert isinstance(col["items"], list) and col["items"][0]["labels"] == ["a"]


@pwsh
def test_no_status_and_unknown_status_get_columns_and_drafts_are_skipped():
    payload = project(
        [{"name": "Todo"}],
        [item(None, 1), item("Archived", 2), {"status": {"name": "Todo"}, "content": None}],
    )
    board = board_from(payload)
    assert [c["name"] for c in board["columns"]] == ["Todo", "No Status", "Archived"]
    assert board["columns"][0]["items"] == []


@pwsh
def test_empty_board_has_no_error():
    board = board_from(project([], []))
    assert board["columns"] == [] and board["error"] == ""


@pwsh
def test_get_board_with_failing_gh_returns_error_snapshot(tmp_path):
    fake = tmp_path / "gh"
    fake.write_text("#!/bin/sh\nexit 1\n")
    fake.chmod(0o755)
    script = (
        f"$env:PATH = '{tmp_path}{os.pathsep}' + $env:PATH; "
        f"& '{AGENTS / 'get-board.ps1'}' | ConvertTo-Json -Depth 6 -Compress"
    )
    out = subprocess.run(  # noqa: S603 - fixed argv
        [shutil.which("pwsh"), "-NoProfile", "-Command", script],
        capture_output=True,
        text=True,
        timeout=60,
    )
    data = json.loads(out.stdout)
    assert not data["columns"]
    assert data["error"]


@pytest.mark.skipif(NODE is None, reason="node not installed")
def test_render_board_only_links_https_and_tolerates_bad_shapes():
    html = (AGENTS / "panel.html").read_text()
    start = html.index("function renderBoard")
    end = html.index("const TABS")
    script = (
        STUB
        + html[start:end]
        + 'renderBoard({ columns: [{ name: "T", items: [{ number: 1, title: "x",'
        ' url: "javascript:alert(1)", labels: null }, { number: 2, title: "y" }] },'
        ' { name: "U", items: null }] });\n'
        'const links = nodes["bd-cols"].children[0].children.slice(1)'
        ".map(c => c.children[0].href);\n"
        'renderBoard({ columns: "nope", error: "<img src=x>" });\n'
        'console.log(JSON.stringify({ links, err: nodes["bd-error"].textContent }));\n'
    )
    res = subprocess.run(  # noqa: S603
        [NODE, "-e", script], capture_output=True, text=True, timeout=60
    )
    assert res.returncode == 0, res.stderr
    out = json.loads(res.stdout)
    assert out["links"] == [None, None]
    assert out["err"] == "Board unavailable: <img src=x>"


@pytest.mark.skipif(NODE is None, reason="node not installed")
def test_render_board_shows_chip_for_single_string_label():
    html = (AGENTS / "panel.html").read_text()
    start = html.index("function renderBoard")
    end = html.index("const TABS")
    script = (
        STUB
        + html[start:end]
        + 'renderBoard({ columns: [{ name: "T", items: [{ number: 1, title: "x",'
        ' url: "https://u", labels: "agent-ready" }] }] });\n'
        'const card = nodes["bd-cols"].children[0].children[1];\n'
        "console.log(JSON.stringify(card.children[2].children"
        ".filter((c) => c.textContent).map((c) => c.textContent)));\n"
    )
    res = subprocess.run(  # noqa: S603
        [NODE, "-e", script], capture_output=True, text=True, timeout=60
    )
    assert res.returncode == 0, res.stderr
    assert json.loads(res.stdout) == ["agent-ready"]


@pwsh
def test_more_than_one_page_sets_truncation_error_and_keeps_columns():
    payload = project([{"name": "Todo"}], [item("Todo", 1)])
    payload["data"]["node"]["items"]["pageInfo"] = {"hasNextPage": True}
    board = board_from(payload)
    assert board["error"] == "board is incomplete, more pages exist"
    assert board["columns"]


@pwsh
def test_status_snapshot_board_fallback_is_board_not_loaded():
    source = (AGENTS / "status-snapshot.ps1").read_text()
    line = next(x for x in source.splitlines() if x.strip().startswith("board      ="))
    expr = line.split("=", 1)[1].strip()
    script = f"$Board = $null; {expr} | ConvertTo-Json -Depth 4 -Compress"
    out = subprocess.run(  # noqa: S603 - fixed argv
        [shutil.which("pwsh"), "-NoProfile", "-Command", script],
        capture_output=True,
        text=True,
        timeout=60,
        check=True,
    )
    data = json.loads(out.stdout)
    assert data["error"] == "Board not loaded" and not data["columns"]


@pwsh
def test_get_board_query_has_no_double_quotes_for_windows_powershell(tmp_path):
    log = tmp_path / "argv"
    fake = tmp_path / "gh"
    fake.write_text(
        f'#!/bin/sh\nfor a in "$@"; do printf "%s\n" "$a"; done > "{log}"\n'
        'echo \'{"data":{"node":{"field":{"options":[]},"items":{"nodes":[]}}}}\'\n'
    )
    fake.chmod(0o755)
    script = (
        f"$env:PATH = '{tmp_path}{os.pathsep}' + $env:PATH; "
        f"& '{AGENTS / 'get-board.ps1'}' | ConvertTo-Json -Depth 6 -Compress"
    )
    out = subprocess.run(  # noqa: S603 - fixed argv
        [shutil.which("pwsh"), "-NoProfile", "-Command", script],
        capture_output=True,
        text=True,
        timeout=60,
    )
    assert json.loads(out.stdout)["error"] == ""
    args = log.read_text().splitlines()
    query = next(a for a in args if a.startswith("query="))
    assert '"' not in query
    assert "id=PVT_kwHOBhKdj84BtT28" in args and "status=Status" in args
    assert "--paginate" in args and "--slurp" in args
    assert "after: $endCursor" in query
    assert "pageInfo { hasNextPage endCursor }" in query


@pytest.mark.skipif(NODE is None, reason="node not installed")
@pytest.mark.parametrize(
    ("board", "text"),
    [
        (
            '{ columns: [{ name: "T", items: [] }], error: "boom" }',
            "Board not refreshed: boom",
        ),
        ('{ columns: [], error: "boom" }', "Board unavailable: boom"),
        ('{ columns: [{ name: "T", items: [] }], error: "" }', ""),
    ],
)
def test_board_error_prefix_depends_on_a_visible_board(board, text):
    html = (AGENTS / "panel.html").read_text()
    start = html.index("function renderBoard")
    end = html.index("const TABS")
    script = (
        STUB
        + html[start:end]
        + f"renderBoard({board});\n"
        + 'console.log(JSON.stringify(nodes["bd-error"].textContent));\n'
    )
    res = subprocess.run(  # noqa: S603
        [NODE, "-e", script], capture_output=True, text=True, timeout=60
    )
    assert res.returncode == 0, res.stderr
    assert json.loads(res.stdout) == text
