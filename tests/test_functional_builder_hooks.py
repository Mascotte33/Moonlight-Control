import json
import os
import re
import shutil
import stat
import subprocess
from pathlib import Path

import pytest
import yaml

ROOT = Path(__file__).resolve().parent.parent
LINT = ROOT / "scripts/hooks/lint-edited.sh"
STOP = ROOT / "scripts/hooks/stop-check.sh"


def _sh(*args, **kwargs):
    return subprocess.run(*args, **kwargs)  # noqa: S603, S607 - fixed argv, test-controlled paths


def _bare_bin(tmp_path):
    bare = tmp_path / "barebin"
    bare.mkdir(exist_ok=True)
    for tool in ("git", "bash", "python3", "seq", "tail"):
        link = bare / tool
        if not link.exists():
            link.symlink_to(shutil.which(tool))
    return bare


def _env(tmp_path, uv_script=None):
    bindir = tmp_path / "bin"
    bindir.mkdir(exist_ok=True)
    if uv_script is not None:
        uv = bindir / "uv"
        uv.write_text("#!/usr/bin/env bash\n" + uv_script)
        uv.chmod(uv.stat().st_mode | stat.S_IEXEC)
    path = f"{bindir}:/usr/bin:/bin" if uv_script is not None else str(_bare_bin(tmp_path))
    env = {k: v for k, v in os.environ.items() if k != "GITHUB_ACTIONS"}
    return {**env, "PATH": path}


def _run(script, tmp_path, env, stdin="", cwd=None):
    return _sh(
        ["/bin/bash", str(script)],
        input=stdin,
        capture_output=True,
        text=True,
        env=env,
        cwd=cwd or tmp_path,
    )


def _repo(tmp_path, with_py_change):
    remote = tmp_path / "remote.git"
    work = tmp_path / "work"
    _sh(["git", "init", "-q", "--bare", "-b", "main", str(remote)], check=True)
    _sh(["git", "clone", "-q", str(remote), str(work)], check=True, capture_output=True)
    g = ["git", "-c", "user.email=a@b", "-c", "user.name=t"]
    (work / "README").write_text("x")
    _sh([*g, "add", "."], cwd=work, check=True)
    _sh([*g, "commit", "-qm", "init"], cwd=work, check=True)
    _sh(["git", "push", "-q", "origin", "HEAD:main"], cwd=work, check=True, capture_output=True)
    _sh(["git", "checkout", "-q", "-b", "feat"], cwd=work, check=True)
    if with_py_change:
        (work / "a.py").write_text("x = 1\n")
        _sh([*g, "add", "."], cwd=work, check=True)
        _sh([*g, "commit", "-qm", "py"], cwd=work, check=True)
    return work


def test_lint_hook_noop_without_uv(tmp_path):
    r = _run(LINT, tmp_path, _env(tmp_path), json.dumps({"tool_input": {"file_path": "a.py"}}))
    assert r.returncode == 0


def test_lint_hook_ignores_non_python(tmp_path):
    env = _env(tmp_path, f"echo CALLED >> {tmp_path}/calls\n")
    r = _run(LINT, tmp_path, env, json.dumps({"tool_input": {"file_path": "a.md"}}))
    assert r.returncode == 0
    assert not (tmp_path / "calls").exists()


def test_lint_hook_survives_garbage_stdin(tmp_path):
    env = _env(tmp_path, "exit 0\n")
    assert _run(LINT, tmp_path, env, "not json").returncode == 0


def test_lint_hook_returns_2_when_ruff_check_fails(tmp_path):
    env = _env(
        tmp_path, 'if [[ "$*" == *"ruff check"* ]]; then echo E999 >&2; exit 1; fi\nexit 0\n'
    )
    r = _run(LINT, tmp_path, env, json.dumps({"tool_input": {"file_path": "a.py"}}))
    assert r.returncode == 2
    assert "E999" in r.stderr


def test_lint_hook_passes_on_clean_file(tmp_path):
    env = _env(tmp_path, "exit 0\n")
    r = _run(LINT, tmp_path, env, json.dumps({"tool_input": {"file_path": "a.py"}}))
    assert r.returncode == 0


