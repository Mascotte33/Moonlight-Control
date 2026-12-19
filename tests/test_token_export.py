import importlib.util
import json
import os
import subprocess
from pathlib import Path

import pytest

AGENTS = Path(__file__).parents[1] / "scripts" / "agents"


def load(name):
    spec = importlib.util.spec_from_file_location(name.replace("-", "_"), AGENTS / f"{name}.py")
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


rows = load("token-rows")
tokens = load("agent-tokens")
export = load("export-tokens")
price = load("model_price")
links = load("pr-links")

BUILDER_PROMPT = "You are the builder agent. Implement issue #17 with private text hunter2"


def transcript(path, session_prompt=BUILDER_PROMPT):
    lines = [
        {"type": "user", "message": {"content": session_prompt}},
        {
            "type": "assistant",
            "timestamp": "2026-11-20T10:00:00Z",
            "message": {
                "id": "m1",
                "model": "claude-opus-5-5",
                "usage": {
                    "input_tokens": 10,
                    "output_tokens": 20,
                    "cache_creation_input_tokens": 30,
                    "cache_read_input_tokens": 40,
                },
            },
        },
        {
            "type": "assistant",
            "timestamp": "2026-11-20T10:05:00Z",
            "message": {
                "id": "m1",
                "model": "claude-opus-5-5",
                "usage": {"input_tokens": 10, "cache_read_input_tokens": 40},
            },
        },
        {
            "type": "assistant",
            "timestamp": "2026-11-20T10:06:00Z",
            "message": {
                "id": "m2",
                "model": "claude-opus-5-5",
                "usage": {"input_tokens": 1, "output_tokens": 2, "cache_read_input_tokens": 60},
            },
        },
    ]
    path.write_text("\n".join(json.dumps(line) for line in lines) + "\nnot json\n")


def test_session_usage_counts_each_message_once(tmp_path):
    path = tmp_path / "abc-123.jsonl"
    transcript(path)
    info = tokens.session_usage(str(path))
    assert info["tokens"] == 10 + 20 + 30 + 40 + 1 + 2 + 60
    assert info["cache_read_tokens"] == 100
    assert info["turns"] == 2
    assert info["model"] == "claude-opus-5-5"
    assert info["session_id"] == "abc-123"
    assert info["ended"] == "2026-11-20T10:06:00Z"


def test_builder_row_has_the_documented_fields_and_no_prompt_text(tmp_path):
    path = tmp_path / "abc-123.jsonl"
    transcript(path)
    row = rows.transcript_row("builder", tokens.session_usage(str(path)))
    assert row == {
        "run_id": "abc-123",
        "date": "2026-11-20",
        "timestamp": "2026-11-20T10:06:00Z",
        "role": "builder",
        "issue": 17,
        "pr": None,
        "model": "claude-opus-5-5",
        "effort": "medium",
        "turns": 2,
        "tokens": 163,
        "cache_read_tokens": 100,
        "input_tokens": 11,
        "output_tokens": 22,
        "cache_write_tokens": 30,
        "cost_usd": 0.0008,
    }
    assert "hunter2" not in json.dumps(row)


def test_lead_row_without_issue(tmp_path):
    path = tmp_path / "lead-1.jsonl"
    transcript(path, "You are the lead agent")
    row = rows.transcript_row("lead", tokens.session_usage(str(path)))
    assert row["issue"] is None
    assert row["effort"] == "medium"


def test_ci_row_has_no_token_counts():
    run = {"databaseId": 99, "createdAt": "2026-11-24T10:34:52Z", "conclusion": "success"}
    facts = {"model": "claude-opus-5-5", "turns": 6, "effort": "high", "pr": 16}
    row = rows.ci_row("reviewer", run, facts)
    assert row["run_id"] == "ci-99"
    assert row["date"] == "2026-11-24"
    assert row["pr"] == 16
    assert row["turns"] == 6
    assert row["tokens"] is None
    assert row["cache_read_tokens"] is None


