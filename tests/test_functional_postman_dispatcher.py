import json

import pytest
from postman_helpers import (
    PWSH,
    READY_BODY,
    board,
    issue,
    sync,
)

pytestmark = pytest.mark.skipif(PWSH is None, reason="pwsh not installed")


def test_dispatcher_starts_ready_issues_up_to_two_slots(stack):
    run, started, inbox, data, *_ = stack
    run(
        board_json=board(
            (21, "Backlog", READY_BODY),
            (22, "Ready", READY_BODY),
            (23, "Ready", READY_BODY),
            (24, "Ready", READY_BODY),
        )
    )
    assert started() == ["22 0", "23 0"]
    edits = (data / "edits.txt").read_text()
    assert "--id item-22" in edits and "--id item-23" in edits and "item-24" not in edits
    assert "e686d272" in edits
    assert sum("| READY | builder started from the board" in m for m in inbox()) == 2


def test_dispatcher_fills_only_free_slots(stack):
    run, started, *_ = stack
    run(running_txt="13\n", board_json=board((22, "Ready", READY_BODY), (23, "Ready", READY_BODY)))
    assert started() == ["22 0"]
    started_before = started()
    run(running_txt="13\n22\n", board_json=board((23, "Ready", READY_BODY)))
    assert started() == started_before


def test_dispatcher_sends_an_issue_without_definition_of_ready_back(stack):
    run, started, inbox, data, *_ = stack
    run(board_json=board((25, "Ready", "## Acceptance criteria\n- x works\n")))
    assert started() == []
    assert "950dcb0a" in (data / "edits.txt").read_text()
    assert any(
        "issue #25 | SKIPPED | not ready, missing a test, a file scope" in m for m in inbox()
    )


def test_dispatcher_skips_an_issue_whose_builder_already_runs(stack):
    run, started, inbox, data, *_ = stack
    run(running_txt="22\n", board_json=board((22, "Ready", READY_BODY)))
    assert started() == []
    assert not (data / "edits.txt").exists()
    assert inbox() == []


def test_dispatcher_starts_nothing_when_the_board_move_fails(stack):
    run, started, inbox, data, *_ = stack
    (data / "edit-down").write_text("")
    run(board_json=board((22, "Ready", READY_BODY), (25, "Ready", "## Acceptance criteria\n")))
    assert started() == []
    assert inbox() == []


def test_dispatcher_does_not_count_latest_as_a_test(stack):
    run, started, inbox, *_ = stack
    body = "## Acceptance criteria\n- use the latest image\n\n## Files\n- a.py\n"
    run(board_json=board((26, "Ready", body)))
    assert started() == []
    assert any("issue #26 | SKIPPED | not ready, missing a test" in m for m in inbox())


def test_dispatcher_ignores_issues_from_other_repos(stack):
    run, started, inbox, *_ = stack
    other = json.loads(board((27, "Ready", READY_BODY)))
    other["items"][0]["content"]["repository"] = "someone/else"
    run(board_json=json.dumps(other))
    assert started() == []
    assert inbox() == []


def test_dispatcher_does_nothing_when_the_board_is_unreachable(stack):
    run, started, inbox, data, *_ = stack
    (data / "board.json").write_text("")
    run()
    assert started() == []
    assert not any("dispatcher" in m for m in inbox())


def test_dispatcher_skipped_issue_does_not_use_a_slot(stack):
    run, started, inbox, data, *_ = stack
    run(
        board_json=board(
            (31, "Ready", "no sections"),
            (32, "Ready", READY_BODY),
            (33, "Ready", READY_BODY),
        )
    )
    assert started() == ["32 0", "33 0"]
    assert any("issue #31 | SKIPPED" in m for m in inbox())


def test_dispatcher_ignores_issues_not_in_ready(stack):
    run, started, inbox, data, *_ = stack
    run(board_json=board((41, "In progress", READY_BODY), (42, "Review", READY_BODY)))
    assert started() == []
    assert inbox() == []


def scoped_body(files):
    return f"## Acceptance criteria\n- x works, a test covers it\n\n## Files\n{files}"


@pytest.mark.parametrize(
    "files",
    [
        "- .claude/agents/lead.md\n",
        "- scripts/a.ps1\n- `.claude/agents/lead.md`\n",
        "- ./.claude/skills/retro/SKILL.md\r\n",
        "- .claude\\agents\\lead.md\n",
        "### Agents\n- .Claude/agents/lead.md\n",
    ],
)
def test_dispatcher_refuses_files_under_claude(stack, files):
    run, started, inbox, data, *_ = stack
    run(board_json=board((51, "Ready", scoped_body(files))))
    assert started() == []
    assert "950dcb0a" in (data / "edits.txt").read_text()
    assert any("issue #51 | SKIPPED" in m and ".claude/" in m for m in inbox())


