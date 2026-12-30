import json
import subprocess
import sys
from pathlib import Path

import pytest

SCRIPT = Path(__file__).resolve().parent.parent / "scripts" / "ci" / "verdict.py"
HEAD = "a" * 40
OTHER = "b" * 40
MARKERS = {"test": ("FUNCTIONAL-TEST", "tested-sha"), "review": ("REVIEW", "reviewed-sha")}


def run(kind, comments, sha=HEAD, raw=None):
    return subprocess.run(  # noqa: S603 - fixed script path
        [sys.executable, str(SCRIPT), kind, sha],
        input=raw if raw is not None else json.dumps(comments),
        capture_output=True,
        text=True,
        check=False,
    )


def value(kind, comments, sha=HEAD):
    result = run(kind, comments, sha)
    assert result.returncode == 0, result.stderr
    return json.loads(result.stdout)["value"]


def comment(kind, text, sha=HEAD, login="github-actions[bot]", at="2026-11-30T10:00:00Z"):
    tag, marker = MARKERS[kind]
    return {
        "body": f"{tag}: {text}\n<!-- {marker}: {sha} -->",
        "user": {"login": login},
        "created_at": at,
    }


@pytest.mark.parametrize(
    "kind,allowed",
    [
        ("test", "PASS"),
        ("test", "FAIL"),
        ("test", "INFRA"),
        ("test", "SKIPPED"),
        ("review", "APPROVE"),
        ("review", "CHANGES-REQUESTED"),
        ("review", "INFRA"),
    ],
)
def test_each_allowed_value_is_read(kind, allowed):
    assert value(kind, [comment(kind, allowed)]) == allowed


def test_value_followed_by_a_reason_is_read():
    body = comment("test", "SKIPPED (only docs changed)")
    assert value("test", [body]) == "SKIPPED"


@pytest.mark.parametrize(
    "body",
    [
        "Merge needs FUNCTIONAL-TEST: PASS\n<!-- tested-sha: {sha} -->",
        "> FUNCTIONAL-TEST: PASS\n<!-- tested-sha: {sha} -->",
        "  FUNCTIONAL-TEST: PASS\n<!-- tested-sha: {sha} -->",
        "**FUNCTIONAL-TEST: PASS**\n<!-- tested-sha: {sha} -->",
        "`FUNCTIONAL-TEST: PASS`\n<!-- tested-sha: {sha} -->",
    ],
)
def test_quoted_or_mid_line_verdict_is_ignored(body):
    c = {"body": body.format(sha=HEAD), "user": {"login": "claude[bot]"}}
    assert value("test", [c]) is None


def test_quoted_review_is_ignored():
    c = {
        "body": f"Merge needs REVIEW: APPROVE\nreviewed-sha: {HEAD}",
        "user": {"login": "claude[bot]"},
    }
    assert value("review", [c]) is None


@pytest.mark.parametrize("login", ["Mascotte33", "claude", "github-actions", "evil[bot]", None])
def test_untrusted_author_is_ignored(login):
    assert value("test", [comment("test", "PASS", login=login)]) is None


def test_comment_without_user_is_ignored():
    c = comment("test", "PASS")
    del c["user"]
    assert value("test", [c]) is None


@pytest.mark.parametrize("trusted", ["claude[bot]", "github-actions[bot]"])
def test_both_trusted_authors_count(trusted):
    assert value("review", [comment("review", "APPROVE", login=trusted)]) == "APPROVE"


def test_wrong_sha_marker_is_ignored():
    assert value("test", [comment("test", "PASS", sha=OTHER)]) is None


def test_missing_sha_marker_is_ignored():
    c = {"body": "FUNCTIONAL-TEST: PASS", "user": {"login": "claude[bot]"}}
    assert value("test", [c]) is None


def test_marker_of_the_other_kind_is_ignored():
    c = {"body": f"REVIEW: APPROVE\n<!-- tested-sha: {HEAD} -->", "user": {"login": "claude[bot]"}}
    assert value("review", [c]) is None


def test_fallback_marker_is_not_a_sha_marker():
    c = {
        "body": f"FUNCTIONAL-TEST: INFRA\n<!-- tester-fallback-sha: {HEAD} -->",
        "user": {"login": "github-actions[bot]"},
    }
    assert value("test", [c]) is None


def test_longer_sha_in_marker_does_not_match_its_prefix():
    assert value("test", [comment("test", "PASS", sha=HEAD + "0")], sha=HEAD) is None


def test_newest_matching_comment_wins_by_created_at():
    old = comment("test", "PASS", at="2026-11-30T09:00:00Z")
    new = comment("test", "FAIL", at="2026-11-30T11:00:00Z")
    assert value("test", [new, old]) == "FAIL"
    assert value("test", [old, new]) == "FAIL"


def test_newest_wins_in_list_order_without_timestamps():
    first = {
        "body": f"REVIEW: CHANGES-REQUESTED\nreviewed-sha: {HEAD}",
        "user": {"login": "claude[bot]"},
    }
    second = {"body": f"REVIEW: APPROVE\nreviewed-sha: {HEAD}", "user": {"login": "claude[bot]"}}
    assert value("review", [first, second]) == "APPROVE"


def test_newer_comment_for_another_sha_does_not_win():
    mine = comment("test", "PASS", at="2026-11-30T09:00:00Z")
    other = comment("test", "FAIL", sha=OTHER, at="2026-11-30T11:00:00Z")
    assert value("test", [mine, other]) == "PASS"


@pytest.mark.parametrize(
    "kind,bad",
    [
        ("test", "ERROR"),
        ("test", "PASSED"),
        ("test", ""),
        ("review", "REQUEST-CHANGES"),
        ("review", "APPROVED"),
    ],
)
def test_unknown_value_from_trusted_author_exits_2(kind, bad):
    result = run(kind, [comment(kind, bad)])
    assert result.returncode == 2
    assert result.stdout == ""
    assert "not one of" in result.stderr


