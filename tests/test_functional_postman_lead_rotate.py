import json
import os

import pytest
from postman_helpers import PWSH

pytestmark = pytest.mark.skipif(PWSH is None, reason="pwsh not installed")


def write_chat(path, tokens, title="lead:phase5_successor1", mtime=None):
    rows = [
        {"type": "custom-title", "customTitle": title},
        {
            "type": "assistant",
            "message": {"id": f"msg-{path.stem}", "usage": {"cache_read_input_tokens": tokens}},
        },
    ]
    junk = 'not json\n[1, 2]\n{"type": "assistant", "message": {}}\n'
    path.write_text(junk + "".join(json.dumps(r) + "\n" for r in rows))
    if mtime:
        os.utime(path, (mtime, mtime))


def rotations(inbox):
    return [m for m in inbox() if "| ROTATE |" in m]


@pytest.fixture
def chats(stack, tmp_path):
    data = stack[3]
    folder = tmp_path / "chats"
    folder.mkdir()
    (data / "lead-glob.txt").write_text(f"{folder}/*.jsonl")
    return folder


def test_one_rotate_only_after_the_session_passes_8m(stack, chats):
    run, _, inbox, *_ = stack
    write_chat(chats / "one.jsonl", 7_900_000)
    run([])
    assert rotations(inbox) == []
    write_chat(chats / "one.jsonl", 8_100_000)
    run([])
    assert len(rotations(inbox)) == 1
    assert rotations(inbox)[0].startswith("postman | lead | ROTATE | session lead:phase5_")
    assert "8.1M" in rotations(inbox)[0]
    write_chat(chats / "one.jsonl", 9_000_000)
    run([])
    assert len(rotations(inbox)) == 1


def test_the_successor_gets_its_own_rotate_and_the_old_chat_none(stack, chats):
    run, _, inbox, *_ = stack
    write_chat(chats / "one.jsonl", 8_100_000, mtime=1000)
    run([])
    write_chat(chats / "two.jsonl", 100, "lead:phase5_successor2", mtime=2000)
    run([])
    assert len(rotations(inbox)) == 1
    write_chat(chats / "two.jsonl", 8_100_000, "lead:phase5_successor2", mtime=3000)
    run([])
    os.utime(chats / "one.jsonl", (4000, 4000))
    run([])
    assert len(rotations(inbox)) == 2


def test_a_newer_chat_that_is_not_the_lead_is_ignored(stack, chats):
    run, _, inbox, *_ = stack
    write_chat(chats / "one.jsonl", 8_100_000, mtime=1000)
    write_chat(chats / "own.jsonl", 100, "owner chat", mtime=2000)
    run([])
    assert len(rotations(inbox)) == 1


def test_a_failed_token_read_does_not_stop_the_postman(stack, chats):
    run, started, inbox, data, *_ = stack
    write_chat(chats / "one.jsonl", 8_100_000)
    (data / "lead-down").write_text("")
    run([], exits_txt="13 1\n")
    assert rotations(inbox) == []
    assert started()
    (data / "lead-down").unlink()
    run([])
    assert len(rotations(inbox)) == 1
