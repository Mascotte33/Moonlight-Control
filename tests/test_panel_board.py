import json
import shutil
import subprocess
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parent.parent
AGENTS = ROOT / "scripts" / "agents"

pwsh = pytest.mark.skipif(shutil.which("pwsh") is None, reason="pwsh not installed")

GRAPHQL = {
    "data": {
        "node": {
            "field": {"options": [{"name": "Todo"}, {"name": "In Progress"}, {"name": "Done"}]},
            "items": {
                "nodes": [
                    {
                        "status": {"name": "Todo"},
                        "content": {
                            "number": 74,
                            "title": "Panel shows the project board",
                            "url": "https://github.com/o/r/issues/74",
                            "labels": {"nodes": [{"name": "agent-ready"}]},
                        },
                    },
                    {
                        "status": None,
                        "content": {
                            "number": 5,
                            "title": "Loose",
                            "url": "https://x",
                            "labels": {"nodes": []},
                        },
                    },
                    {"status": {"name": "Todo"}, "content": None},
                ]
            },
        }
    }
}


def run_pwsh(script):
    out = subprocess.run(  # noqa: S603 - fixed argv
        [shutil.which("pwsh"), "-NoProfile", "-Command", script],
        capture_output=True,
        text=True,
        check=True,
        timeout=60,
    )
    return json.loads(out.stdout)


def board_from(payload, failure=""):
    path = AGENTS / "board-snapshot.ps1"
    raw = json.dumps(payload).replace("'", "''")
    return run_pwsh(
        f"& '{path}' -Json '{raw}' -Failure '{failure}' | ConvertTo-Json -Depth 6 -Compress"
    )


@pwsh
def test_board_keeps_empty_columns_and_cards():
    board = board_from(GRAPHQL)
    assert [c["name"] for c in board["columns"]] == ["Todo", "In Progress", "Done", "No Status"]
    by_name = {c["name"]: c["items"] for c in board["columns"]}
    assert not by_name["In Progress"] and not by_name["Done"]
    card = by_name["Todo"][0]
    assert card["number"] == 74 and card["url"].endswith("/74")
    assert card["labels"] == ["agent-ready"]
    assert board["error"] == ""


@pwsh
def test_board_failure_gives_empty_columns_and_short_error():
    board = board_from({}, failure="gh api graphql exit code 1")
    assert not board["columns"]
    assert board["error"] == "gh api graphql exit code 1"


@pwsh
def test_board_garbage_json_gives_error_not_crash():
    path = AGENTS / "board-snapshot.ps1"
    board = run_pwsh(f"& '{path}' -Json 'not json' | ConvertTo-Json -Depth 6 -Compress")
    assert board["error"]
    assert not board["columns"]


@pwsh
def test_board_missing_project_reports_error():
    assert board_from({"data": {"node": None}})["error"] == "project not found"


def test_write_panel_feeds_board_to_snapshot():
    assert "-Board $board" in (AGENTS / "write-panel.ps1").read_text()
    assert "$Board" in (AGENTS / "status-snapshot.ps1").read_text()


def test_panel_has_board_tab_markup():
    html = (AGENTS / "panel.html").read_text()
    assert 'id="tab-btn-board"' in html and 'id="view-board"' in html
    assert "renderBoard(snapshot && snapshot.board)" in html
    assert '"Empty"' in html and "Board unavailable: " in html


@pytest.mark.skipif(shutil.which("node") is None, reason="node not installed")
def test_render_board_runs_on_stub_dom():
    html = (AGENTS / "panel.html").read_text()
    start = html.index("function renderBoard")
    end = html.index("const TABS")
    script = (
        "const mk = (tag) => ({ tag, children: [], append(...c) { this.children.push(...c); },"
        " replaceChildren() { this.children = []; }, setAttribute() {},"
        " style: { setProperty() {} } });\n"
        "const ROLES = [];\n"
        "const el = (tag, cls, text) => { const e = mk(tag); e.textContent = text; return e; };\n"
        'const nodes = { "bd-error": mk("p"), "bd-cols": mk("div") };\n'
        "globalThis.document = { getElementById: (id) => nodes[id], createTextNode: (t) => t };\n"
        + html[start:end]
        + 'const todo = [{ number: 1, title: "A", url: "https://u", labels: ["x"] }];\n'
        'renderBoard({ columns: [{ name: "Todo", items: todo },'
        ' { name: "Done", items: [] }], error: "" });\n'
        'const cols = nodes["bd-cols"].children;\n'
        "const isEmpty = (c) => c.textContent === 'Empty';\n"
        "const out = { n: cols.length, empty: cols[1].children.some(isEmpty),"
        ' err: nodes["bd-error"].textContent };\n'
        'renderBoard({ columns: [], error: "boom" });\n'
        'out.err2 = nodes["bd-error"].textContent; out.n2 = nodes["bd-cols"].children.length;\n'
        "renderBoard(undefined);\n"
        "console.log(JSON.stringify(out));\n"
    )
    res = subprocess.run(["node", "-e", script], capture_output=True, text=True)  # noqa: S603, S607
    assert res.returncode == 0, res.stderr
    assert json.loads(res.stdout) == {
        "n": 2,
        "empty": True,
        "err": "",
        "err2": "Board unavailable: boom",
        "n2": 0,
    }


@pwsh
def test_board_merges_every_page():
    pages = []
    for number, more in ((1, True), (365, False)):
        page = json.loads(json.dumps(GRAPHQL))
        items = page["data"]["node"]["items"]
        items["nodes"] = [{"status": {"name": "Todo"}, "content": {"number": number}}]
        items["pageInfo"] = {"hasNextPage": more}
        pages.append(page)
    board = board_from(pages)
    assert [i["number"] for i in board["columns"][0]["items"]] == [1, 365]
    assert board["error"] == ""


def test_phase_cards_are_above_the_tabs():
    html = (AGENTS / "panel.html").read_text(encoding="utf-8")
    assert html.index('id="phase-pct"') < html.index('id="all-pct"') < html.index('role="tablist"')
