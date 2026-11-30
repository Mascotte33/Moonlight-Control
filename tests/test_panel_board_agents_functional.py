import json
import shutil
import subprocess

import pytest
from test_panel_board import AGENTS

NODE = shutil.which("node")

STUB = (
    "const mk = (tag) => ({ tag, children: [], append(...c) { this.children.push(...c); },"
    " replaceChildren() { this.children = []; }, setAttribute() {},"
    " style: { setProperty() {} } });\n"
    "const el = (tag, cls, text) => { const e = mk(tag); e.cls = cls; e.textContent = text;"
    " return e; };\n"
    "const ROLES = [];\n"
    'const nodes = { "bd-error": mk("p"), "bd-cols": mk("div") };\n'
    "globalThis.document = { getElementById: (id) => nodes[id], createTextNode: (t) => t };\n"
)


@pytest.mark.skipif(NODE is None, reason="node not installed")
def test_unknown_state_and_role_render_without_throwing_and_text_is_not_html():
    html = (AGENTS / "panel.html").read_text()
    start = html.index("function renderBoard")
    end = html.index("const TABS")
    script = (
        STUB
        + html[start:end]
        + 'renderBoard({ columns: [{ name: "T", items: [{ number: 1, title: "a", agents: ['
        '{ role: "<b>x</b>", state: "weird", detail: "" }] }] }] });\n'
        'const card = nodes["bd-cols"].children[0].children[1];\n'
        "const row = card.children.find((c) => c.cls === 'bd-agents').children[0];\n"
        "console.log(JSON.stringify({ g: row.children[0].textContent,"
        " who: row.children[1].textContent, d: row.children[2].textContent }));\n"
    )
    res = subprocess.run(  # noqa: S603
        [NODE, "-e", script], capture_output=True, text=True, timeout=60
    )
    assert res.returncode == 0, res.stderr
    assert json.loads(res.stdout) == {"g": "·", "who": "<b>x</b>", "d": ""}
