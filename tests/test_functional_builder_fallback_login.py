import json
import os
import re
import subprocess
import time
import uuid
from pathlib import Path

import pytest
from postman_helpers import AGENTS, PWSH, READY_BODY, board, pr, usage
from test_functional_builder_continue import HARNESS, SCRIPT
from test_status_snapshot_needs_postman import WRAPPER

pytestmark = pytest.mark.skipif(PWSH is None, reason="pwsh not installed")

FAKE_TOKEN = f"sk-ant-oat01-planted_{uuid.uuid4().hex}"
TOKEN_AT = 1_700_000_000
HAS_TOKEN = f"token {TOKEN_AT}\n"
START = '{"type":"rate_limit_event",'
REFUSED_RESULT = (
    '{"duration_api_ms":0,"is_error":true,"num_turns":1,"subtype":"success",'
    '"api_error_status":401,"api_error_type":"authentication_error","type":"result",'
    '"result":"Failed to authenticate. API Error: 401 OAuth access token is invalid."}'
)
LIMIT_RESULT = (
    '{"type":"result","is_error":true,"api_error_status":429,"result":"usage_limit_reached"}'
)


def event(five=0.44, week=0.67, five_in=1800, week_in=5 * 86400, status="allowed"):
    now = int(time.time())
    info = {
        "status": status,
        "resetsAt": now + five_in,
        "rateLimitType": "five_hour",
        "overageStatus": "rejected",
        "overageDisabledReason": "org_level_disabled",
        "isUsingOverage": False,
        "unifiedWindows": {
            "five_hour": {"utilization": five, "resetsAt": now + five_in, "status": status},
            "seven_day": {"utilization": week, "resetsAt": now + week_in, "status": "allowed"},
        },
        "usageScopes": {"others": {}},
    }
    body = {"type": "rate_limit_event", "rate_limit_info": info}
    return json.dumps(body, separators=(",", ":")) + "\n"


def lines(data, name):
    f = data / name
    return f.read_text().splitlines() if f.exists() else []


def saved(state):
    return json.loads((state / "postman.json").read_text())


def store(state, **changes):
    (state / "postman.json").write_text(json.dumps({**saved(state), **changes}))


def having(inbox, word):
    return [m for m in inbox() if f"| {word} |" in m]


def ready(n=31):
    return board((n, "Ready", READY_BODY))


def limited_exit(seconds=7200, login=""):
    return f"13 1 limit:{int(time.time()) + seconds}{login}\n"


def test_limited_builder_restarts_on_the_fallback(stack):
    run, started, inbox, data, _, state, _ = stack
    run([], exits_txt=limited_exit(), token_txt=HAS_TOKEN, probe_txt=event())
    assert started() == ["13 0"]
    assert lines(data, "logins.txt") == ["13 fallback"]
    assert not saved(state)["pausedUntil"]
    assert not saved(state)["limited"]
    run([], board_json=ready())
    assert lines(data, "logins.txt") == ["13 fallback", "31 fallback"]
    assert len(having(inbox, "FALLBACK")) == 1
    assert having(inbox, "PAUSED") == []


def test_builders_held_by_a_pause_restart_once_the_token_file_appears(stack):
    run, started, _, data, _, state, _ = stack
    run([], exits_txt=limited_exit())
    assert started() == []
    run([], token_txt=HAS_TOKEN, probe_txt=event())
    assert lines(data, "logins.txt") == ["13 fallback"]
    assert not saved(state)["pausedUntil"]


def test_new_issue_and_fix_round_are_launched_on_the_fallback(stack):
    run, _, inbox, data, *_ = stack
    run(
        [pr(checks="FAILURE")],
        usage_txt=usage(status="rejected"),
        token_txt=HAS_TOKEN,
        probe_txt=event(),
        board_json=ready(),
    )
    assert sorted(lines(data, "logins.txt")) == ["13 fallback", "31 fallback"]
    assert len(lines(data, "probes.txt")) == 1
    assert len(having(inbox, "FALLBACK")) == 1


def test_merges_and_exits_go_on_while_only_main_is_limited(stack):
    run, _, inbox, data, _, state, _ = stack
    run(
        [pr(review="APPROVE", test="PASS")],
        usage_txt=usage(status="rejected"),
        exits_txt="40 0\n",
        token_txt=HAS_TOKEN,
        probe_txt=event(),
    )
    assert lines(data, "merged.txt") == ["15"]
    assert any("issue #40 | STALLED" in m for m in inbox())
    assert lines(data, "probes.txt") == []
    assert not saved(state)["pausedUntil"]


