import re
import subprocess
from pathlib import Path

REPO = Path(__file__).resolve().parents[1]
SCANNED = (
    "src/",
    "infra/",
    "scripts/",
    "contract/",
    ".github/",
    ".claude/skills/",
    "dashboard/src/",
)
WILDCARDS = re.compile(r"0\.0\.0\.0|tcp://\*|INADDR_ANY|[\"']::[\"']|\[::\]")
SKIPPED_SUFFIXES = {".md", ".pyc", ".png", ".jpg", ".gpg"}


def scanned_files() -> list[Path]:
    tracked = subprocess.run(  # noqa: S603
        ["git", "ls-files", "--cached", "--others", "--exclude-standard"],  # noqa: S607
        cwd=REPO,
        capture_output=True,
        text=True,
        check=True,
    ).stdout.splitlines()
    return [
        REPO / name
        for name in tracked
        if name.startswith(SCANNED)
        and Path(name).suffix not in SKIPPED_SUFFIXES
        and (REPO / name).is_file()
    ]


def test_scan_covers_agent_and_ansible():
    names = {p.relative_to(REPO).as_posix() for p in scanned_files()}
    assert "src/mlc/agent/app.py" in names
    assert "infra/ansible/roles/tailscale/tasks/agent_bind.yml" in names


def test_no_wildcard_bind_anywhere():
    hits = [
        f"{path.relative_to(REPO)}:{n}: {line.strip()}"
        for path in scanned_files()
        for n, line in enumerate(path.read_text(errors="ignore").splitlines(), 1)
        if WILDCARDS.search(line)
    ]
    assert hits == []
