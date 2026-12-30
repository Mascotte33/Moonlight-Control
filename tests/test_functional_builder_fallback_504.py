import importlib.util
import json
import os
import subprocess
import time
from pathlib import Path

import pytest
from postman_helpers import AGENTS, PWSH, READY_BODY, ROOT, board, pr, usage
from test_functional_builder_fallback_login import (
    FAKE_TOKEN,
    HAS_TOKEN,
    TOKEN_AT,
    event,
    having,
    launch,
    limited_exit,
    lines,
    plant,
    saved,
    shell,
    store,
)
from test_status_snapshot_needs_postman import WRAPPER

pytestmark = pytest.mark.skipif(PWSH is None, reason="pwsh not installed")

FAR = 4102444800


def break_wsl(env, pattern, action):
    wsl = Path(env["PATH"].split(":")[0]) / "wsl.exe"
    text = wsl.read_text()
    wsl.write_text(
        text.replace("#!/bin/bash\n", f'#!/bin/bash\ncase "$*" in {pattern}) {action};; esac\n', 1)
    )
    return lambda: wsl.write_text(text)


@pytest.mark.parametrize("action", ["exit 1", "exec sleep 60"])
def test_failed_token_check_pauses_and_the_next_run_recovers(stack, action):
    run, started, inbox, data, _, state, env = stack
    heal = break_wsl(env, '*"echo token"*', action)
    run([], extra=("-WslTimeoutSec", "6"), exits_txt=limited_exit(), token_txt=HAS_TOKEN)
    assert started() == []
    assert saved(state)["limited"] == ["13"]
    assert saved(state)["pausedUntil"] > time.time()
    assert len(having(inbox, "PAUSED")) == 1
    heal()
    run([], probe_txt=event())
    assert lines(data, "logins.txt") == ["13 fallback"]


@pytest.mark.parametrize("action", ["exit 1", "exec sleep 60"])
def test_failed_probe_starts_nothing_and_keeps_the_builder(stack, action):
    run, started, inbox, data, _, state, env = stack
    heal = break_wsl(env, '*"claude -p ok"*', action)
    run([], extra=("-WslTimeoutSec", "6"), exits_txt=limited_exit(), token_txt=HAS_TOKEN)
    assert started() == []
    assert saved(state)["limited"] == ["13"]
    assert 800 < saved(state)["pausedUntil"] - time.time() <= 900
    assert len(having(inbox, "PAUSED")) == 1
    heal()
    past = int(time.time()) - 5
    store(state, pausedUntil=past, logins={**saved(state)["logins"], "fallback": past})
    run([], probe_txt=event())
    assert lines(data, "logins.txt") == ["13 fallback"]


def test_token_file_removed_while_main_is_limited_returns_to_the_plain_pause(stack):
    run, started, inbox, data, _, state, _ = stack
    run([], exits_txt=limited_exit(), token_txt=HAS_TOKEN, probe_txt=event())
    reset = saved(state)["logins"]["main"]
    item = board((31, "Ready", READY_BODY))
    for _ in range(2):
        run([], token_txt="", board_json=item)
    assert started() == ["13 0"]
    assert saved(state)["pausedUntil"] == reset
    assert len(having(inbox, "PAUSED")) == 1
    assert "builder hit the usage limit" in having(inbox, "PAUSED")[0]


def test_failed_exit_removal_sends_the_refusal_once_and_loses_no_builder(stack):
    run, started, inbox, data, _, state, _ = stack
    (data / "rm-fail").write_text("")
    refused = f"13 1\n14 1 refused:{TOKEN_AT + 10}\n"
    text = usage(status="rejected")
    run([], code=1, usage_txt=text, exits_txt=refused, token_txt=HAS_TOKEN, probe_txt=event())
    assert started() == []
    (data / "rm-fail").unlink()
    past = int(time.time()) - 5
    store(state, pausedUntil=past, logins={**saved(state)["logins"], "main": past})
    run([], usage_txt="", exits_txt=refused)
    assert sorted(lines(data, "logins.txt")) == ["13 main", "14 main"]
    assert len([m for m in having(inbox, "FAILED") if "fallback login was refused" in m]) == 1
    assert saved(state)["issues"]["13"]["crashes"] == 1
    assert "14" not in saved(state)["issues"]


