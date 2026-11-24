import importlib.util
import json
import re
import shutil
import subprocess
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parent.parent
AGENTS = ROOT / "scripts" / "agents"


@pytest.fixture
def tokens_module():
    spec = importlib.util.spec_from_file_location("agent_tokens", AGENTS / "agent-tokens.py")
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


def point_at(module, monkeypatch, root):
    monkeypatch.setattr(module, "BUILDER_GLOB", str(root / "-root-mlc-builder-*" / "*.jsonl"))


def write_session(path, msg_id, tokens):
    path.parent.mkdir(parents=True, exist_ok=True)
    row = {
        "type": "assistant",
        "message": {"id": msg_id, "usage": {"input_tokens": tokens, "output_tokens": 0}},
    }
    with path.open("a") as f:
        f.write(json.dumps(row) + "\n")


def test_builder_by_issue_sums_sessions_per_issue(tokens_module, tmp_path, monkeypatch):
    write_session(tmp_path / "-root-mlc-builder-12" / "a.jsonl", "m1", 100)
    write_session(tmp_path / "-root-mlc-builder-12" / "b.jsonl", "m2", 50)
    write_session(tmp_path / "-root-mlc-builder-7" / "a.jsonl", "m3", 10)
    write_session(tmp_path / "-root-mlc-lead" / "a.jsonl", "m4", 999)
    point_at(tokens_module, monkeypatch, tmp_path)
    assert tokens_module.builder_by_issue() == {"12": 150, "7": 10}


def test_builder_by_issue_empty_when_no_transcripts(tokens_module, tmp_path, monkeypatch):
    point_at(tokens_module, monkeypatch, tmp_path)
    assert tokens_module.builder_by_issue() == {}


def test_builder_by_issue_skips_corrupt_and_duplicate(tokens_module, tmp_path, monkeypatch):
    session = tmp_path / "-root-mlc-builder-3" / "a.jsonl"
    write_session(session, "dup", 40)
    write_session(session, "dup", 40)
    with session.open("a") as f:
        f.write("not json\n")
    point_at(tokens_module, monkeypatch, tmp_path)
    assert tokens_module.builder_by_issue() == {"3": 40}


def test_report_exposes_builder_by_issue_key():
    source = (AGENTS / "agent-tokens.py").read_text()
    assert 'report["builder_by_issue"] = builder_by_issue()' in source


def test_snapshot_sums_tokens_over_phase_tasks():
    source = (AGENTS / "status-snapshot.ps1").read_text()
    assert "builder_by_issue" in source
    assert "tokens = [long]$tokens" in source


@pytest.mark.skipif(shutil.which("pwsh") is None, reason="pwsh not installed")
def test_snapshot_token_expression_sums_and_defaults_to_zero():
    script = r"""
$Usage = '{"builder_by_issue":{"5":100,"6":25}}' | ConvertFrom-Json
function T($tasks) {
  $m = $tasks | ForEach-Object { $Usage.builder_by_issue."$($_.number)" } | Measure-Object -Sum
  [long]$m.Sum
}
$a = T @([pscustomobject]@{number=5},[pscustomobject]@{number=6},[pscustomobject]@{number=9})
$b = T @([pscustomobject]@{number=9})
$c = T @()
"$a $b $c"
"""
    argv = ["pwsh", "-NoProfile", "-Command", script]
    out = subprocess.run(argv, capture_output=True, text=True, check=True)  # noqa: S603 fixed argv
    assert out.stdout.split() == ["125", "0", "0"]


@pytest.mark.skipif(shutil.which("node") is None, reason="node not installed")
def test_panel_count_cell_formats():
    html = (AGENTS / "panel.html").read_text()
    num_line = re.search(r"^const num = .*$", html, re.M).group(0)
    count_line = re.search(r"^\s*const tok = .*\n\s*const count = .*$", html, re.M).group(0)
    script = (
        num_line
        + "\nfunction c(p, done){"
        + count_line.replace("\n", "")
        + "; return count;}\n"
        + "const t=[{number:1}];"
        + "console.log(JSON.stringify(["
        + 'c({tokens:1500000,tasks:t,status:"current"},0),'
        + 'c({tokens:0,tasks:t,status:"current"},0),'
        + 'c({tokens:2500,tasks:[],status:"done"},0),'
        + 'c({tokens:0,tasks:[],status:"later"},0)]))'
    )
    out = subprocess.run(["node", "-e", script], capture_output=True, text=True)  # noqa: S603, S607 fixed argv
    assert out.returncode == 0, out.stderr
    assert json.loads(out.stdout) == ["0/1 · 1.5M tok", "0/1", "done · 3k tok", ""]
