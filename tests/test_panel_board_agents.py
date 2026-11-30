import json
import shutil
import subprocess

import pytest
from test_panel_board import AGENTS, pwsh

NODE = shutil.which("node")

STUB = (
    "const mk = (tag) => ({ tag, children: [], append(...c) { this.children.push(...c); },"
    " replaceChildren() { this.children = []; }, setAttribute() {},"
    " style: { setProperty() {} } });\n"
    "const el = (tag, cls, text) => { const e = mk(tag); e.cls = cls; e.textContent = text;"
    " return e; };\n"
    "const ROLES = [{ role: 'builder', label: 'Builder' }];\n"
    'const nodes = { "bd-error": mk("p"), "bd-cols": mk("div") };\n'
    "globalThis.document = { getElementById: (id) => nodes[id], createTextNode: (t) => t };\n"
)

BOARD = {"columns": [{"name": "Todo", "items": [{"number": 7}, {"number": 8}, {"number": 9}]}]}
BUILDERS = [{"issue": 7, "running": True, "activity": "editing"}, {"issue": 8, "running": False}]
PRS = [
    {"headRefName": "claude/issue-8", "tester": "PASS", "reviewer": "CHANGES-REQUESTED"},
    {"headRefName": "claude/issue-9", "tester": "pending", "reviewer": "pending"},
    {"headRefName": "feature/x", "tester": "FAIL", "reviewer": "FAIL"},
]


def agents_by_number():
    script = (
        f"$b = '{json.dumps(BOARD)}' | ConvertFrom-Json; "
        f"$builders = '{json.dumps(BUILDERS)}' | ConvertFrom-Json; "
        f"$prs = '{json.dumps(PRS)}' | ConvertFrom-Json; "
        f"& '{AGENTS / 'board-agents.ps1'}' -Board $b -Builders $builders -Prs $prs "
        "| ConvertTo-Json -Depth 6 -Compress"
    )
    out = subprocess.run(  # noqa: S603 - fixed argv
        [shutil.which("pwsh"), "-NoProfile", "-Command", script],
        capture_output=True,
        text=True,
        check=True,
        timeout=60,
    )
    items = json.loads(out.stdout)["columns"][0]["items"]
    return {i["number"]: [(a["role"], a["state"]) for a in _list(i["agents"])] for i in items}


def _list(value):
    return value if isinstance(value, list) else [value]


@pwsh
def test_running_builder_attaches_to_its_issue_only():
    assert ("builder", "working") in agents_by_number()[7]
    assert all(role != "builder" for role, _ in agents_by_number()[8])


@pwsh
def test_pr_verdicts_map_to_states_by_branch_issue():
    got = agents_by_number()
    assert got[8] == [("tester", "ok"), ("reviewer", "fail")]
    assert got[9] == [("tester", "waiting"), ("reviewer", "waiting")]


@pwsh
def test_non_builder_branch_pr_attaches_to_nothing():
    assert agents_by_number()[7] == [("builder", "working")]


@pytest.mark.skipif(NODE is None, reason="node not installed")
def test_agent_chips_render_state_class_and_tolerate_missing_agents():
    html = (AGENTS / "panel.html").read_text()
    start = html.index("function renderBoard")
    end = html.index("const TABS")
    script = (
        STUB + html[start:end] + 'renderBoard({ columns: [{ name: "T", items: ['
        '{ number: 1, title: "a", agents: [{ role: "builder", state: "working", detail: "x" }] },'
        '{ number: 2, title: "b" }, { number: 3, title: "c", agents: null }] }] });\n'
        'const cards = nodes["bd-cols"].children[0].children.slice(1);\n'
        "const box = cards[0].children.find((c) => c.cls === 'bd-agents');\n"
        "const row = box.children[0];\n"
        "console.log(JSON.stringify({ row: row.cls, label: row.children[1].textContent,"
        " none: cards.slice(1).map((c) => c.children.some((x) => x.cls === 'bd-agents')) }));\n"
    )
    res = subprocess.run(  # noqa: S603
        [NODE, "-e", script], capture_output=True, text=True, timeout=60
    )
    assert res.returncode == 0, res.stderr
    assert json.loads(res.stdout) == {
        "row": "bd-agent bd-a-working",
        "label": "Builder",
        "none": [False, False],
    }


@pytest.mark.skipif(NODE is None, reason="node not installed")
def test_done_column_shows_five_cards_and_a_more_line():
    html = (AGENTS / "panel.html").read_text()
    start = html.index("function renderBoard")
    end = html.index("const TABS")
    script = (
        STUB
        + html[start:end]
        + "const items = Array.from({ length: 8 }, (_, i) => ({ number: i, title: 't' }));\n"
        'renderBoard({ columns: [{ name: "Done", items }] });\n'
        'const kids = nodes["bd-cols"].children[0].children;\n'
        "const last = kids[kids.length - 1];\n"
        "console.log(JSON.stringify({ n: kids.length, last: last.textContent }));\n"
    )
    res = subprocess.run(  # noqa: S603
        [NODE, "-e", script], capture_output=True, text=True, timeout=60
    )
    assert res.returncode == 0, res.stderr
    assert json.loads(res.stdout) == {"n": 7, "last": "+3 more"}
