import importlib.util
import json
import subprocess
import tempfile
from pathlib import Path

from phase import PHASE_STARTS, phase_of

IDENTITY = (
    "-c",
    "user.name=phase-close",
    "-c",
    "user.email=actions@users.noreply.github.com",
)


def git(root, *args):
    subprocess.run(["git", "-C", str(root), *args], check=True)  # noqa: S603, S607 - fixed git argv


def load_generator():
    path = Path(__file__).with_name("report-generate.py")
    spec = importlib.util.spec_from_file_location("report_generate", path)
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


def derived_starts(phases):
    known, previous = PHASE_STARTS[-1]
    starts = []
    for number, members in sorted(phases.items()):
        if number <= known:
            continue
        created = [
            i["created_at"]
            for i in members
            if "pull_request" not in i and i["created_at"] > previous
        ]
        if created:
            previous = min(created)
            starts.append((number, previous))
    return starts


def relabel(rows, starts):
    out = []
    for row in rows:
        merged = row.get("merged_at")
        if isinstance(merged, str):
            phase = row.get("phase") or phase_of(merged)
            for number, start in starts:
                if merged >= start:
                    phase = number
            row = {**row, "phase": phase}
        out.append(row)
    return out


def open_pr(root, repo, number, issue, phases, rows, closes, gh):
    rows = relabel(rows, derived_starts(phases))
    if not any(row.get("phase") == number for row in rows):
        raise ValueError(f"no metrics row for phase {number}")
    branch = f"claude/issue-{issue}"
    title = f"Phase {number} close-out: report and README (#{issue})"
    with tempfile.TemporaryDirectory() as scratch:
        tree = Path(scratch) / "tree"
        git(root, "worktree", "add", "-q", "-b", branch, str(tree), "HEAD")
        try:
            load_generator().generate(tree, "".join(json.dumps(r) + "\n" for r in rows))
            git(tree, "add", "-A")
            git(tree, *IDENTITY, "commit", "-q", "-m", title)
            git(tree, "push", "-q", "origin", branch)
        finally:
            git(root, "worktree", "remove", "--force", str(tree))
    keyword = "Closes" if closes else "Refs"
    body = (
        f"Report files and the generated README section for phase {number}, written by "
        f"`scripts/ci/phase-close.py` without an agent.\n\n{keyword} #{issue}\n"
    )
    args = ["pr", "create", "--repo", repo, "--draft", "--head", branch, "--title", title]
    try:
        return gh(*args, "--label", "phase-close", "--body", body).strip()
    except subprocess.CalledProcessError:
        git(root, "push", "-q", "origin", "--delete", branch)
        raise
