import json
import os
import subprocess
import sys
from pathlib import Path

import pytest
import yaml

REPO = Path(__file__).resolve().parents[1]
JOIN = REPO / "infra" / "ansible" / "roles" / "tailscale" / "tasks" / "join.yml"
PLAYBOOK_BIN = Path(sys.executable).parent / "ansible-playbook"


def join_tasks() -> list[dict]:
    return yaml.safe_load(JOIN.read_text())


def status_read() -> dict:
    return next(t for t in join_tasks() if t.get("register") == "tailscale_status_before")


def status_gate() -> dict:
    return next(
        t
        for t in join_tasks()
        if "ansible.builtin.assert" in t and "tailscale_status_before" in str(t)
    )


def mentions_from_json(task: dict) -> bool:
    return "from_json" in yaml.safe_dump(task)


def test_gate_sits_between_the_status_read_and_the_first_json_parse():
    names = [t["name"] for t in join_tasks()]
    read_at = names.index(status_read()["name"])
    gate_at = names.index(status_gate()["name"])
    first_parse = next(i for i, t in enumerate(join_tasks()) if mentions_from_json(t))
    assert read_at < gate_at < first_parse
    assert gate_at == read_at + 1


def test_gate_checks_the_same_condition_the_status_read_retries_on():
    assert status_read()["until"] == status_gate()["ansible.builtin.assert"]["that"][0]
    assert status_read()["failed_when"] is False


def test_gate_message_names_tailscaled_and_shows_its_stderr():
    gate = status_gate()["ansible.builtin.assert"]
    assert "tailscaled is not responding" in gate["fail_msg"]
    assert "tailscale_status_before.stderr" in gate["fail_msg"]
    assert "default(" in gate["fail_msg"]


def run_play(tmp_path: Path, tasks: list[dict], shim: str | None = None):
    bindir = tmp_path / "bin"
    bindir.mkdir(exist_ok=True)
    if shim is not None:
        tool = bindir / "tailscale"
        tool.write_text(shim)
        tool.chmod(0o755)
    play = [
        {
            "hosts": "localhost",
            "connection": "local",
            "gather_facts": False,
            "vars": {
                "ansible_python_interpreter": sys.executable,
                "tailscale_authkey": "",
                "tailscale_hostname": "laptop-test",
                "tailscale_tags": ["tag:moonlight"],
                "tailscale_login_server": "",
            },
            "environment": {"PATH": f"{bindir}:{os.environ['PATH']}"},
            "tasks": tasks,
        }
    ]
    playbook = tmp_path / "play.yml"
    playbook.write_text(yaml.safe_dump(play))
    return subprocess.run(  # noqa: S603
        [str(PLAYBOOK_BIN), "-i", "localhost,", str(playbook)],
        cwd=tmp_path,
        capture_output=True,
        text=True,
        timeout=120,
        env={
            **os.environ,
            "ANSIBLE_NOCOLOR": "1",
            "ANSIBLE_FORCE_COLOR": "0",
            "ANSIBLE_LOCAL_TEMP": str(tmp_path / "ansible-local"),
            "ANSIBLE_REMOTE_TEMP": str(tmp_path / "ansible-remote"),
            "ANSIBLE_HOME": str(tmp_path / "ansible-home"),
        },
    )


def gate_with_status(status: dict) -> list[dict]:
    first_parse = next(t for t in join_tasks() if mentions_from_json(t))
    probe = {
        "name": "Join decision",
        "ansible.builtin.debug": {"msg": "would join"},
        "when": first_parse["when"],
    }
    return [
        {"name": "Fake status", "ansible.builtin.set_fact": {"tailscale_status_before": status}},
        status_gate(),
        probe,
    ]


@pytest.mark.parametrize(
    "status",
    [
        {
            "stdout": "",
            "stderr": "failed to connect to local tailscaled; it doesn't appear to be running",
        },
        {"stdout": "", "stderr": ""},
        {"stdout": "", "rc": 2, "msg": "[Errno 2] No such file or directory: b'tailscale'"},
        {"stdout": "Warning: client version mismatch", "stderr": "dial unix: connection refused"},
    ],
    ids=["daemon-down", "silent", "no-stderr-key", "non-json-stdout"],
)
def test_unanswered_status_fails_with_the_clear_message_not_a_json_error(tmp_path, status):
    result = run_play(tmp_path, gate_with_status(status))
    output = result.stdout + result.stderr
    assert result.returncode != 0, output
    assert "tailscaled is not responding" in output
    assert status.get("stderr", "") in output
    assert "from_json" not in output
    assert "JSONDecodeError" not in output
    assert "would join" not in output


@pytest.mark.parametrize(
    ("backend", "joins"),
    [("Running", False), ("NeedsLogin", True), ("Stopped", True), ("NoState", True)],
)
def test_answered_status_passes_the_gate_and_decides_the_join(tmp_path, backend, joins):
    status = {"stdout": json.dumps({"BackendState": backend, "Self": {}}), "stderr": ""}
    result = run_play(tmp_path, gate_with_status(status))
    assert result.returncode == 0, result.stdout + result.stderr
    assert ("would join" in result.stdout) is joins


def counting_shim(state: Path, answer_on_call: int, backend: str) -> str:
    body = json.dumps({"BackendState": backend, "Self": {}})
    return (
        "#!/bin/sh\n"
        f"n=$(cat {state} 2>/dev/null || echo 0); n=$((n+1)); echo $n > {state}\n"
        f'if [ "$n" -lt {answer_on_call} ]; then\n'
        '  echo "failed to connect to local tailscaled" >&2; exit 1\n'
        "fi\n"
        f"echo '{body}'\n"
    )


def test_real_join_tasks_wait_for_a_slow_tailscaled_then_skip_join_when_running(tmp_path):
    calls = tmp_path / "calls"
    shim = counting_shim(calls, answer_on_call=3, backend="Running")
    result = run_play(tmp_path, [{"ansible.builtin.include_tasks": str(JOIN)}], shim=shim)
    output = result.stdout + result.stderr
    assert result.returncode == 0, output
    assert int(calls.read_text()) == 3
    assert "Require tailscaled to answer" in output
    assert "tailscale_authkey is empty" not in output
    assert "changed=0" in output


def test_real_join_tasks_reach_the_key_check_when_tailscaled_answers_logged_out(tmp_path):
    calls = tmp_path / "calls"
    shim = counting_shim(calls, answer_on_call=2, backend="NeedsLogin")
    result = run_play(tmp_path, [{"ansible.builtin.include_tasks": str(JOIN)}], shim=shim)
    output = result.stdout + result.stderr
    assert result.returncode != 0, output
    assert int(calls.read_text()) == 2
    assert "tailscaled is not responding" not in output
    assert "tailscale_authkey is empty" in output
