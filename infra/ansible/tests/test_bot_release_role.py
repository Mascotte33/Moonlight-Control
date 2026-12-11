import json
import subprocess
import sys
from pathlib import Path

import pytest
import yaml

ANSIBLE = Path(__file__).resolve().parents[1]
ROLE = ANSIBLE / "roles" / "bot_release"
BIN = Path(sys.executable).parent
GUARD = "Refuse an empty or unsafe ref"
STOP = "Stop the bot so its unit releases all inputs"
STOPPED = "Read that the bot is stopped"
PREVIOUS = "Record the previous release"
SWITCH = "Point the Moonlight symlink at the release atomically"
BUILD = "Check out the release and sync its environment"
RESOLVE = "Resolve the ref to a commit sha"


def load(relative: str):
    return yaml.safe_load((ROLE / relative).read_text())


def flat_tasks() -> list[dict]:
    tasks = []
    for entry in load("tasks/main.yml"):
        tasks.append(entry)
        tasks.extend(entry.get("block", []))
    return tasks


def task(name: str) -> dict:
    return next(t for t in flat_tasks() if t["name"] == name)


def names() -> list[str]:
    return [t["name"] for t in flat_tasks()]


def switch_block() -> dict:
    return next(t for t in load("tasks/main.yml") if "block" in t)


def guard_passes(ref: str, tmp_path: Path) -> bool:
    play = [{"hosts": "localhost", "gather_facts": False, "tasks": [task(GUARD)]}]
    playbook = tmp_path / "guard.yml"
    playbook.write_text(yaml.safe_dump(play))
    done = subprocess.run(  # noqa: S603 - fixed argv, no shell
        [
            str(BIN / "ansible-playbook"),
            "-i",
            "localhost,",
            "-c",
            "local",
            str(playbook),
            "-e",
            json.dumps({**load("defaults/main.yml"), "bot_release_ref": ref}),
        ],
        cwd=ANSIBLE,
        capture_output=True,
        text=True,
    )
    refused = "bot_release_ref must be a tag" in done.stdout + done.stderr
    assert refused or done.returncode == 0, done.stdout + done.stderr
    return done.returncode == 0


def test_defaults_need_a_ref_and_keep_three_releases():
    values = load("defaults/main.yml")
    assert values["bot_release_ref"] == ""
    assert values["bot_release_keep"] == 3
    assert values["bot_release_root"] == "{{ bot_release_home }}/moonlight-releases"
    assert values["bot_release_link"] == "{{ bot_release_home }}/Moonlight"
    assert values["bot_release_user"] == "{{ base_autologin_user | default('mascotte') }}"


def test_guard_runs_first_and_requires_a_ref():
    assert names()[:2] == ["Roll back to the previous release", GUARD]
    assert task("Roll back to the previous release")["when"] == "bot_release_rollback | bool"
    that = task(GUARD)["ansible.builtin.assert"]["that"]
    assert "bot_release_ref | length > 0" in that
    assert "not bot_release_repo.startswith('-')" in that
    assert "bot_release_keep | int >= 2" in that


@pytest.mark.parametrize("ref", ["v1.2.0", "main", "release/2026-12", "a" * 40, "5c4893d"])
def test_guard_accepts_tags_branches_and_shas(ref, tmp_path):
    assert guard_passes(ref, tmp_path)


@pytest.mark.parametrize(
    "ref",
    [
        "",
        "--upload-pack=touch /tmp/x",
        "-x",
        "v1 v2",
        "v1;reboot",
        "$(id)",
        "../../etc",
        "v1\n",
        " v1",
    ],
)
def test_guard_refuses_empty_option_like_and_shell_refs(ref, tmp_path):
    assert not guard_passes(ref, tmp_path)


def test_ref_is_resolved_to_a_full_sha_before_any_change():
    order = names()
    first_change = order.index("Create the releases directory")
    assert order.index(RESOLVE) < order.index("Refuse a ref that did not resolve to a full sha")
    assert order.index("Refuse a ref that did not resolve to a full sha") < first_change
    assert order.index("Refuse a Moonlight path that is not a symlink") < first_change
    assert task(RESOLVE)["changed_when"] is False
    check = task("Refuse a ref that did not resolve to a full sha")["ansible.builtin.assert"]
    assert check["that"] == ["bot_release_sha is match('^[0-9a-f]{40}$')"]


def test_git_never_reads_the_repo_or_ref_as_an_option():
    for name in (RESOLVE, BUILD):
        script = task(name)["ansible.builtin.command"]["argv"][6]
        assert 'fetch -q --depth 1 -- "$1"' in script