def test_main_is_used_again_after_its_reset(stack):
    run, _, inbox, data, _, state, _ = stack
    run([], exits_txt=limited_exit(), token_txt=HAS_TOKEN, probe_txt=event())
    store(state, logins={**saved(state)["logins"], "main": int(time.time()) - 5})
    run([], board_json=ready())
    assert lines(data, "logins.txt") == ["13 fallback", "31 main"]
    assert len(lines(data, "probes.txt")) == 1
    run([], board_json=ready(32), exits_txt=limited_exit())
    assert len(having(inbox, "FALLBACK")) == 2


@pytest.mark.parametrize("window", ["five", "week"])
@pytest.mark.parametrize(("used", "starts"), [(0.79, True), (0.80, False), (1, False)])
def test_fallback_starts_only_under_80_percent_in_both_windows(stack, window, used, starts):
    run, started, inbox, data, _, state, _ = stack
    probe = event(**{"five": 0.1, "week": 0.1, window: used})
    run([], exits_txt=limited_exit(), token_txt=HAS_TOKEN, probe_txt=probe)
    assert started() == (["13 0"] if starts else [])
    assert len(having(inbox, "PAUSED")) == (0 if starts else 1)
    if not starts:
        reset = json.loads(probe)["rate_limit_info"]["unifiedWindows"][
            {"five": "five_hour", "week": "seven_day"}[window]
        ]["resetsAt"]
        assert saved(state)["logins"]["fallback"] == reset


def test_fallback_over_the_cap_leaves_a_ready_issue_on_the_board(stack):
    run, started, inbox, data, *_ = stack
    run(
        [],
        usage_txt=usage(status="rejected"),
        token_txt=HAS_TOKEN,
        probe_txt=event(five=0.8),
        board_json=ready(),
    )
    run([])
    run([])
    assert started() == []
    assert not any("e686d272" in e for e in lines(data, "edits.txt"))
    assert len(having(inbox, "PAUSED")) == 1
    assert len(lines(data, "probes.txt")) == 1


def test_fix_round_refused_by_the_cap_is_kept_and_started_later(stack):
    run, started, _, data, _, state, _ = stack
    red = [pr(checks="FAILURE")]
    run(red, usage_txt=usage(status="rejected"), token_txt=HAS_TOKEN, probe_txt=event(five=0.9))
    assert started() == []
    assert saved(state)["limited"] == ["13"]
    past = int(time.time()) - 5
    store(state, pausedUntil=past, logins={**saved(state)["logins"], "main": past})
    run(red, usage_txt="")
    assert started() == ["13 1"]
    assert lines(data, "logins.txt") == ["13 main"]


@pytest.mark.parametrize(("fallback_in", "first"), [(1800, "fallback"), (9000, "main")])
def test_both_limited_pauses_until_the_earlier_reset_with_one_message(stack, fallback_in, first):
    run, started, inbox, data, _, state, _ = stack
    exits = limited_exit() + limited_exit(fallback_in, " fallback").replace("13", "14", 1)
    green = [pr(number=16, branch="claude/issue-16", review="APPROVE", test="PASS")]
    for _ in range(3):
        run(green, exits_txt=exits, token_txt=HAS_TOKEN, probe_txt=event())
        exits = ""
    db = saved(state)
    assert started() == []
    assert lines(data, "merged.txt") == []
    assert (
        db["pausedUntil"]
        == db["logins"][first]
        == min(db["logins"]["main"], db["logins"]["fallback"])
    )
    assert len(having(inbox, "PAUSED")) == 1
    past = int(time.time()) - 5
    store(state, pausedUntil=past, logins={**db["logins"], first: past})
    run([])
    assert sorted(lines(data, "logins.txt")) == [f"13 {first}", f"14 {first}"]


def test_limit_on_the_fallback_alone_restarts_on_main(stack):
    run, _, inbox, data, *_ = stack
    run([], exits_txt=limited_exit(login=" fallback"), token_txt=HAS_TOKEN)
    assert lines(data, "logins.txt") == ["13 main"]
    assert inbox() == []


def test_refused_probe_sends_one_message_and_pauses(stack):
    run, started, inbox, data, _, state, _ = stack
    run([], exits_txt=limited_exit(), token_txt=HAS_TOKEN, probe_txt="refused\n")
    for _ in range(2):
        run([])
    assert started() == []
    assert len(having(inbox, "FAILED")) == 1
    assert "fallback login was refused" in having(inbox, "FAILED")[0]
    assert len(having(inbox, "PAUSED")) == 1
    assert len(lines(data, "probes.txt")) == 1
    db = saved(state)
    assert db["pausedUntil"] == db["logins"]["main"]
    assert "13" not in db["issues"]
    run([], token_txt=f"token {TOKEN_AT + 60}\n", probe_txt=event())
    assert lines(data, "logins.txt") == ["13 fallback"]


