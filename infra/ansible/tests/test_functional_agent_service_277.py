import json
import os
import subprocess
import sys
from pathlib import Path

import pytest
import yaml

from mlc.agent.auth import load_token
from mlc.agent.bind import allowed_bind_host

ANSIBLE = Path(__file__).resolve().parents[1]
ROLE = ANSIBLE / "roles" / "agent_service"
BIN = Path(sys.executable).parent
OLD = "1" * 40
NEW = "2" * 40
TOKEN = "f" * 64


def play(tmp_path: Path, tasks: list[dict], extra_vars: dict, tailscale_ip: str = "100.100.7.7"):
    fake = tmp_path / "bin"
    fake.mkdir(exist_ok=True)
    (fake / "tailscale").write_text(f"#!/bin/sh\nprintf '%s\\n' '{tailscale_ip}'\n")
    (fake / "tailscale").chmod(0o755)
    releases = tmp_path / "mlc-releases"
    book = tmp_path / "play.yml"
    book.write_text(
        yaml.safe_dump(
            [
                {
                    "name": "agent_service functional",
                    "hosts": "localhost",
                    "gather_facts": False,
                    "vars_files": [str(ROLE / "defaults" / "main.yml")],
                    "vars": {
                        "agent_service_releases": str(releases),
                        "agent_service_current": str(releases / "current"),
                        "agent_service_previous": str(releases / "previous"),
                    },
                    "tasks": tasks,
                    "handlers": [
                        {"name": "Restart the agent", "ansible.builtin.debug": {"msg": "RESTART"}}
                    ],
                }
            ]
        )
    )
    env = {
        **os.environ,
        "PATH": f"{fake}:{BIN}:{os.environ['PATH']}",
        "ANSIBLE_CONFIG": str(ANSIBLE / "ansible.cfg"),
    }
    return subprocess.run(  # noqa: S603 - fixed argv, no shell
        [
            str(BIN / "ansible-playbook"),
            "-i",
            "localhost,",
            "-c",
            "local",
            "-e",
            json.dumps(extra_vars),
            str(book),
        ],
        cwd=tmp_path,
        capture_output=True,
        text=True,
        env=env,
    )


def release(tmp_path: Path, sha: str) -> Path:
    path = tmp_path / "mlc-releases" / sha
    (path / ".venv" / "bin").mkdir(parents=True, exist_ok=True)
    (path / ".venv" / "bin" / "mlc-agent").write_text("")
    return path


def switch(tmp_path: Path, sha: str):
    release(tmp_path, sha)
    return play(
        tmp_path,
        [{"ansible.builtin.import_tasks": str(ROLE / "tasks" / "switch.yml")}],
        {"agent_service_ref": sha},
    )


def rollback(tmp_path: Path):
    return play(
        tmp_path,
        [{"ansible.builtin.import_tasks": str(ROLE / "tasks" / "rollback.yml")}],
        {"agent_rollback": True},
    )


def links(tmp_path: Path) -> tuple[str | None, str | None]:
    root = tmp_path / "mlc-releases"
    return tuple(
        Path(os.readlink(root / name)).name if (root / name).is_symlink() else None
        for name in ("current", "previous")
    )


def changed(done) -> int:
    recap = done.stdout.rsplit("PLAY RECAP", 1)[1]
    return int(recap.split("changed=")[1].split()[0])


def test_install_upgrade_rerun_and_two_rollbacks_move_the_links_and_restart(tmp_path):
    first = switch(tmp_path, OLD)
    assert first.returncode == 0, first.stdout
    assert links(tmp_path) == (OLD, None)
    assert "RESTART" in first.stdout

    upgrade = switch(tmp_path, NEW)
    assert upgrade.returncode == 0, upgrade.stdout
    assert links(tmp_path) == (NEW, OLD)
    assert "RESTART" in upgrade.stdout

    rerun = switch(tmp_path, NEW)
    assert rerun.returncode == 0, rerun.stdout
    assert changed(rerun) == 0
    assert "RESTART" not in rerun.stdout
    assert links(tmp_path) == (NEW, OLD)

    back = rollback(tmp_path)
    assert back.returncode == 0, back.stdout
    assert links(tmp_path) == (OLD, NEW)
    assert "RESTART" in back.stdout

    again = rollback(tmp_path)
    assert again.returncode == 0, again.stdout
    assert links(tmp_path) == (NEW, OLD)
    assert not list((tmp_path / "mlc-releases").glob("*.next"))