def test_run_log_facts_reads_model_turns_effort_and_pr():
    log = (
        'review\tRun\t2026-11-24Z   "model": "claude-opus-5-5"\n'
        "review\tRun\t2026-11-24Z   claude_args: --model x --effort high --max-turns 25\n"
        "review\tRun\t2026-11-24Z   PR: 16\n"
        'review\tRun\t2026-11-24Z   "num_turns": 6,\n'
    )
    assert tokens.run_log_facts(log) == {
        "model": "claude-opus-5-5",
        "turns": 6,
        "effort": "high",
        "pr": 16,
        "cost_usd": None,
    }


def test_run_log_facts_missing_values_are_none():
    assert tokens.run_log_facts("nothing here") == {
        "model": None,
        "turns": None,
        "effort": None,
        "pr": None,
        "cost_usd": None,
    }


def test_running_session_is_not_finished():
    assert not rows.is_finished({"mtime": 1000.0}, 1000.0 + rows.QUIET_SECONDS - 1)
    assert rows.is_finished({"mtime": 1000.0}, 1000.0 + rows.QUIET_SECONDS)


def test_new_lines_skips_known_and_duplicate_run_ids():
    existing = json.dumps({"run_id": "a"}) + "\ngarbage\n"
    batch = [{"run_id": "a"}, {"run_id": "b"}, {"run_id": "b"}, {"run_id": "c"}]
    lines = rows.new_lines(existing, batch)
    assert [json.loads(line)["run_id"] for line in lines] == ["b", "c"]


def git(cwd, *args):
    return subprocess.run(  # noqa: S603 fixed git argv, no shell
        ["git", *args],  # noqa: S607 git resolved from PATH by design
        cwd=cwd,
        capture_output=True,
        text=True,
        check=True,
    )


def fake_remote(tmp_path, seed=None):
    remote = tmp_path / "remote.git"
    git(tmp_path, "init", "-q", "--bare", "-b", "agent-data", str(remote))
    if seed:
        work = tmp_path / "seed"
        git(tmp_path, "init", "-q", "-b", "agent-data", str(work))
        (work / "metrics.jsonl").write_text('{"pr": 1}\n')
        (work / "tokens.jsonl").write_text(seed)
        git(work, "add", ".")
        git(work, "-c", "user.name=t", "-c", "user.email=t@t", "commit", "-qm", "seed")
        git(work, "push", "-q", str(remote), "agent-data")
    return remote


def remote_tokens(remote):
    return git(remote.parent, f"--git-dir={remote}", "show", "agent-data:tokens.jsonl").stdout


def publish_batch(tmp_path, remote, batch, clone="clone"):
    return export.publish(
        str(tmp_path / clone), str(remote), lambda existing: rows.new_lines(existing, batch)
    )


def test_publish_twice_adds_no_duplicates(tmp_path):
    remote = fake_remote(tmp_path)
    batch = [{"run_id": "a", "role": "lead"}, {"run_id": "b", "role": "builder"}]
    assert publish_batch(tmp_path, remote, batch) == 2
    assert publish_batch(tmp_path, remote, batch) == 0
    ids = [json.loads(line)["run_id"] for line in remote_tokens(remote).splitlines()]
    assert ids == ["a", "b"]


def test_publish_from_a_fresh_clone_still_deduplicates_and_keeps_other_files(tmp_path):
    remote = fake_remote(tmp_path, seed=json.dumps({"run_id": "a"}) + "\n")
    batch = [{"run_id": "a"}, {"run_id": "b"}]
    assert publish_batch(tmp_path, remote, batch, clone="fresh") == 1
    ids = [json.loads(line)["run_id"] for line in remote_tokens(remote).splitlines()]
    assert ids == ["a", "b"]
    assert (
        git(remote.parent, f"--git-dir={remote}", "show", "agent-data:metrics.jsonl").stdout
        == '{"pr": 1}\n'
    )