def test_builder_refused_midway_is_no_crash_and_never_loops(stack):
    run, started, inbox, data, _, state, _ = stack
    run(
        [],
        usage_txt=usage(status="rejected"),
        exits_txt=f"13 1 refused:{TOKEN_AT + 10}\n",
        token_txt=HAS_TOKEN,
        probe_txt=event(),
    )
    run([])
    run([])
    assert started() == []
    assert len(having(inbox, "FAILED")) == 1
    assert "13" not in saved(state)["issues"]
    assert saved(state)["limited"] == ["13"]


def test_refusal_of_an_older_token_does_not_block_a_renewed_one(stack):
    run, _, inbox, data, *_ = stack
    run(
        [],
        usage_txt=usage(status="rejected"),
        exits_txt=f"13 1 refused:{TOKEN_AT - 10}\n",
        token_txt=HAS_TOKEN,
        probe_txt=event(),
    )
    assert lines(data, "logins.txt") == ["13 fallback"]
    assert having(inbox, "FAILED") == []


@pytest.mark.parametrize(
    "probe",
    [
        "",
        "not json\n",
        "[1,2]\n",
        START + '"rate_limit_info":{"status":"allowed"}}\n',
        START + '"rate_limit_info":{"unifiedWindows":{"five_hour":{"utilization":0.1}}}}\n',
        event(five="0.1"),
        event(five=None),
        event(week=None),
    ],
)
def test_unreadable_probe_starts_nothing_and_tells_once(stack, probe):
    run, started, inbox, data, _, state, _ = stack
    run([], exits_txt=limited_exit(), token_txt=HAS_TOKEN, probe_txt=probe)
    assert started() == []
    assert 800 < saved(state)["logins"]["fallback"] - time.time() <= 900
    past = int(time.time()) - 5
    store(state, pausedUntil=past, logins={**saved(state)["logins"], "fallback": past})
    run([])
    assert started() == []
    assert len(lines(data, "probes.txt")) == 2
    assert len(having(inbox, "PAUSED")) == 1
    assert "fallback could not be checked" in having(inbox, "PAUSED")[0]
    assert "both logins are limited" not in having(inbox, "PAUSED")[0]


def test_auditor_waits_while_main_is_limited(stack):
    run, started, *_ = stack
    text = usage(status="rejected", week_util=0.5, week_resets_in=10 * 3600)
    run([], usage_txt=text, token_txt=HAS_TOKEN, probe_txt=event())
    assert started() == []


def shell(name, home, path=None):
    result = subprocess.run(  # noqa: S603 - fixed argv
        ["/bin/bash", "-c", (AGENTS / name).read_text()],
        env={**os.environ, "HOME": str(home), "PATH": path or os.environ["PATH"]},
        capture_output=True,
        text=True,
        timeout=30,
    )
    assert result.returncode == 0, result.stderr
    return result.stdout.strip()


def plant(home, text=FAKE_TOKEN + "\n"):
    f = home / ".config" / "mlc" / "builder-fallback-token"
    f.parent.mkdir(parents=True)
    f.write_text(text)
    return f


def test_token_check_accepts_only_a_file_with_text(tmp_path):
    assert shell("fallback-token.sh", tmp_path) == ""
    f = plant(tmp_path, " \n")
    assert shell("fallback-token.sh", tmp_path) == ""
    f.write_text(FAKE_TOKEN)
    os.utime(f, (TOKEN_AT, TOKEN_AT))
    assert shell("fallback-token.sh", tmp_path) == f"token {TOKEN_AT}"
    f.unlink()
    f.mkdir()
    assert shell("fallback-token.sh", tmp_path) == ""


def test_exits_name_the_login_and_a_refused_token(tmp_path):
    rejected = event(status="rejected").strip()
    reset = json.loads(rejected)["rate_limit_info"]["resetsAt"]
    logs = {
        1: ["START 5 fallback --continue", rejected, LIMIT_RESULT],
        2: ["START 5 fallback", REFUSED_RESULT],
        3: ["START 5 main", REFUSED_RESULT],
        4: ["START 5 fallback", REFUSED_RESULT, "START 6 main --continue", rejected, LIMIT_RESULT],
        5: ["START 5 fallback", REFUSED_RESULT, "START 6 fallback --continue"],
    }
    for n, log in logs.items():
        (tmp_path / f"mlc-builder-{n}.exit").write_text("1\n")
        (tmp_path / f"mlc-builder-{n}.log").write_text("\n".join(log) + "\n")
    assert shell("read-exits.sh", tmp_path).splitlines() == [
        f"1 1 limit:{reset} fallback",
        "2 1 refused:5",
        "3 1",
        f"4 1 limit:{reset}",
        "5 1",
    ]