def test_moonlight_builder_resumes_on_the_fallback(stack):
    run, _, _, data, *_ = stack
    exits = limited_exit().replace("13", "ml13", 1)
    run([], exits_txt=exits, token_txt=HAS_TOKEN, probe_txt=event())
    assert lines(data, "logins.txt") == ["13 fallback"]
    assert lines(data, "started.txt") == ["13 0 Mascotte33/Moonlight"]


def test_verdict_starts_a_fix_round_on_the_fallback_while_main_is_limited(stack):
    run, started, _, data, *_ = stack
    run(
        [pr(review="CHANGES-REQUESTED", test="PASS")],
        usage_txt=usage(status="rejected"),
        token_txt=HAS_TOKEN,
        probe_txt=event(),
    )
    assert started() == ["13 1"]
    assert lines(data, "logins.txt") == ["13 fallback"]


def test_cap_counts_only_windows_that_have_not_reset(stack):
    run, started, *_ = stack
    run([], exits_txt=limited_exit(), token_txt=HAS_TOKEN, probe_txt=event(five=0.95, five_in=-5))
    assert started() == ["13 0"]


def test_rejected_probe_without_windows_counts_as_limited(stack):
    run, started, _, _, _, state, _ = stack
    reset = int(time.time()) + 4000
    info = {"status": "rejected", "resetsAt": reset}
    probe = json.dumps({"type": "rate_limit_event", "rate_limit_info": info})
    run([], exits_txt=limited_exit(), token_txt=HAS_TOKEN, probe_txt=probe)
    assert started() == []
    assert saved(state)["pausedUntil"] == saved(state)["logins"]["fallback"] == reset


@pytest.mark.skipif(os.geteuid() == 0, reason="root reads every file")
def test_unreadable_token_file_counts_as_absent(tmp_path):
    f = plant(tmp_path)
    f.chmod(0)
    assert shell("fallback-token.sh", tmp_path) == ""


@pytest.mark.parametrize("login", ["main", "fallback"])
def test_log_readers_parse_the_start_line_a_real_launch_writes(tmp_path, login, monkeypatch):
    monkeypatch.syspath_prepend(str(ROOT / "scripts" / "ci"))
    launch(tmp_path, login)
    log = tmp_path / "home" / "mlc-builder-7.log"
    start = int(log.read_text().splitlines()[0].split()[1])
    spec = importlib.util.spec_from_file_location("round_context", AGENTS / "round-context.py")
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    assert module.session_starts(log) == [start]
    with log.open("a") as f:
        f.write('{"type":"result","num_turns":1}\n')
    status = shell("builder-status.sh", tmp_path / "home")
    assert f'RESULT 7 {{"logged_at":{start},' in status


@pytest.mark.parametrize(
    ("paused", "main", "word"),
    [
        (FAR, FAR, "Paused until "),
        (0, FAR, "Main login limited until "),
        (1_700_000_000, 1_700_000_000, "Watching 2 open PRs"),
        (0, 0, "Watching 2 open PRs"),
    ],
)
def test_panel_word_matches_each_login_state(tmp_path, paused, main, word):
    wrapper = tmp_path / "wrap.ps1"
    state = f"pausedUntil = [long]$PausedUntil; logins = @{{ main = [long]{main} }}; openPrs"
    wrapper.write_text(WRAPPER.replace("pausedUntil = [long]$PausedUntil; openPrs", state))
    plan = tmp_path / "plan.md"
    plan.write_text("| 1 | Machine hardening |\n")
    script = AGENTS / "status-snapshot.ps1"
    out = subprocess.run(  # noqa: S603 - fixed pwsh argv
        [PWSH, "-NoProfile", "-File", str(wrapper), str(script), str(plan), str(paused)],
        capture_output=True,
        text=True,
        timeout=60,
        env={**os.environ, "LOCALAPPDATA": str(tmp_path)},
        check=True,
    )
    agents = json.loads(out.stdout)["agents"]
    assert next(a for a in agents if a["role"] == "postman")["task"].startswith(word)


def test_no_token_value_is_committed():
    files = subprocess.run(
        ["git", "grep", "-lE", "sk-ant-oat01-[A-Za-z0-9_-]{20,}"],  # noqa: S607 - git from PATH
        cwd=ROOT,
        capture_output=True,
        text=True,
        check=False,
    )
    assert files.returncode == 1, files.stdout
    assert FAKE_TOKEN.startswith("sk-ant-oat01-")