def message(message_id, model):
    return {
        "type": "assistant",
        "message": {"id": message_id, "model": model, "usage": {"input_tokens": 1}},
    }


def test_synthetic_model_is_not_reported(tmp_path):
    path = tmp_path / "s.jsonl"
    lines = [
        {"type": "user", "message": {"content": "x"}},
        message("m1", "claude-opus-5-5"),
        message("m2", "<synthetic>"),
    ]
    path.write_text("\n".join(json.dumps(line) for line in lines))
    assert tokens.session_usage(str(path))["model"] == "claude-opus-5-5"


class FakeTokens:
    LEAD_GLOB = BUILDER_GLOB = "unused"
    CI_ROLES = {"reviewer": "review.yml"}

    def __init__(self):
        self.logs_read = []

    def transcript_sessions(self, pattern, marker):
        return []

    def finished_runs(self, workflow):
        return [
            {"databaseId": 1, "createdAt": "2026-11-24T00:00:00Z"},
            {"databaseId": 2, "createdAt": "2026-11-24T00:00:00Z"},
        ]

    def run_log(self, run_id):
        self.logs_read.append(run_id)
        return "agent ran" if run_id == 1 else "no agent"

    def run_log_facts(self, log):
        turns = 3 if log == "agent ran" else None
        return {"model": "m", "turns": turns, "effort": "high", "pr": 5}


def test_ci_runs_without_an_agent_are_skipped_and_not_refetched():
    fake, skipped = FakeTokens(), set()
    first = export.collect(rows, fake, set(), skipped, 0)
    assert [row["run_id"] for row in first] == ["ci-1"]
    assert skipped == {"ci-2"}
    again = export.collect(rows, fake, {"ci-1"}, skipped, 0)
    assert again == []
    assert fake.logs_read == [1, 2]


def test_unreachable_remote_exits_and_a_later_run_still_publishes(tmp_path):
    remote = fake_remote(tmp_path)
    batch = [{"run_id": "a"}]
    with pytest.raises(SystemExit):
        publish_batch(tmp_path, tmp_path / "missing.git", batch)
    assert publish_batch(tmp_path, remote, batch) == 1
    assert remote_tokens(remote) == json.dumps({"run_id": "a"}) + "\n"


def test_rejected_push_is_retried_not_forgotten(tmp_path):
    remote = fake_remote(tmp_path)
    hook = remote / "hooks" / "pre-receive"
    marker = tmp_path / "reject-once"
    marker.write_text("")
    hook.write_text(f"#!/bin/sh\nif [ -f {marker} ]; then rm {marker}; exit 1; fi\n")
    hook.chmod(0o755)
    assert publish_batch(tmp_path, remote, [{"run_id": "a"}]) == 1
    assert remote_tokens(remote) == json.dumps({"run_id": "a"}) + "\n"


def test_publish_with_nothing_new_and_no_branch_pushes_nothing(tmp_path):
    remote = fake_remote(tmp_path)
    assert publish_batch(tmp_path, remote, []) == 0


def test_publish_appends_after_a_file_without_trailing_newline(tmp_path):
    remote = fake_remote(tmp_path, seed=json.dumps({"run_id": "a"}))
    assert publish_batch(tmp_path, remote, [{"run_id": "b"}]) == 1
    ids = [json.loads(line)["run_id"] for line in remote_tokens(remote).splitlines()]
    assert ids == ["a", "b"]


def test_failed_log_fetch_is_not_cached_as_a_run_without_an_agent(tmp_path, monkeypatch):
    gh = tmp_path / "bin" / "gh"
    gh.parent.mkdir()
    gh.write_text("#!/bin/sh\necho 'HTTP 502' >&2\nexit 1\n")
    gh.chmod(0o755)
    monkeypatch.setenv("PATH", f"{gh.parent}:/usr/bin:/bin")

    class Failing(FakeTokens):
        run_log = staticmethod(tokens.run_log)
        run_log_facts = staticmethod(tokens.run_log_facts)

        def finished_runs(self, workflow):
            return [{"databaseId": 7, "createdAt": "2026-11-24T00:00:00Z"}]

    skipped = set()
    assert export.collect(rows, Failing(), set(), skipped, 0) == []
    assert skipped == set()