def test_release_is_built_with_uv_sync_frozen_once():
    command = task(BUILD)["ansible.builtin.command"]
    script = command["argv"][6]
    assert '"$4" sync --frozen;' in script
    assert script.rstrip().endswith('touch "$2/.git/mlc-release-ok"')
    assert command["creates"] == "{{ bot_release_dir }}/.git/mlc-release-ok"
    assert (
        load("vars/main.yml")["bot_release_dir"] == "{{ bot_release_root }}/{{ bot_release_sha }}"
    )


def test_git_and_uv_run_as_the_bot_user():
    for name in (RESOLVE, BUILD, SWITCH):
        argv = task(name)["ansible.builtin.command"]["argv"]
        assert argv[:4] == ["runuser", "-u", "{{ bot_release_user }}", "--"]


def test_switch_happens_only_when_the_link_points_elsewhere():
    assert switch_block()["when"] == (
        "bot_release_current.stat.lnk_source | default('') != bot_release_dir"
    )


def test_bot_is_stopped_through_its_unit_before_the_symlink_switches():
    block = [t["name"] for t in switch_block()["block"]]
    assert block.index(STOP) < block.index(STOPPED) < block.index(PREVIOUS) < block.index(SWITCH)
    argv = task(STOP)["ansible.builtin.command"]["argv"]
    assert argv[-3:] == ["--user", "stop", "{{ bot_release_service }}"]
    assert load("defaults/main.yml")["bot_release_service"] == "moonlight-bot"
    assert task(STOP)["failed_when"] == "bot_release_stop.rc not in [0, 5]"


def test_a_bot_still_running_after_the_stop_fails_the_switch():
    check = task(STOPPED)
    assert check["ansible.builtin.command"]["argv"][-2:] == [
        "is-active",
        "{{ bot_release_service }}",
    ]
    for state in ("active", "activating", "deactivating", "reloading"):
        assert f"'{state}'" in check["failed_when"]


def test_symlink_is_switched_by_ln_to_a_temp_name_then_rename():
    argv = task(SWITCH)["ansible.builtin.command"]["argv"]
    assert argv[6] == 'ln -sfn "$1" "$2"; mv -T "$2" "$3"'
    assert argv[8:] == [
        "{{ bot_release_dir }}",
        "{{ bot_release_link_tmp }}",
        "{{ bot_release_link }}",
    ]
    tmp = load("vars/main.yml")["bot_release_link_tmp"]
    assert tmp == "{{ bot_release_link | dirname }}/.{{ bot_release_link | basename }}.new"


def test_previous_sha_is_written_next_to_the_releases():
    copy = task(PREVIOUS)["ansible.builtin.copy"]
    assert copy["dest"] == "{{ bot_release_root }}/previous"
    assert copy["content"] == "{{ bot_release_old_sha }}\n"
    assert task(PREVIOUS)["when"] == "bot_release_current.stat.exists"


def test_pruning_keeps_the_current_and_previous_release():
    prune = task("Remove releases beyond the newest kept ones")
    protected = prune["vars"]["bot_release_protected"]
    assert protected[0] == "{{ bot_release_dir }}"
    assert "bot_release_previous_sha" in protected[1]
    assert prune["loop"] == (
        "{{ bot_release_others[bot_release_keep | int - bot_release_kept | length :] }}"
    )
    find = task("Find installed releases")["ansible.builtin.find"]
    assert find["patterns"] == ["^[0-9a-f]{40}$"]


def test_nothing_in_the_role_turns_live_on():
    for path in ROLE.rglob("*"):
        if path.is_file():
            assert "live" not in path.read_text().lower(), path
    assert "live" not in (ANSIBLE / "bot_release.yml").read_text().lower()


def test_role_never_starts_or_enables_a_service():
    for entry in flat_tasks():
        assert "ansible.builtin.systemd_service" not in entry
        assert "ansible.builtin.service" not in entry
        argv = entry.get("ansible.builtin.command", {}).get("argv", [])
        for word in ("start", "restart", "enable", "reload-or-restart"):
            assert word not in argv


def test_playbook_is_not_imported_by_site_yml():
    assert "bot_release" not in (ANSIBLE / "site.yml").read_text()


def test_syntax_check_passes():
    done = subprocess.run(  # noqa: S603 - fixed argv, no shell
        [str(BIN / "ansible-playbook"), "--syntax-check", "-i", "localhost,", "bot_release.yml"],
        cwd=ANSIBLE,
        capture_output=True,
        text=True,
    )
    assert done.returncode == 0, done.stdout + done.stderr