def test_lint_hook_real_ruff_blocks_syntax_error(tmp_path):
    f = tmp_path / "bad.py"
    f.write_text("def (:\n")
    env = {**os.environ}
    r = _sh(
        ["bash", str(LINT)],
        input=json.dumps({"tool_input": {"file_path": str(f)}}),
        capture_output=True,
        text=True,
        env=env,
        cwd=ROOT,
    )
    assert r.returncode == 2


def test_stop_hook_noop_without_uv(tmp_path):
    assert _run(STOP, tmp_path, _env(tmp_path), cwd=_repo(tmp_path, True)).returncode == 0


def test_stop_hook_skips_when_no_python_changed(tmp_path):
    env = _env(tmp_path, f"echo CALLED >> {tmp_path}/calls\nexit 1\n")
    r = _run(STOP, tmp_path, env, cwd=_repo(tmp_path, False))
    assert r.returncode == 0
    assert not (tmp_path / "calls").exists()


def test_stop_hook_blocks_on_failing_tests_with_tail(tmp_path):
    body = (
        'if [[ "$*" == *pytest* ]]; then for i in $(seq 1 100); do echo line$i; done; exit 1; fi\n'
        "exit 0\n"
    )
    r = _run(STOP, tmp_path, _env(tmp_path, body), cwd=_repo(tmp_path, True))
    assert r.returncode == 2
    assert "line100" in r.stderr
    assert "line50\n" not in r.stderr


def test_stop_hook_blocks_on_failing_lint_before_tests(tmp_path):
    body = (
        'if [[ "$*" == *"ruff check"* ]]; then echo LINTFAIL; exit 1; fi\n'
        f'echo "$*" >> {tmp_path}/calls\nexit 0\n'
    )
    r = _run(STOP, tmp_path, _env(tmp_path, body), cwd=_repo(tmp_path, True))
    assert r.returncode == 2
    assert "LINTFAIL" in r.stderr
    assert not (tmp_path / "calls").exists()


def test_stop_hook_passes_when_all_green(tmp_path):
    r = _run(STOP, tmp_path, _env(tmp_path, "exit 0\n"), cwd=_repo(tmp_path, True))
    assert r.returncode == 0


def test_stop_hook_detects_untracked_python_files(tmp_path):
    work = _repo(tmp_path, False)
    (work / "new.py").write_text("x=1\n")
    assert _run(STOP, tmp_path, _env(tmp_path, "exit 1\n"), cwd=work).returncode == 2


@pytest.mark.parametrize("untracked", ["uv.lock", "other/new.py"])
def test_stop_hook_detects_untracked_root_relative_paths_from_subdirectory(tmp_path, untracked):
    work = _repo(tmp_path, False)
    (work / "sub").mkdir()
    (work / untracked).parent.mkdir(exist_ok=True)
    (work / untracked).write_text("x=1\n")
    r = _run(STOP, tmp_path, _env(tmp_path, "exit 1\n"), cwd=work / "sub")
    assert r.returncode == 2


def test_stop_hook_runs_checks_from_repo_root_when_started_in_subdirectory(tmp_path):
    work = _repo(tmp_path, True)
    (work / "sub").mkdir()
    pwd_log = tmp_path / "pwd"
    env = _env(tmp_path, f"pwd -P >> {pwd_log}\nexit 0\n")
    r = _run(STOP, tmp_path, env, cwd=work / "sub")
    assert r.returncode == 0
    assert set(pwd_log.read_text().split()) == {str(work.resolve())}


def test_stop_hook_ignores_untracked_non_python_from_subdirectory(tmp_path):
    work = _repo(tmp_path, False)
    (work / "sub").mkdir()
    (work / "notes.txt").write_text("x")
    r = _run(STOP, tmp_path, _env(tmp_path, "exit 1\n"), cwd=work / "sub")
    assert r.returncode == 0


def test_stop_hook_detects_uv_lock_change(tmp_path):
    work = _repo(tmp_path, False)
    (work / "uv.lock").write_text("v1\n")
    assert _run(STOP, tmp_path, _env(tmp_path, "exit 1\n"), cwd=work).returncode == 2


