import json
import os
import subprocess

import pytest
from test_functional_postman import (
    GIT,
    PWSH,
    _checkout_msgs,
    _git,
    _postman_checkout,
    usage,
)
from test_functional_postman import stack as postman_stack

stack = postman_stack

pytestmark = pytest.mark.skipif(PWSH is None or GIT is None, reason="pwsh or git not installed")


def _postman(repo, state, env):
    return subprocess.run(  # noqa: S603 - fixed argv, stubbed tools
        [PWSH, "-NoProfile", "-File", str(repo / "scripts" / "agents" / "postman.ps1")]
        + ["-StateDir", str(state)],
        env=env,
        capture_output=True,
        text=True,
        timeout=120,
    )


def _db(state):
    return json.loads((state / "postman.json").read_text())


def _push_commit(tmp_path, name):
    other = tmp_path / "other"
    _git(other, "pull", "-q")
    (other / name).write_text(name)
    _git(other, "add", ".")
    _git(other, "-c", "user.name=t", "-c", "user.email=t@t", "commit", "-qm", name)
    _git(other, "push", "-q", "origin", "main")
    return _git(other, "rev-parse", "HEAD")


def test_fetch_outage_resets_after_a_clean_update_and_reports_again(stack, tmp_path):
    *_, scripts, state, env = stack
    repo, latest = _postman_checkout(tmp_path, scripts)
    good = _git(repo, "remote", "get-url", "origin")
    _git(repo, "remote", "set-url", "origin", str(tmp_path / "missing.git"))
    assert _postman(repo, state, env).returncode == 0
    assert _db(state)["checkoutFetchFailed"] is True
    _git(repo, "remote", "set-url", "origin", good)
    assert _postman(repo, state, env).returncode == 0
    assert _git(repo, "rev-parse", "HEAD") == latest
    assert _db(state)["checkoutFetchFailed"] is False
    _git(repo, "remote", "set-url", "origin", str(tmp_path / "missing.git"))
    _postman(repo, state, env)
    _postman(repo, state, env)
    msgs = _checkout_msgs(state)
    assert len(msgs) == 2
    assert all(m.startswith("postman | checkout | FAILED | git fetch failed: ") for m in msgs)


def test_clean_checkout_keeps_following_main_across_runs(stack, tmp_path):
    *_, scripts, state, env = stack
    repo, latest = _postman_checkout(tmp_path, scripts)
    _postman(repo, state, env)
    assert _git(repo, "rev-parse", "HEAD") == latest
    newer = _push_commit(tmp_path, "three.txt")
    _postman(repo, state, env)
    assert _git(repo, "rev-parse", "HEAD") == newer
    assert _db(state)["checkoutDirty"] is False
    assert _db(state)["checkoutFetchFailed"] is False
    assert _checkout_msgs(state) == []


def test_old_postman_json_without_checkout_flags_is_upgraded(stack, tmp_path):
    *_, scripts, state, env = stack
    repo, _ = _postman_checkout(tmp_path, scripts)
    (state / "postman.json").write_text(json.dumps({"issues": {}, "finished": []}))
    (repo / "wip.txt").write_text("x")
    assert _postman(repo, state, env).returncode == 0
    assert _db(state)["checkoutDirty"] is True
    assert _db(state)["checkoutFetchFailed"] is False


def test_dirty_flag_survives_a_usage_pause(stack, tmp_path):
    *_, data, scripts, state, env = stack
    repo, before = _postman_checkout(tmp_path, scripts)
    before = _git(repo, "rev-parse", "HEAD")
    (repo / "wip.txt").write_text("x")
    (data / "usage.txt").write_text(usage(status="rejected"))
    assert _postman(repo, state, env).returncode == 0
    assert _postman(repo, state, env).returncode == 0
    assert _git(repo, "rev-parse", "HEAD") == before
    assert len(_checkout_msgs(state)) == 1
    assert _db(state)["checkoutDirty"] is True


def test_dirty_flag_survives_a_github_outage(stack, tmp_path):
    *_, data, scripts, state, env = stack
    repo, _ = _postman_checkout(tmp_path, scripts)
    (repo / "wip.txt").write_text("x")
    (data / "gh-down").write_text("")
    assert _postman(repo, state, env).returncode == 1
    assert _postman(repo, state, env).returncode == 1
    assert len(_checkout_msgs(state)) == 1


def test_staged_and_modified_files_count_as_dirty(stack, tmp_path):
    *_, scripts, state, env = stack
    repo, _ = _postman_checkout(tmp_path, scripts)
    before = _git(repo, "rev-parse", "HEAD")
    target = repo / "scripts" / "agents" / "usage.ps1"
    target.write_text(target.read_text() + "\n")
    (repo / "staged.txt").write_text("s")
    _git(repo, "add", "staged.txt")
    _postman(repo, state, env)
    assert _git(repo, "rev-parse", "HEAD") == before
    assert (repo / "staged.txt").read_text() == "s"
    msgs = _checkout_msgs(state)
    assert len(msgs) == 1
    assert "dirty checkout, 2 files changed" in msgs[0]