def test_unknown_value_from_untrusted_author_is_ignored():
    assert value("test", [comment("test", "ERROR", login="Mascotte33")]) is None


def test_empty_list_gives_null():
    assert value("test", []) is None
    assert value("review", []) is None


def test_paginated_ndjson_stream_is_read():
    raw = "\n".join(json.dumps(c) for c in (comment("test", "FAIL"), comment("test", "PASS")))
    result = run("test", None, raw=raw)
    assert json.loads(result.stdout) == {"value": "PASS"}


def test_empty_stdin_gives_null():
    assert json.loads(run("test", None, raw="").stdout) == {"value": None}


@pytest.mark.parametrize("argv", [["bogus", HEAD], ["test", ""], ["test"], []])
def test_bad_arguments_exit_2(argv):
    result = subprocess.run(  # noqa: S603 - fixed script path
        [sys.executable, str(SCRIPT), *argv],
        input="[]",
        capture_output=True,
        text=True,
        check=False,
    )
    assert result.returncode == 2
    assert result.stderr


def test_malformed_json_exits_2():
    assert run("test", None, raw="{not json").returncode == 2


def test_trusted_list_is_printed_for_shell_callers():
    result = subprocess.run(  # noqa: S603 - fixed script path
        [sys.executable, str(SCRIPT), "trusted"], capture_output=True, text=True, check=True
    )
    assert json.loads(result.stdout) == ["claude[bot]", "github-actions[bot]"]


def test_slurped_pages_are_read():
    pages = [[comment("test", "FAIL", at="2026-11-30T09:00:00Z")], [comment("test", "PASS")]]
    assert value("test", pages) == "PASS"


def test_newer_infra_on_the_same_sha_wins_over_pass():
    older = comment("test", "PASS", at="2026-11-30T09:00:00Z")
    newer = comment("test", "INFRA", at="2026-11-30T11:00:00Z")
    assert value("test", [older, newer]) == "INFRA"


@pytest.mark.parametrize("prefix", ["not-", "x", "my_"])
def test_marker_with_a_longer_name_is_ignored(prefix):
    c = {
        "body": f"FUNCTIONAL-TEST: PASS\n{prefix}tested-sha: {HEAD}",
        "user": {"login": "claude[bot]"},
    }
    assert value("test", [c]) is None


def reviewed(comments):
    result = subprocess.run(  # noqa: S603 - fixed script path
        [sys.executable, str(SCRIPT), "reviewed-sha"],
        input=json.dumps(comments),
        capture_output=True,
        text=True,
        check=True,
    )
    return json.loads(result.stdout)["value"]


def test_reviewed_sha_is_the_newest_trusted_marker():
    old = comment("review", "APPROVE", sha=HEAD, at="2026-11-30T09:00:00Z")
    new = comment("review", "APPROVE", sha=OTHER, at="2026-11-30T11:00:00Z")
    assert reviewed([new, old]) == OTHER


def test_reviewed_sha_ignores_untrusted_and_lookalike_markers():
    mine = comment("review", "APPROVE", sha=HEAD, at="2026-11-30T09:00:00Z")
    stranger = comment("review", "APPROVE", sha=OTHER, login="Mascotte33")
    fake = {
        "body": f"not-reviewed-sha: {OTHER}",
        "user": {"login": "claude[bot]"},
        "created_at": "2026-11-30T12:00:00Z",
    }
    assert reviewed([mine, stranger, fake]) == HEAD


def test_reviewed_sha_is_null_without_a_marker():
    assert reviewed([]) is None


BOM = b"\xef\xbb\xbf"


def run_bytes(argv, data):
    return subprocess.run(  # noqa: S603 - fixed script path
        [sys.executable, str(SCRIPT), *argv],
        input=data,
        capture_output=True,
        check=False,
    )


@pytest.mark.parametrize("encoding", [None, "cp1252"])
@pytest.mark.parametrize("kind,allowed", [("review", "APPROVE"), ("test", "PASS")])
def test_byte_order_mark_does_not_change_the_verdict(kind, allowed, encoding, monkeypatch):
    if encoding:
        monkeypatch.setenv("PYTHONIOENCODING", encoding)
    raw = json.dumps([comment(kind, f"{allowed} (zażółć)")], ensure_ascii=False).encode()
    for data in (raw, BOM + raw):
        result = run_bytes([kind, HEAD], data)
        assert result.returncode == 0, result.stderr
        assert json.loads(result.stdout) == {"value": allowed}


def test_byte_order_mark_does_not_change_the_reviewed_sha():
    result = run_bytes(["reviewed-sha"], BOM + json.dumps([comment("review", "APPROVE")]).encode())
    assert result.returncode == 0, result.stderr
    assert json.loads(result.stdout) == {"value": HEAD}


@pytest.mark.parametrize("data", [b"", BOM, BOM + b"\r\n"])
def test_empty_input_with_or_without_a_byte_order_mark_holds_no_verdict(data):
    result = run_bytes(["review", HEAD], data)
    assert result.returncode == 0, result.stderr
    assert json.loads(result.stdout) == {"value": None}


@pytest.mark.parametrize(
    "data",
    [b"{not json", BOM + b"{not json", BOM + BOM + b"[]", b"\xff\xfe[\x00]\x00", b'["\xb3"]'],
)
def test_malformed_bytes_are_refused(data):
    result = run_bytes(["review", HEAD], data)
    assert result.returncode == 2
    assert result.stdout == b""
    assert result.stderr.startswith(b"verdict.py: ")
