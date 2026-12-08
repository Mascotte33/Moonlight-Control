import importlib.util
import json
from pathlib import Path

SCRIPTS = Path(__file__).resolve().parents[1] / "scripts"


def load(path):
    spec = importlib.util.spec_from_file_location(path.stem.replace("-", "_"), path)
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


rows = load(SCRIPTS / "agents" / "token-rows.py")
tokens = load(SCRIPTS / "agents" / "agent-tokens.py")
export = load(SCRIPTS / "agents" / "export-tokens.py")
links = load(SCRIPTS / "agents" / "pr-links.py")
costs = load(SCRIPTS / "ci" / "agent-costs.py")


def write_session(path, prompt, msg_id):
    path.parent.mkdir(parents=True, exist_ok=True)
    lines = [
        {"type": "user", "message": {"content": prompt}},
        {
            "type": "assistant",
            "timestamp": "2026-12-08T10:00:00Z",
            "message": {
                "id": msg_id,
                "model": "claude-sonnet-5-5",
                "usage": {"input_tokens": 10, "output_tokens": 5},
            },
        },
    ]
    path.write_text("".join(json.dumps(x) + "\n" for x in lines))


def builder_row(tmp_path, ref):
    path = tmp_path / "s.jsonl"
    write_session(path, f"You are the builder agent. Implement {ref} now.", "m")
    return rows.transcript_row("builder", tokens.session_usage(str(path)))


def test_moonlight_rows_are_tagged_with_the_repo(tmp_path):
    row = builder_row(tmp_path, "issue Moonlight#224")
    assert (row["repo"], row["issue"]) == ("Mascotte33/Moonlight", 224)


def test_rows_of_this_repo_are_unchanged(tmp_path):
    row = builder_row(tmp_path, "issue #224")
    assert row["issue"] == 224
    assert "repo" not in row


def test_builder_by_issue_keeps_the_repos_apart(tmp_path, monkeypatch):
    write_session(tmp_path / "-root-mlc-builder-224" / "a.jsonl", "p", "m1")
    write_session(tmp_path / "-root-mlc-builder-ml224" / "a.jsonl", "p", "m2")
    write_session(tmp_path / "-root-mlc-builder-ml224" / "b.jsonl", "p", "m3")
    monkeypatch.setattr(tokens, "BUILDER_GLOB", str(tmp_path / "-root-mlc-builder-*" / "*.jsonl"))
    assert tokens.builder_by_issue() == {"224": 15, "Moonlight#224": 30}


def test_export_links_each_row_to_the_prs_of_its_own_repo(monkeypatch, capsys):
    base = {"role": "builder", "issue": 224, "pr": None}
    collected = [
        {**base, "run_id": "a"},
        {**base, "run_id": "b", "repo": "Mascotte33/Moonlight"},
    ]
    numbers = {"Mascotte33/Moonlight-Control": 300, "Mascotte33/Moonlight": 9}

    def fetch(repo):
        return [{"number": numbers[repo], "headRefName": "claude/issue-224", "state": "OPEN"}]

    monkeypatch.setattr(links, "fetch_prs", fetch)
    modules = {"token-rows": rows, "agent-tokens": tokens, "pr-links": links}
    monkeypatch.setattr(export, "load", modules.__getitem__)
    monkeypatch.setattr(export, "collect", lambda *args: collected)
    monkeypatch.setattr("sys.argv", ["export-tokens.py", "--dry-run"])
    export.main()
    printed = [json.loads(x) for x in capsys.readouterr().out.splitlines()]
    assert {r["run_id"]: r["pr"] for r in printed} == {"a": 300, "b": 9}


def test_moonlight_cost_is_not_counted_on_a_pr_of_this_repo():
    token_rows = [
        {"role": "builder", "issue": 224, "pr": 9, "cost_usd": 5, "repo": "Mascotte33/Moonlight"},
        {"role": "builder", "issue": 224, "pr": None, "cost_usd": 1},
    ]
    assert costs.agent_costs(token_rows, 9, 224)["builder"]["cost_usd"] == 1