def test_run_whose_log_failed_once_is_exported_by_the_next_collect():
    class Flaky(FakeTokens):
        def finished_runs(self, workflow):
            return [{"databaseId": 1, "createdAt": "2026-11-24T00:00:00Z"}]

        def run_log(self, run_id):
            self.logs_read.append(run_id)
            return None if len(self.logs_read) == 1 else "agent ran"

    fake, skipped = Flaky(), set()
    assert export.collect(rows, fake, set(), skipped, 0) == []
    assert skipped == set()
    assert [row["run_id"] for row in export.collect(rows, fake, set(), skipped, 0)] == ["ci-1"]


def test_run_log_facts_reads_the_ci_cost():
    log = 'x "total_cost_usd": 0.5\nx "total_cost_usd": 1.25\n'
    assert tokens.run_log_facts(log)["cost_usd"] == 1.25


def test_ci_row_keeps_ci_cost_and_has_no_token_split():
    facts = {"pr": 4, "model": "m", "effort": "high", "turns": 3, "cost_usd": 0.75}
    row = rows.ci_row("reviewer", {"databaseId": 9, "createdAt": "2026-11-24T10:00:00Z"}, facts)
    assert row["cost_usd"] == 0.75
    assert row["input_tokens"] is None


def test_unpriced_model_has_no_dollar_cost(tmp_path):
    path = tmp_path / "h.jsonl"
    transcript(path)
    text = path.read_text().replace("claude-opus-5-5", "claude-haiku-4")
    path.write_text(text)
    row = rows.transcript_row("builder", tokens.session_usage(str(path)))
    assert row["cost_usd"] is None
    assert row["output_tokens"] == 22


def test_sonnet_price_applies_to_the_split():
    split = {
        "input": 1_000_000,
        "output": 1_000_000,
        "cache_write": 1_000_000,
        "cache_read": 1_000_000,
    }
    assert price.cost_usd("claude-sonnet-5-5", split) == 16.1


def session(ended, mtime=0.0):
    split = dict.fromkeys(("input", "output", "cache_write", "cache_read"), 1)
    return {
        "session_id": "s",
        "prompt": "Implement issue #17",
        "tokens": 4,
        "cache_read_tokens": 1,
        "split": split,
        "turns": 1,
        "model": "claude-opus-5-5",
        "ended": ended,
        "mtime": mtime,
    }


@pytest.mark.parametrize(
    ("ended", "stamp"),
    [
        ("2026-12-07T14:12:36.512Z", "2026-12-07T14:12:36Z"),
        ("2026-12-08T00:30:00+01:00", "2026-12-07T23:30:00Z"),
        (None, "1970-01-01T00:01:00Z"),
        ("yesterday", "1970-01-01T00:01:00Z"),
    ],
)
def test_transcript_row_timestamp_is_utc_to_the_second(ended, stamp):
    row = rows.transcript_row("builder", session(ended, mtime=60.0))
    assert row["timestamp"] == stamp
    assert row["date"] == stamp[:10]


def test_ci_row_has_a_utc_timestamp():
    facts = {"pr": 4, "model": "m", "effort": "high", "turns": 3}
    row = rows.ci_row("tester", {"databaseId": 9, "createdAt": "2026-11-24T10:34:52Z"}, facts)
    assert row["timestamp"] == "2026-11-24T10:34:52Z"


def unlinked(issue=None, pr=None):
    return {"issue": issue, "pr": pr}


def listed(number, ref, state="MERGED", body=""):
    return {"number": number, "headRefName": ref, "state": state, "body": body}