@pytest.mark.parametrize(("flag", "code"), [("true", 0), ("false", 2)])
def test_stop_hook_honours_stop_hook_active(tmp_path, flag, code):
    work = _repo(tmp_path, True)
    r = _run(
        STOP,
        tmp_path,
        _env(tmp_path, "exit 1\n"),
        stdin=json.dumps({"stop_hook_active": flag == "true"}),
        cwd=work,
    )
    assert r.returncode == code
    assert ("stop_hook_active" in r.stderr) == (flag == "true")


def test_stop_hook_detects_staged_python_changes(tmp_path):
    work = _repo(tmp_path, False)
    (work / "tracked.py").write_text("x=1\n")
    _sh(["git", "add", "tracked.py"], cwd=work, check=True)
    r = _run(STOP, tmp_path, _env(tmp_path, "exit 1\n"), cwd=work)
    assert r.returncode == 2


def test_stop_hook_deselects_udevadm_test_only_when_unsupported(tmp_path):
    work = _repo(tmp_path, True)
    log = tmp_path / "args"
    body = f'echo "$*" >> {log}\nexit 0\n'
    env = _env(tmp_path, body)
    (tmp_path / "bin" / "udevadm").write_text("#!/bin/sh\nexit 1\n")
    (tmp_path / "bin" / "udevadm").chmod(0o755)
    _run(STOP, tmp_path, env, cwd=work)
    assert "not udevadm_verify" in log.read_text()
    log.unlink()
    (tmp_path / "bin" / "udevadm").write_text("#!/bin/sh\nexit 0\n")
    _run(STOP, tmp_path, env, cwd=work)
    assert "udevadm_verify" not in log.read_text()


def test_settings_wire_both_hooks_to_existing_scripts():
    cfg = json.loads((ROOT / ".claude/settings.json").read_text())
    post = cfg["hooks"]["PostToolUse"][0]
    assert post["matcher"] == "Edit|Write"
    stop = cfg["hooks"]["Stop"][0]["hooks"][0]
    for h in (post["hooks"][0], stop):
        script = h["command"].split()[-1].replace('"$CLAUDE_PROJECT_DIR"/', "")
        assert h["command"].startswith('bash "$CLAUDE_PROJECT_DIR"/')
        assert (ROOT / script).is_file()
    assert "|| true" not in LINT.read_text() + STOP.read_text()


@pytest.mark.parametrize("script", [LINT, STOP])
def test_hook_scripts_do_not_bind_all_interfaces(script):
    text = script.read_text()
    assert "0.0.0" + ".0" not in text


def test_stop_hook_skips_in_github_actions_even_when_tests_fail(tmp_path):
    body = 'if [[ "$*" == *pytest* ]]; then echo red; exit 1; fi\nexit 0\n'
    env = {**_env(tmp_path, body), "GITHUB_ACTIONS": "true"}
    r = _run(STOP, tmp_path, env, cwd=_repo(tmp_path, True))
    assert r.returncode == 0
    assert "red" not in r.stderr


def _ci_suite():
    ci = yaml.safe_load((ROOT / ".github/workflows/ci.yml").read_text())
    runs = [s.get("run", "") for s in ci["jobs"]["python-tests"]["steps"]]
    return [r for r in runs if r.startswith("uv run ")]


def test_stop_hook_runs_exactly_the_ci_suite_commands(tmp_path):
    log = tmp_path / "args"
    env = _env(tmp_path, f'echo "uv $*" >> {log}\nexit 0\n')
    udevadm = tmp_path / "bin" / "udevadm"
    udevadm.write_text("#!/bin/sh\nexit 0\n")
    udevadm.chmod(0o755)
    r = _run(STOP, tmp_path, env, cwd=_repo(tmp_path, True))
    assert r.returncode == 0
    assert log.read_text().splitlines() == _ci_suite()


def test_builder_prompt_names_exactly_the_ci_suite_commands():
    script = (ROOT / "scripts/agents/start-builder.ps1").read_text()
    line = next(x for x in script.splitlines() if x.startswith("$newest, $every, $suite ="))
    own_repo_suite = re.findall(r'"([^"]*)"', line.split("else", 1)[1])[-1]
    assert own_repo_suite.split(" && ") == _ci_suite()