def test_usage_of_the_fallback_is_never_read_as_main(tmp_path):
    assert shell("read-usage.sh", tmp_path) == ""
    old, new = event(five=0.2).strip(), event(five=0.3).strip()
    fallback = event(five=1, status="rejected").strip()
    (tmp_path / "mlc-builder-1.log").write_text(f"START 1\n{old}\nSTART 2 main\n{new}\n")
    (tmp_path / "mlc-builder-2.log").write_text(f"START 3 fallback --continue\n{fallback}\n")
    assert shell("read-usage.sh", tmp_path) == new
    (tmp_path / "mlc-builder-3.log").write_text(f"{old}\n")
    assert shell("read-usage.sh", tmp_path) == old


def fake_bin(tmp_path, claude):
    bindir = tmp_path / "bin"
    bindir.mkdir()
    for name, body in {"git": "exit 0", "claude": claude}.items():
        f = bindir / name
        f.write_text(f"#!/bin/bash\n{body}\n")
        f.chmod(0o755)
    return f"{bindir}:{os.environ['PATH']}"


@pytest.mark.parametrize("answer", [REFUSED_RESULT, event().strip()])
def test_probe_uses_the_file_token_and_prints_no_token(tmp_path, answer):
    plant(tmp_path)
    (tmp_path / "answer").write_text(answer + "\n")
    path = fake_bin(
        tmp_path,
        f'printf "%s" "$CLAUDE_CODE_OAUTH_TOKEN" > {tmp_path}/env; '
        f'echo "$*" > {tmp_path}/argv; cat {tmp_path}/answer',
    )
    out = shell("probe-fallback.sh", tmp_path, path)
    assert out == ("refused" if answer == REFUSED_RESULT else answer)
    assert (tmp_path / "env").read_text() == FAKE_TOKEN
    assert "--max-turns 1 " in (tmp_path / "argv").read_text()
    assert FAKE_TOKEN not in (tmp_path / "argv").read_text()


def render(tmp_path, login):
    harness = tmp_path / "h.ps1"
    harness.write_text(HARNESS.replace("-Round $Round", f"-Round $Round -Login {login}"))
    capture = tmp_path / "cmd.txt"
    subprocess.run(  # noqa: S603 - fixed args, test harness
        [PWSH, "-NoProfile", "-File", str(harness), "7", str(SCRIPT), "0", ""],
        env={**os.environ, "CAPTURE": str(capture)},
        check=True,
    )
    return capture.read_text().strip().strip('"')


def launch(tmp_path, login, code=0):
    home = tmp_path / "home"
    (home / "moonlight-control").mkdir(parents=True)
    (home / "mlc-builder-7").mkdir()
    sessions = home / ".claude" / "projects" / "-root-mlc-builder-7"
    sessions.mkdir(parents=True)
    (sessions / "s.jsonl").write_text("{}")
    plant(home)
    path = fake_bin(
        tmp_path,
        f'printf "%s" "$CLAUDE_CODE_OAUTH_TOKEN" > {tmp_path}/env; echo "$*" > {tmp_path}/argv; '
        f"ps -ww -eo args > {tmp_path}/processes; env; env >&2; sleep 25 & exit {code}",
    )
    env = {k: v for k, v in os.environ.items() if k != "CLAUDE_CODE_OAUTH_TOKEN"}
    cmd = render(tmp_path, login).replace("~/", f"{home}/").replace("cd ~", f"cd {home}")
    result = subprocess.run(  # noqa: S603 - fixed args, test harness
        ["/bin/bash", "-c", cmd],
        env={**env, "PATH": path, "HOME": str(home)},
        check=False,
        timeout=15,
    )
    assert result.returncode == code
    assert (home / "mlc-builder-7.exit").read_text().strip() == str(code)
    return cmd, (home / "mlc-builder-7.log").read_text()


@pytest.mark.parametrize("code", [0, 3])
def test_fallback_launch_keeps_the_token_out_of_every_trace(tmp_path, code):
    cmd, log = launch(tmp_path, "fallback", code)
    assert re.match(r"START \d+ fallback --continue$", log.splitlines()[0])
    assert (tmp_path / "env").read_text() == FAKE_TOKEN
    assert log.count("CLAUDE_CODE_OAUTH_TOKEN=[fallback-token]") == 2
    assert f"{tmp_path}/bin/claude -p " in (tmp_path / "processes").read_text()
    for text in (cmd, log, *((tmp_path / n).read_text() for n in ("argv", "processes"))):
        assert FAKE_TOKEN not in text