def test_link_fills_issue_and_pr_when_known():
    prs = [
        listed(20, "claude/issue-17"),
        listed(19, "claude/issue-17", "CLOSED"),
        listed(30, "retro", "OPEN", "Closes #8"),
    ]
    got = links.link([unlinked(issue=17), unlinked(pr=30), unlinked(pr=19)], prs)
    assert got == [unlinked(17, 20), unlinked(8, 30), unlinked(17, 19)]


def test_link_leaves_unknown_and_ambiguous_numbers_empty():
    prs = [listed(20, "claude/issue-17"), listed(21, "claude/issue-17"), listed(22, "chore")]
    got = links.link([unlinked(issue=17), unlinked(pr=22), unlinked(issue=99), unlinked()], prs)
    assert got == [unlinked(17), unlinked(pr=22), unlinked(99), unlinked()]


def test_link_skips_malformed_pr_entries():
    prs = [{}, "x", {"number": 1, "headRefName": 5}, listed(20, "claude/issue-17")]
    assert links.link([unlinked(issue=17)], prs) == [unlinked(17, 20)]


@pytest.mark.parametrize("script", ["echo boom >&2; exit 1", "echo not-json", "echo '{}'"])
def test_failed_pr_list_gives_no_links(tmp_path, monkeypatch, script):
    gh = tmp_path / "gh"
    gh.write_text(f"#!/bin/sh\n{script}\n")
    gh.chmod(0o755)
    monkeypatch.setenv("PATH", f"{tmp_path}:/usr/bin:/bin")
    assert links.fetch_prs("o/r") == []


def test_export_writes_linked_rows(tmp_path, monkeypatch, capsys):
    gh = tmp_path / "gh"
    listing = json.dumps([listed(20, "claude/issue-17")])
    gh.write_text(f"#!/bin/sh\necho '{listing}'\n")
    gh.chmod(0o755)
    monkeypatch.setenv("PATH", f"{tmp_path}:/usr/bin:/bin")
    collected = rows.transcript_row("builder", session("2026-11-24T10:00:00Z"))
    monkeypatch.setattr(export, "collect", lambda *args: [dict(collected)])
    monkeypatch.setattr("sys.argv", ["export-tokens.py", "--dry-run"])
    export.main()
    row = json.loads(capsys.readouterr().out)
    assert (row["issue"], row["pr"]) == (17, 20)


def lead_transcript(path, messages, title=None, prompt="<system-reminder>\nLinked sessions"):
    path.parent.mkdir(parents=True, exist_ok=True)
    lines = [{"type": "user", "message": {"content": prompt}}]
    if title:
        lines.append({"type": "custom-title", "customTitle": title})
    for message_id, stamp, count in messages:
        usage = {"input_tokens": count}
        lines.append(
            {"type": "assistant", "timestamp": stamp, "message": {"id": message_id, "usage": usage}}
        )
    path.write_text("".join(json.dumps(line) + "\n" for line in lines))


def projects_pattern(tmp_path):
    return str(tmp_path / Path(tokens.LEAD_GLOB).relative_to("/mnt/c"))


def lead_dir(tmp_path, suffix=""):
    name = f"C--Users-kamil-moonlight-control{suffix}"
    return tmp_path / "Users" / "kamil" / ".claude" / "projects" / name


PHASE_2 = "2026-12-07T15:00:00.000Z"
PHASE_3 = "2026-12-08T09:00:00.000Z"


@pytest.mark.parametrize(
    ("title", "prompt"),
    [
        ("[mlc:lead] Lead chat", "<system-reminder>"),
        ("lead:phase2_successor1", "Background (from the session that started this one):"),
        (None, "You are the lead agent. Follow .claude/agents/lead.md"),
        (None, "[mlc:lead] take over"),
        (None, "lead:phase3_successor1"),
    ],
)
def test_lead_session_in_a_worktree_folder_is_found(tmp_path, title, prompt):
    folder = lead_dir(tmp_path, "--claude-worktrees-gracious-dewdney-7cc3c0")
    lead_transcript(folder / "desk.jsonl", [("a", PHASE_3, 7)], title, prompt)
    report = tokens.transcript_role(projects_pattern(tmp_path), tokens.LEAD_MARKER)
    assert (report["runs"], report["tokens_total"]) == (1, 7)


