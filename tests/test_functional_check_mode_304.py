import json
import os
import subprocess
import sys
from pathlib import Path

import pytest
import yaml

ROLES = Path(__file__).resolve().parents[1] / "infra" / "ansible" / "roles"
BIN = Path(sys.executable).parent
FILES = [
    ROLES / "agent_service" / "tasks" / name
    for name in ("bind.yml", "release.yml", "unit.yml", "main.yml")
] + [ROLES / "bot_release" / "tasks" / "main.yml"]
READ_ONLY = {
    "Read the laptop's Tailscale IPv4 address": "tailscale ip -4",
    "Resolve the ref to a commit sha": "rev-parse",
}
SKIPPED = {
    "Download the pinned uv",
    "Unpack the pinned uv",
    "Install the release's locked dependencies",
    "Enable the agent in the user's default target",
}
CHECK_SKIP = "not ansible_check_mode"


def tasks() -> list[dict]:
    found = []
    for path in FILES:
        if not path.exists():
            continue
        pending = list(yaml.safe_load(path.read_text()) or [])
        while pending:
            task = pending.pop(0)
            found.append(task)
            for key in ("block", "rescue", "always"):
                pending.extend(task.get(key, []))
    return found


def when(task: dict) -> list[str]:
    value = task.get("when", [])
    return [value] if isinstance(value, str) else list(value)


def test_only_the_read_only_lookups_run_in_check_mode():
    forced = {t["name"]: t for t in tasks() if t.get("check_mode") is False}
    assert set(forced) == set(READ_ONLY)
    for name, marker in READ_ONLY.items():
        task = forced[name]
        assert task["changed_when"] is False
        assert marker in json.dumps(task["ansible.builtin.command"])


def test_resolve_cleans_its_temp_dir_and_writes_nowhere_else():
    task = next(t for t in tasks() if t["name"] == "Resolve the ref to a commit sha")
    script = task["ansible.builtin.command"]["argv"][6]
    assert "trap 'rm -rf \"$tmp\"' EXIT" in script
    assert script.count('git -C "$tmp"') == 3
    assert task["ansible.builtin.command"]["argv"][:3] == [
        "runuser",
        "-u",
        "{{ bot_release_user }}",
    ]


def test_check_mode_skips_only_the_steps_that_need_an_earlier_write():
    skipped = {t["name"] for t in tasks() if CHECK_SKIP in when(t)}
    assert skipped == SKIPPED


def test_no_guard_or_stop_step_is_skipped_in_check_mode():
    for task in tasks():
        guarded = "ansible.builtin.assert" in task or task["name"].startswith(
            ("Refuse", "Require", "Stop")
        )
        if guarded:
            assert not any("check_mode" in w for w in when(task)), task["name"]
            assert "check_mode" not in task, task["name"]


def bind_play(tmp_path: Path, address: str) -> subprocess.CompletedProcess:
    fake = tmp_path / "bin"
    fake.mkdir()
    tool = fake / "tailscale"
    tool.write_text(f"#!/bin/sh\nprintf '%s\\n' '{address}'\n")
    tool.chmod(0o755)
    play = tmp_path / "play.yml"
    play.write_text(
        yaml.safe_dump(
            [
                {
                    "hosts": "localhost",
                    "gather_facts": False,
                    "vars": {"agent_service_bind": "tailscale"},
                    "tasks": [
                        {
                            "ansible.builtin.include_tasks": str(
                                ROLES / "agent_service" / "tasks" / "bind.yml"
                            )
                        },
                        {
                            "ansible.builtin.debug": {
                                "msg": "BOUND={{ agent_service_bind_address }}"
                            }
                        },
                    ],
                }
            ]
        )
    )
    env = {**os.environ, "PATH": f"{fake}:{BIN}:{os.environ['PATH']}", "ANSIBLE_NOCOLOR": "1"}
    return subprocess.run(  # noqa: S603 - fixed argv built from repo paths
        [str(BIN / "ansible-playbook"), "-i", "localhost,", "-c", "local", "--check", str(play)],
        capture_output=True,
        text=True,
        env=env,
        timeout=90,
    )


@pytest.mark.parametrize(
    "address",
    [
        "0.0.0.0",  # noqa: S104 - the refused address under test
        "",
        "192.168.1.5",
        "100.128.0.1",
    ],
)
def test_check_mode_still_refuses_a_bad_bind(tmp_path, address):
    done = bind_play(tmp_path, address)
    assert done.returncode != 0
    assert f"refusing to bind the agent to '{address}'" in done.stdout
    assert "BOUND=" not in done.stdout


def test_check_mode_reads_the_real_tailscale_ip(tmp_path):
    done = bind_play(tmp_path, "100.101.102.103")
    assert done.returncode == 0, done.stdout + done.stderr
    assert "BOUND=100.101.102.103" in done.stdout