def test_rollback_with_only_one_release_installed_refuses_and_changes_nothing(tmp_path):
    assert switch(tmp_path, OLD).returncode == 0
    done = rollback(tmp_path)
    assert done.returncode != 0
    assert "no installed previous release" in done.stdout
    assert "RESTART" not in done.stdout
    assert links(tmp_path) == (OLD, None)


def test_rollback_to_a_deleted_previous_release_refuses_and_keeps_current(tmp_path):
    assert switch(tmp_path, OLD).returncode == 0
    assert switch(tmp_path, NEW).returncode == 0
    (tmp_path / "mlc-releases" / OLD / ".venv" / "bin" / "mlc-agent").unlink()
    done = rollback(tmp_path)
    assert done.returncode != 0
    assert "RESTART" not in done.stdout
    assert links(tmp_path) == (NEW, OLD)


def test_redeploying_the_previous_sha_keeps_the_replaced_one_as_previous(tmp_path):
    assert switch(tmp_path, OLD).returncode == 0
    assert switch(tmp_path, NEW).returncode == 0
    assert switch(tmp_path, OLD).returncode == 0
    assert links(tmp_path) == (OLD, NEW)


@pytest.mark.parametrize(
    "tailscale_ip",
    [
        "100.64.0.0",
        "100.64.0.1",
        "100.100.7.7",
        "100.127.255.255",
        "100.63.255.255",
        "100.128.0.0",
        "100.200.1.1",
        "101.100.7.7",
        "127.0.0.1",
        "10.0.0.5",
        "",
        " ",
        "fd7a:115c:a1e0::1",
        "100.100.7.7/32",
    ],
)
def test_every_address_the_role_writes_is_one_the_agent_binds_to(tmp_path, tailscale_ip):
    done = play(
        tmp_path,
        [
            {"ansible.builtin.import_tasks": str(ROLE / "tasks" / "bind.yml")},
            {"ansible.builtin.debug": {"msg": "BIND={{ agent_service_bind_address }}"}},
        ],
        {"agent_service_bind": "tailscale"},
        tailscale_ip,
    )
    if done.returncode != 0:
        assert "BIND=" not in done.stdout
        return
    written = done.stdout.split('"msg": "BIND=')[1].split('"')[0]
    assert allowed_bind_host(written) == written
    assert written == tailscale_ip


@pytest.mark.parametrize(
    "token",
    [TOKEN, "!" * 32, "~" * 32, "a" * 31, "a" * 31 + "\t", "a" * 31 + "\x7f", "é" * 32],
)
def test_every_token_the_role_accepts_is_one_the_agent_accepts(tmp_path, token):
    done = play(
        tmp_path,
        [{"ansible.builtin.import_tasks": str(ROLE / "tasks" / "token.yml")}],
        {"vault_mlc_agent_token": token},
    )
    assert token not in done.stdout + done.stderr
    if done.returncode == 0:
        assert load_token({"MLC_TOKEN": token}) == token


def test_env_file_starts_an_agent_with_the_bind_and_token_it_was_given():
    import jinja2

    text = (
        jinja2.Environment(undefined=jinja2.StrictUndefined, autoescape=False)  # noqa: S701 - renders an env file, not HTML
        .from_string((ROLE / "templates" / "mlc-agent.env.j2").read_text())
        .render(
            agent_service_bind_address="100.100.7.7",
            agent_service_port=8787,
            agent_service_token=TOKEN,
        )
    )
    env = dict(line.split("=", 1) for line in text.splitlines() if line)
    assert allowed_bind_host(env["MLC_BIND"]) == "100.100.7.7"
    assert load_token(env) == TOKEN
    assert int(env["MLC_PORT"]) == 8787
    unit = (ROLE / "templates" / "mlc-agent.service.j2").read_text()
    assert "Environment=" not in unit.replace("EnvironmentFile=", "")