def test_other_chats_and_the_bot_repo_are_not_lead_sessions(tmp_path):
    lead_transcript(lead_dir(tmp_path) / "plan.jsonl", [("a", PHASE_3, 7)], "Moonlight: plan")
    lead_transcript(
        lead_dir(tmp_path) / "talk.jsonl",
        [("b", PHASE_3, 7)],
        prompt="why is the [mlc:lead] chat slow?",
    )
    bot = lead_dir(tmp_path).parent / "C--Users-kamil-moonlight" / "bot.jsonl"
    lead_transcript(bot, [("c", PHASE_3, 7)], "[mlc:lead] Lead chat")
    assert tokens.transcript_role(projects_pattern(tmp_path), tokens.LEAD_MARKER)["runs"] == 0


def test_a_lead_title_does_not_make_a_builder_session(tmp_path):
    lead_transcript(lead_dir(tmp_path) / "s.jsonl", [("a", PHASE_3, 7)], "[mlc:lead] Lead chat")
    marker = "You are the builder agent"
    assert tokens.transcript_role(projects_pattern(tmp_path), marker)["runs"] == 0


def test_lead_tokens_are_split_per_phase_and_copied_history_counts_once(tmp_path):
    first = lead_dir(tmp_path) / "first.jsonl"
    resumed = lead_dir(tmp_path, "--claude-worktrees-w") / "resumed.jsonl"
    lead_transcript(first, [("a", PHASE_2, 5)], "lead:phase2_successor1")
    history = [("a", PHASE_2, 5), ("b", PHASE_2, 11), ("c", PHASE_3, 100)]
    lead_transcript(resumed, history, "lead:phase2_successor1")
    os.utime(first, (1000, 1000))
    os.utime(resumed, (2000, 2000))
    report = tokens.transcript_role(projects_pattern(tmp_path), tokens.LEAD_MARKER)
    assert report["tokens_total"] == 116
    assert report["tokens_last"] == 111
    assert report["by_phase"] == {
        "2": {"tokens": 16, "sessions": 2},
        "3": {"tokens": 100, "sessions": 1},
    }


def test_a_skipped_chat_does_not_hide_messages_from_a_lead_session(tmp_path):
    other = lead_dir(tmp_path) / "other.jsonl"
    lead = lead_dir(tmp_path) / "lead.jsonl"
    lead_transcript(other, [("a", PHASE_3, 5)], "Moonlight: plan")
    lead_transcript(lead, [("a", PHASE_3, 5)], "[mlc:lead] Lead chat")
    os.utime(other, (1000, 1000))
    report = tokens.transcript_role(projects_pattern(tmp_path), tokens.LEAD_MARKER)
    assert report["tokens_total"] == 5


def test_malformed_lines_and_unreadable_files_do_not_stop_the_report(tmp_path):
    good = lead_dir(tmp_path) / "good.jsonl"
    lead_transcript(good, [("a", PHASE_3, 7), ("b", None, 2), ("c", 12, 1)], "[mlc:lead] x")
    bad = [
        [1],
        {"type": "user", "message": "text"},
        {"type": "custom-title", "customTitle": None},
        {"type": "assistant", "message": {"id": "d", "usage": "lots"}},
        {"type": "assistant", "message": {"id": "e", "usage": {"input_tokens": "9"}}},
    ]
    with good.open("a") as f:
        f.write("".join(json.dumps(line) + "\n" for line in bad))
    (lead_dir(tmp_path) / "folder.jsonl").mkdir()
    (lead_dir(tmp_path) / "gone.jsonl").symlink_to(tmp_path / "missing")
    report = tokens.transcript_role(projects_pattern(tmp_path), tokens.LEAD_MARKER)
    assert report["tokens_total"] == 10
    assert report["by_phase"] == {
        "3": {"tokens": 7, "sessions": 1},
        "unknown": {"tokens": 3, "sessions": 1},
    }


