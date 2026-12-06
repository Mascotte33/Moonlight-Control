import json
import shutil
import subprocess
from pathlib import Path

import pytest
from postman_helpers import (
    GIT,
    PWSH,
    _checkout_msgs,
    _git,
    _postman_checkout,
    pr,
)

pytestmark = pytest.mark.skipif(PWSH is None, reason="pwsh not installed")


def _run_postman(repo, state, env):
    subprocess.run(  # noqa: S603 - fixed argv, stubbed tools
        [
            PWSH,
            "-NoProfile",
            "-File",
            str(repo / "scripts" / "agents" / "postman.ps1"),
            "-StateDir",
            str(state),
        ],
        env=env,
        check=True,
        capture_output=True,
        timeout=120,
    )


def test_postman_moves_a_clean_detached_checkout_to_latest_main(stack, tmp_path):
    *_, scripts, state, env = stack
    repo, latest = _postman_checkout(tmp_path, scripts)
    _run_postman(repo, state, env)
    assert _git(repo, "rev-parse", "HEAD") == latest
    assert _checkout_msgs(state) == []


def test_postman_moves_a_clean_branch_checkout_to_detached_latest_main(stack, tmp_path):
    *_, scripts, state, env = stack
    repo, latest = _postman_checkout(tmp_path, scripts)
    _git(repo, "switch", "-q", "main")
    _run_postman(repo, state, env)
    assert _git(repo, "rev-parse", "HEAD") == latest
    assert (
        subprocess.run(  # noqa: S603 - fixed git argv in a temp repo
            [GIT, "-C", str(repo), "symbolic-ref", "-q", "HEAD"], capture_output=True
        ).returncode
        == 1
    )
    assert _checkout_msgs(state) == []


def test_postman_leaves_a_dirty_checkout_alone_and_reports_once(stack, tmp_path):
    *_, scripts, state, env = stack
    repo, _ = _postman_checkout(tmp_path, scripts)
    (repo / "wip.txt").write_text("x")
    before = _git(repo, "rev-parse", "HEAD")
    short = _git(repo, "rev-parse", "--short", "HEAD")
    _run_postman(repo, state, env)
    _run_postman(repo, state, env)
    assert _git(repo, "rev-parse", "HEAD") == before
    assert (repo / "wip.txt").read_text() == "x"
    assert _checkout_msgs(state) == [
        "postman | checkout | FAILED | dirty checkout, 1 files changed, "
        f"running {short} not origin/main |"
    ]
    assert json.loads((state / "postman.json").read_text())["checkoutDirty"] is True


def test_postman_dirty_spell_after_a_clean_update_reports_again(stack, tmp_path):
    *_, scripts, state, env = stack
    repo, latest = _postman_checkout(tmp_path, scripts)
    (repo / "wip.txt").write_text("x")
    _run_postman(repo, state, env)
    (repo / "wip.txt").unlink()
    _run_postman(repo, state, env)
    assert _git(repo, "rev-parse", "HEAD") == latest
    assert json.loads((state / "postman.json").read_text())["checkoutDirty"] is False
    (repo / "other.txt").write_text("y")
    _run_postman(repo, state, env)
    short = _git(repo, "rev-parse", "--short", "HEAD")
    msgs = _checkout_msgs(state)
    assert len(msgs) == 2
    assert f"dirty checkout, 1 files changed, running {short} not origin/main" in msgs[1]


def test_postman_keeps_checkout_when_origin_is_unreachable(stack, tmp_path):
    run, started, inbox, data, scripts, state, env = stack
    repo, _ = _postman_checkout(tmp_path, scripts)
    _git(repo, "remote", "set-url", "origin", str(tmp_path / "missing.git"))
    before = _git(repo, "rev-parse", "HEAD")
    (data / "prs.json").write_text(json.dumps([pr(review="APPROVE", test="PASS")]))
    _run_postman(repo, state, env)
    _run_postman(repo, state, env)
    assert _git(repo, "rev-parse", "HEAD") == before
    msgs = _checkout_msgs(state)
    assert len(msgs) == 1
    assert msgs[0].startswith("postman | checkout | FAILED | git fetch failed: ")
    assert "missing.git" in msgs[0]
    assert (data / "merged.txt").read_text().split() == ["15", "15"]


def test_postman_failed_switch_reports_once_then_resets(stack, tmp_path):
    *_, scripts, state, env = stack
    repo, latest = _postman_checkout(tmp_path, scripts)
    before = _git(repo, "rev-parse", "HEAD")
    lock = repo / ".git" / "index.lock"
    lock.write_text("")
    _run_postman(repo, state, env)
    _run_postman(repo, state, env)
    assert _git(repo, "rev-parse", "HEAD") == before
    msgs = _checkout_msgs(state)
    assert len(msgs) == 1
    assert msgs[0].startswith("postman | checkout | FAILED | git switch failed: ")
    lock.unlink()
    _run_postman(repo, state, env)
    assert _git(repo, "rev-parse", "HEAD") == latest
    assert json.loads((state / "postman.json").read_text())["checkoutSwitchFailed"] is False


def test_postman_fetch_failure_message_drops_url_credentials(stack, tmp_path):
    *_, scripts, state, env = stack
    repo, _ = _postman_checkout(tmp_path, scripts)
    bin_dir = Path(env["PATH"].split(":")[0])
    (bin_dir / "git").write_text(
        "#!/bin/bash\n"
        'if [ "$1" = fetch ]; then '
        "echo \"fatal: unable to access 'https://bot:s3cret@example.test/x.git/': refused\" >&2; "
        "exit 128; fi\n"
        f'exec {GIT} "$@"\n'
    )
    (bin_dir / "git").chmod(0o755)
    _run_postman(repo, state, env)
    msgs = _checkout_msgs(state)
    assert len(msgs) == 1
    assert "s3cret" not in msgs[0]
    assert "https://example.test/x.git/" in msgs[0]


def test_postman_never_touches_a_repo_it_is_only_nested_in(stack, tmp_path):
    *_, scripts, state, env = stack
    repo, _ = _postman_checkout(tmp_path, scripts)
    nested = repo / "nested"
    shutil.copytree(repo / "scripts", nested / "scripts")
    before = _git(repo, "rev-parse", "HEAD")
    _run_postman(nested, state, env)
    assert _git(repo, "rev-parse", "HEAD") == before
    assert _checkout_msgs(state) == []
