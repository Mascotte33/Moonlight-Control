import json
import os
import re
import subprocess
import sys
from pathlib import Path

PHASE_STARTS = (
    (1, "2026-11-23"),
    (2, "2026-12-07T14:12:36Z"),
    (3, "2026-12-07T22:57:21Z"),
    (4, "2026-12-10T14:33:54Z"),
    (5, "2026-12-11T11:06:25Z"),
    (6, "2026-12-19T09:15:42Z"),
    (7, "2026-12-28T14:29:23Z"),
)
FIRST_DERIVED_PHASE = 4
MILESTONE = re.compile(r"Phase (\d+)")
STARTS_FILE = "phase-starts.json"
STARTS_ENV = "MLC_PHASE_STARTS"
STARTS_REF = f"origin/agent-data:{STARTS_FILE}"
GIT_TIMEOUT_S = 30


def phase_of(day, later=()):
    found = 0
    for number, start in (*PHASE_STARTS, *later):
        if day >= start:
            found = number
    return found


def milestone_phases(items):
    found = {}
    for item in items:
        match = MILESTONE.fullmatch((item.get("milestone") or {}).get("title") or "")
        if match and int(match[1]) >= FIRST_DERIVED_PHASE:
            found.setdefault(int(match[1]), []).append(item)
    return dict(sorted(found.items()))


def derived_starts(phases):
    known, previous = PHASE_STARTS[-1]
    starts = []
    for number, members in sorted(phases.items()):
        if number <= known:
            continue
        created = [
            i["created_at"]
            for i in members
            if "pull_request" not in i and i.get("created_at", "") > previous
        ]
        if created:
            previous = min(created)
            starts.append((number, previous))
    return starts


def parse_starts(text):
    data = json.loads(text)
    if not isinstance(data, list):
        raise ValueError("not a list")
    for entry in data:
        if not (
            isinstance(entry, list)
            and len(entry) == 2
            and type(entry[0]) is int
            and isinstance(entry[1], str)
        ):
            raise ValueError(f"bad entry {entry!r}")
    return tuple(sorted((n, start) for n, start in data if n > PHASE_STARTS[-1][0]))


def git_output(*args):
    return subprocess.run(  # noqa: S603 fixed git argv, no shell
        ["git", "-C", str(Path(__file__).resolve().parent), *args],  # noqa: S607 git from PATH
        check=True,
        capture_output=True,
        text=True,
        timeout=GIT_TIMEOUT_S,
        env={**os.environ, "GIT_TERMINAL_PROMPT": "0"},
    ).stdout


def committed_starts():
    try:
        git_output("fetch", "-q", "origin", "agent-data")
    except (OSError, subprocess.SubprocessError) as error:
        print(
            f"warning: cannot fetch agent-data, phase starts may be old: {error}",
            file=sys.stderr,
        )
    return git_output("show", STARTS_REF)


def load_starts():
    path = os.environ.get(STARTS_ENV)
    try:
        text = Path(path).read_text(encoding="utf-8") if path else committed_starts()
        return parse_starts(text)
    except (OSError, ValueError, subprocess.SubprocessError) as error:
        print(
            f"warning: cannot read phase starts from {path or STARTS_REF}, "
            f"using PHASE_STARTS: {error}",
            file=sys.stderr,
        )
        return ()
