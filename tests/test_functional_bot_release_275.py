import json
import os
import subprocess
import sys
from pathlib import Path

import pytest
import yaml

ANSIBLE = Path(__file__).resolve().parents[1] / "infra" / "ansible"
ROLE = ANSIBLE / "roles" / "bot_release"
BIN = Path(sys.executable).parent
BUILD = "Check out the release and sync its environment"
RESOLVE = "Resolve the ref to a commit sha"
PRUNE_TASKS = (
    "Read the previous release",
    "Find installed releases",
    "Remove releases beyond the newest kept ones",
)


def top_tasks() -> list[dict]:
    return yaml.safe_load((ROLE / "tasks" / "main.yml").read_text())


def all_tasks() -> list[dict]:
    tasks = []
    for entry in top_tasks():
        tasks.append(entry)
        tasks.extend(entry.get("block", []))
    return tasks


def by_name(name: str) -> dict:
    return next(t for t in all_tasks() if t["name"] == name)


def test_network_loss_before_the_switch_leaves_the_bot_running():
    order = [t["name"] for t in top_tasks()]
    switch = next(i for i, t in enumerate(top_tasks()) if "block" in t)
    assert order.index(RESOLVE) < switch
    assert order.index(BUILD) < switch
    for name in (RESOLVE, BUILD):
        t = by_name(name)
        assert "ignore_errors" not in t
        assert "failed_when" not in t
    assert not any("ignore_errors" in t for t in all_tasks())
    assert not any("rescue" in t or "always" in t for t in top_tasks())


def test_a_half_built_release_is_rebuilt_not_trusted():
    t = by_name(BUILD)
    script = t["ansible.builtin.command"]["argv"][6]
    steps = [s.strip() for s in script.split(";") if s.strip()]
    assert steps[0] == 'rm -rf "$2"'
    assert steps[-1] == 'touch "$2/.git/mlc-release-ok"'
    assert any("sync --frozen" in s for s in steps[:-1])
    assert t["ansible.builtin.command"]["argv"][4:6] == ["sh", "-ec"]
    assert t["ansible.builtin.command"]["creates"] == "{{ bot_release_dir }}/.git/mlc-release-ok"


def run_prune(
    tmp_path: Path, current: str, previous: str | None, ages: dict[str, int], keep: int = 3
) -> set[str]:
    root = tmp_path / "moonlight-releases"
    root.mkdir()
    for sha, age in ages.items():
        d = root / sha
        d.mkdir()
        os.utime(d, (1_700_000_000 - age, 1_700_000_000 - age))
    (root / "not-a-release").mkdir()
    if previous is not None:
        (root / "previous").write_text(previous + "\n")
    tasks = [by_name(n) for n in PRUNE_TASKS]
    play = [{"hosts": "localhost", "gather_facts": False, "tasks": tasks}]
    playbook = tmp_path / "prune.yml"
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
            json.dumps(
                {
                    "bot_release_root": str(root),
                    "bot_release_dir": str(root / current),
                    "bot_release_keep": keep,
                }
            ),
        ],
        capture_output=True,
        text=True,
        env={**os.environ, "ANSIBLE_LOCALHOST_WARNING": "False"},
    )
    assert done.returncode == 0, done.stdout + done.stderr
    return {p.name for p in root.iterdir()}


def sha(c: str) -> str:
    return c * 40


@pytest.mark.parametrize("keep", [2, 3])
def test_prune_keeps_oldest_current_and_previous(tmp_path, keep):
    ages = {sha(c): i * 100 for i, c in enumerate("abcdef")}
    current, previous = sha("f"), sha("e")
    left = run_prune(tmp_path, current, previous, ages, keep)
    releases = {n for n in left if len(n) == 40}
    assert current in releases
    assert previous in releases
    assert len(releases) == keep
    assert "previous" in left
    assert "not-a-release" in left


def test_prune_with_no_previous_file_keeps_current_and_newest(tmp_path):
    ages = {sha(c): i * 100 for i, c in enumerate("abcde")}
    left = run_prune(tmp_path, sha("e"), None, ages)
    assert {n for n in left if len(n) == 40} == {sha("e"), sha("a"), sha("b")}


def test_prune_with_garbage_previous_still_keeps_three(tmp_path):
    ages = {sha(c): i * 100 for i, c in enumerate("abcde")}
    left = run_prune(tmp_path, sha("c"), "not-a-sha", ages)
    assert {n for n in left if len(n) == 40} == {sha("c"), sha("a"), sha("b")}