@pytest.mark.parametrize(
    "body",
    [
        scoped_body("- scripts/agents/dispatch.ps1\n- scripts/ci/verdict.py\n"),
        "never edit .claude/agents/lead.md\n\n" + scoped_body("- scripts/a.ps1\n"),
        scoped_body("- scripts/a.ps1\n\n## Notes\n- .claude/agents/lead.md is for the auditor\n"),
        scoped_body("- scripts/a.claude/b.py\n"),
    ],
)
def test_dispatcher_queues_files_outside_claude(stack, body):
    run, started, *_ = stack
    run(board_json=board((52, "Ready", body)))
    assert started() == ["52 0"]


def test_board_sync_leaves_a_claude_scoped_issue_in_backlog(stack):
    refused = issue(53, labels=["agent-ready"], body=scoped_body("- .claude/agents/lead.md\n"))
    assert sync(stack, "Backlog", [refused]) == []


def test_board_sync_promotes_a_scripts_only_issue(stack):
    ready = issue(54, labels=["agent-ready"], body=scoped_body("- scripts/a.ps1\n"))
    assert sync(stack, "Backlog", [ready]) == [("item-54", "o-Ready")]


def test_dispatcher_refusal_leaves_the_rest_of_a_mixed_batch_running(stack):
    run, started, inbox, *_ = stack
    items = json.loads(
        board(
            (61, "Ready", scoped_body("- .claude/agents/lead.md\n")),
            (62, "Ready", ""),
            (63, "Ready", READY_BODY),
            (64, "Ready", READY_BODY),
        )
    )
    del items["items"][1]["content"]["body"]
    run(board_json=json.dumps(items))
    assert started() == ["63 0", "64 0"]
    assert any("issue #61 | SKIPPED" in m and ".claude/" in m for m in inbox())
    assert any("issue #62 | SKIPPED" in m and "missing" in m for m in inbox())


ISSUE_279_FILES = (
    "- scripts/firmware/flash.sh\n- infra/ansible/roles/firmware_flash/tasks/main.yml\n"
)


@pytest.mark.parametrize(
    "files, reason",
    [
        (ISSUE_279_FILES, "split"),
        ("- `src/a.py`\n- ./infra/ansible/roles/x/tasks/main.yml\n", "split"),
        ("".join(f"- tests/t{i}.py\n" for i in range(9)), "more than 8"),
    ],
)
def test_dispatcher_refuses_an_oversized_issue(stack, files, reason):
    run, started, inbox, data, *_ = stack
    run(board_json=board((71, "Ready", scoped_body(files))))
    assert started() == []
    assert "950dcb0a" in (data / "edits.txt").read_text()
    assert any("issue #71 | SKIPPED" in m and "split" in m and reason in m for m in inbox())


@pytest.mark.parametrize(
    "files",
    [
        "- scripts/firmware/flash.sh\n- tests/test_flash.py\n- verify/features/firmware-flash.md\n",
        "- infra/ansible/roles/firmware_flash/tasks/main.yml\n- tests/test_role.py\n",
        "".join(f"- tests/t{i}.py\n" for i in range(8)),
    ],
)
def test_dispatcher_queues_a_right_sized_issue(stack, files):
    run, started, *_ = stack
    run(board_json=board((72, "Ready", scoped_body(files))))
    assert started() == ["72 0"]


def test_board_sync_leaves_an_oversized_issue_in_backlog(stack):
    big = issue(73, labels=["agent-ready"], body=scoped_body(ISSUE_279_FILES))
    assert sync(stack, "Backlog", [big]) == []


@pytest.mark.parametrize(
    "files, started_ids",
    [
        ("- scripts/a.sh\r\n- infra\\ansible\\roles\\x\\main.yml\r\n", []),
        ("- a\n- b\n\n## Notes\n" + "".join(f"- n{i}\n" for i in range(9)), ["74 0"]),
        (
            "- scripts/a.sh\n"
            + "".join(f"- tests/t{i}.py\n" for i in range(7))
            + "- infra/ansible/roles/x.yml\n",
            [],
        ),
    ],
)
def test_oversize_rule_edge_layouts(stack, files, started_ids):
    run, started, *_ = stack
    run(board_json=board((74, "Ready", scoped_body(files))))
    assert started() == started_ids
