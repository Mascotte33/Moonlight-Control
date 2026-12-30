from __future__ import annotations

import re
import subprocess
from pathlib import Path

import pytest
from test_functional_phone_only_360 import other_channel_mentions, tracked_files

REPO = Path(__file__).resolve().parents[1]
SCANNED = [
    "docs/plan.md",
    "infra/ansible/roles/a/tasks/main.yml",
    "scripts/tool.sh",
    "src/mlc/module.py",
    "verify/features/żółw notes.md",
]


@pytest.fixture
def repo(tmp_path: Path) -> Path:
    for name in SCANNED:
        (tmp_path / name).parent.mkdir(parents=True, exist_ok=True)
        (tmp_path / name).write_text("clean")
    (tmp_path / ".gitignore").write_text((REPO / ".gitignore").read_text())
    git(tmp_path, "init", "-q")
    git(tmp_path, "add", ".")
    return tmp_path


def git(cwd: Path, *args: str) -> None:
    subprocess.run(["git", *args], cwd=cwd, check=True)  # noqa: S603, S607 - fixed argv, git on PATH


@pytest.mark.parametrize("name", SCANNED)
@pytest.mark.parametrize("word", ["Telegram", "discord", "SLACK", "ntfy"])
def test_a_channel_name_in_any_tracked_location_is_reported(repo, name, word) -> None:
    (repo / name).write_text(f"send to {word}")
    assert other_channel_mentions(repo) == [name]


def test_galaxy_collections_ignored_by_the_shipped_gitignore_are_not_scanned(repo) -> None:
    vendored = repo / "infra/ansible/.collections/ansible_collections/community/slack.py"
    vendored.parent.mkdir(parents=True)
    vendored.write_text("slack telegram")
    git(repo, "add", ".")
    assert other_channel_mentions(repo) == []


def test_a_tracked_file_deleted_from_disk_does_not_break_the_scan(repo) -> None:
    (repo / SCANNED[0]).unlink()
    (repo / SCANNED[-1]).write_text("slack")
    assert other_channel_mentions(repo) == [SCANNED[-1]]


def test_a_failing_git_call_is_an_error_not_an_empty_clean_scan(tmp_path, monkeypatch) -> None:
    monkeypatch.setenv("GIT_CEILING_DIRECTORIES", str(tmp_path.parent))
    with pytest.raises(subprocess.CalledProcessError):
        other_channel_mentions(tmp_path)


def test_the_real_scan_covers_every_folder() -> None:
    roots = {path.relative_to(REPO).parts[0] for path in tracked_files(REPO)}
    assert roots == {"docs", "src", "infra", "scripts", "verify"}


def test_hub_docs_stop_relay_socket_and_service_together_then_start_the_socket() -> None:
    text = (REPO / "verify" / "features" / "hub.md").read_text(encoding="utf-8")
    commands = re.findall(r"`(systemctl (?:stop|start|restart) [^`]*mlc-hub-relay[^`]*)`", text)
    assert commands == [
        "systemctl stop mlc-hub-relay.socket mlc-hub-relay.service",
        "systemctl start mlc-hub-relay.socket",
    ]