def test_main_launch_sets_no_token(tmp_path):
    _, log = launch(tmp_path, "main")
    assert re.match(r"START \d+ main --continue$", log.splitlines()[0])
    assert (tmp_path / "env").read_text() == ""


def test_both_logins_run_claude_with_the_same_arguments(tmp_path):
    argv = []
    for login in ("main", "fallback"):
        (tmp_path / login).mkdir()
        launch(tmp_path / login, login)
        text = (tmp_path / login / "argv").read_text()
        argv.append(text.replace(str(tmp_path / login), ""))
    assert argv[0] == argv[1]
    assert "--settings" in argv[0]


def test_postman_never_handles_the_token_value(stack):
    run, _, inbox, data, scripts, state, env = stack
    plant(data)
    wsl = Path(env["PATH"].split(":")[0]) / "wsl.exe"
    real = f'export HOME="{data}"\ncase "$*" in *"echo token"*) eval "${{@: -1}}"; exit;; esac\n'
    wsl.write_text(wsl.read_text().replace("#!/bin/bash\n", "#!/bin/bash\n" + real, 1))
    result = run([], exits_txt=limited_exit(), probe_txt=event())
    assert lines(data, "logins.txt") == ["13 fallback"]
    texts = [result.stdout, result.stderr, *inbox(), *lines(data, "wsl-args.txt")]
    texts += [f.read_text() for f in state.rglob("*") if f.is_file()]
    texts += [f.read_text() for f in scripts.iterdir()]
    assert not [t for t in texts if FAKE_TOKEN in t]


def test_panel_says_builders_use_the_fallback(tmp_path):
    wrapper = tmp_path / "wrap.ps1"
    main = "logins = @{ main = [long]$PausedUntil }; openPrs"
    wrapper.write_text(WRAPPER.replace("pausedUntil = [long]$PausedUntil; openPrs", main))
    plan = tmp_path / "plan.md"
    plan.write_text("| 1 | Machine hardening |\n")
    argv = [PWSH, "-NoProfile", "-File", str(wrapper), str(AGENTS / "status-snapshot.ps1")]
    out = subprocess.run(  # noqa: S603 - fixed pwsh argv
        [*argv, str(plan), "4102444800"],
        capture_output=True,
        text=True,
        timeout=60,
        env={**os.environ, "LOCALAPPDATA": str(tmp_path)},
        check=True,
    )
    agents = json.loads(out.stdout)["agents"]
    task = next(a for a in agents if a["role"] == "postman")["task"]
    assert re.match(r"Main login limited until .*, builders use the fallback\. Watching 2 ", task)


def test_wsl_scripts_survive_the_windows_command_line_quoting(tmp_path):
    plant(tmp_path)
    allowed = event().strip()
    (tmp_path / "answer").write_text(allowed + "\n")
    path = fake_bin(tmp_path, f"cat {tmp_path}/answer")
    wsl = tmp_path / "bin" / "wsl.exe"
    wsl.write_text('#!/bin/bash\nshift 3\nexec "${@:1:3}" -c "${@: -1}"\n')
    wsl.chmod(0o755)
    (tmp_path / "mlc-builder-9.exit").write_text("1\n")
    (tmp_path / "mlc-builder-9.log").write_text(f"START 5 fallback\n{REFUSED_RESULT}\n")
    (tmp_path / "mlc-builder-8.log").write_text(f"START 5 main\n{allowed}\n")
    got = {}
    for name in ("read-usage.sh", "fallback-token.sh", "probe-fallback.sh", "read-exits.sh"):
        call = f"(& '{AGENTS}/invoke-wsl.ps1' (Get-Content '{AGENTS}/{name}' -Raw).Trim()).lines"
        out = subprocess.run(  # noqa: S603 - fixed argv
            [PWSH, "-NoProfile", "-Command", call],
            env={**os.environ, "HOME": str(tmp_path), "PATH": path},
            capture_output=True,
            text=True,
            timeout=60,
            check=True,
        )
        got[name] = out.stdout.strip()
    assert got["read-usage.sh"] == got["probe-fallback.sh"] == allowed
    assert re.fullmatch(r"token \d+", got["fallback-token.sh"])
    assert got["read-exits.sh"] == "9 1 refused:5"