def test_lead_row_is_not_linked_to_an_issue_named_in_its_prompt(tmp_path):
    path = tmp_path / "lead.jsonl"
    transcript(path, "Background: issue #17 is stuck, take over")
    assert rows.transcript_row("lead", tokens.session_usage(str(path)))["issue"] is None


def test_export_collects_a_desktop_lead_session(tmp_path):
    lead_transcript(lead_dir(tmp_path) / "desk.jsonl", [("a", PHASE_3, 7)], "[mlc:lead] x")

    class Desktop:
        LEAD_GLOB = projects_pattern(tmp_path)
        BUILDER_GLOB = str(tmp_path / "none" / "*.jsonl")
        CI_ROLES = {}
        transcript_sessions = staticmethod(tokens.transcript_sessions)

    got = export.collect(rows, Desktop, set(), set(), 10**12)
    assert [(row["run_id"], row["role"], row["tokens"]) for row in got] == [("desk", "lead", 7)]


def test_effort_comes_from_the_run_not_a_role_table():
    base = session("2026-11-24T10:00:00Z")
    low = dict(base, prompt="claude --effort low Issue #5")
    assert rows.transcript_row("builder", low)["effort"] == "low"
    assert rows.transcript_row("builder", dict(base, prompt="Issue #5"))["effort"] == "medium"


def test_operator_session_maps_to_role_operator():
    operator = dict(session("2026-11-24T10:00:00Z"), title="[mlc:operator] box", prompt="x")
    other = dict(operator, title="[mlc:lead]")
    assert rows.session_role("builder", operator) == "operator"
    assert rows.session_role("builder", other) == "builder"
    assert rows.transcript_row("operator", operator)["role"] == "operator"


def test_effort_is_none_when_launch_script_missing_or_role_unknown(tmp_path, monkeypatch):
    base = dict(session("2026-11-24T10:00:00Z"), prompt="Issue #5")
    assert rows.session_effort("tester", base) is None
    monkeypatch.setattr(rows, "__file__", str(tmp_path / "token-rows.py"))
    assert rows.session_effort("builder", base) is None
    assert rows.session_effort("lead", base) == "medium"


def test_session_role_survives_missing_or_null_title_and_prompt():
    base = session("2026-11-24T10:00:00Z")
    assert rows.session_role("builder", dict(base, title=None, prompt=None)) == "builder"
    assert rows.session_role("builder", {}) == "builder"
    assert (
        rows.session_role("builder", dict(base, title=None, prompt="[mlc:operator] go"))
        == "operator"
    )
    assert rows.session_effort("builder", dict(base, prompt=None)) == "medium"


def test_collect_mixed_batch_labels_operator_and_builder_sessions(tmp_path):
    def write(name, title):
        transcript(tmp_path / name, "Issue #9 do it")
        lines = (tmp_path / name).read_text().splitlines()
        first = json.loads(lines[0])
        first["message"]["content"] = f"{title} You are the builder agent. Issue #9"
        lines[0] = json.dumps(first)
        lines = [line.replace('"m1"', f'"{name}"') for line in lines]
        (tmp_path / name).write_text("\n".join(lines) + "\n")

    write("op.jsonl", "[mlc:operator]")
    write("bd.jsonl", "[mlc:builder]")

    class Desktop:
        LEAD_GLOB = str(tmp_path / "none" / "*.jsonl")
        BUILDER_GLOB = str(tmp_path / "*.jsonl")
        CI_ROLES = {}
        transcript_sessions = staticmethod(tokens.transcript_sessions)

    got = export.collect(rows, Desktop, set(), set(), 10**12)
    assert {(r["run_id"], r["role"], r["effort"]) for r in got} == {
        ("op", "operator", "medium"),
        ("bd", "builder", "medium"),
    }