def test_update_never_drops_local_changes_or_calls_wsl():
    from test_functional_postman import AGENTS

    text = (AGENTS / "update-checkout.ps1").read_text().lower()
    for banned in ("reset", "clean", "stash", "checkout -f", "--force", "wsl"):
        assert banned not in text


def test_checkout_reached_through_a_symlink_still_follows_main(stack, tmp_path):
    *_, scripts, state, env = stack
    repo, latest = _postman_checkout(tmp_path, scripts)
    link = tmp_path / "link"
    os.symlink(repo, link)
    assert _postman(link, state, env).returncode == 0
    assert _git(repo, "rev-parse", "HEAD") == latest


def _stub_git(env, body):
    from pathlib import Path

    stub = Path(env["PATH"].split(":")[0]) / "git"
    stub.write_text(f'#!/bin/bash\n{body}\nexec {GIT} "$@"\n')
    stub.chmod(0o755)


def test_switch_failure_reason_drops_token_and_is_capped(stack, tmp_path):
    *_, scripts, state, env = stack
    repo, _ = _postman_checkout(tmp_path, scripts)
    before = _git(repo, "rev-parse", "HEAD")
    long_tail = "y" * 400
    _stub_git(
        env,
        'if [ "$1" = switch ]; then '
        f'echo "fatal: https://ghp_tok3n@example.test/r.git {long_tail}" >&2; '
        "echo second-line-x-access-token:leak@h >&2; exit 1; fi",
    )
    assert _postman(repo, state, env).returncode == 0
    assert _git(repo, "rev-parse", "HEAD") == before
    msgs = _checkout_msgs(state)
    assert len(msgs) == 1
    reason = msgs[0].split(" | ", 3)[3].removesuffix(" |")
    assert reason.startswith("git switch failed: fatal: https://example.test/r.git ")
    assert "ghp_tok3n" not in msgs[0]
    assert "leak" not in msgs[0]
    assert len(reason) <= len("git switch failed: ") + 200
    assert _db(state)["checkoutSwitchFailed"] is True


def test_silent_switch_failure_reports_exit_code(stack, tmp_path):
    *_, scripts, state, env = stack
    repo, _ = _postman_checkout(tmp_path, scripts)
    _stub_git(env, 'if [ "$1" = switch ]; then exit 7; fi')
    _postman(repo, state, env)
    msgs = _checkout_msgs(state)
    assert len(msgs) == 1
    assert msgs[0].startswith("postman | checkout | FAILED | git switch failed: exit 7")


def test_fetch_then_switch_outages_each_report_once_and_all_flags_reset(stack, tmp_path):
    *_, scripts, state, env = stack
    repo, latest = _postman_checkout(tmp_path, scripts)
    good = _git(repo, "remote", "get-url", "origin")
    _git(repo, "remote", "set-url", "origin", str(tmp_path / "missing.git"))
    _postman(repo, state, env)
    _git(repo, "remote", "set-url", "origin", good)
    lock = repo / ".git" / "index.lock"
    lock.write_text("")
    _postman(repo, state, env)
    _postman(repo, state, env)
    db = _db(state)
    assert db["checkoutFetchFailed"] is True
    assert db["checkoutSwitchFailed"] is True
    msgs = _checkout_msgs(state)
    assert len(msgs) == 2
    assert "git fetch failed: " in msgs[0]
    assert "git switch failed: " in msgs[1]
    lock.unlink()
    _postman(repo, state, env)
    assert _git(repo, "rev-parse", "HEAD") == latest
    db = _db(state)
    assert (db["checkoutDirty"], db["checkoutFetchFailed"], db["checkoutSwitchFailed"]) == (
        False,
        False,
        False,
    )
    assert len(_checkout_msgs(state)) == 2


def test_switch_failure_does_not_stop_the_rest_of_the_run(stack, tmp_path):
    *_, data, scripts, state, env = stack
    repo, _ = _postman_checkout(tmp_path, scripts)
    (repo / ".git" / "index.lock").write_text("")
    (data / "gh-down").write_text("")
    assert _postman(repo, state, env).returncode == 1
    assert len(_checkout_msgs(state)) == 1


def test_checkout_in_a_subfolder_of_its_own_repo_is_left_alone(stack, tmp_path):
    *_, scripts, state, env = stack
    outer, _ = _postman_checkout(tmp_path, scripts)
    inner = outer / "sub"
    (inner / "scripts").mkdir(parents=True)
    import shutil

    shutil.copytree(outer / "scripts" / "agents", inner / "scripts" / "agents")
    before = _git(outer, "rev-parse", "HEAD")
    _postman(inner, state, env)
    assert _git(outer, "rev-parse", "HEAD") == before
    assert _checkout_msgs(state) == []
