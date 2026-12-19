import datetime
import json
import re
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
from model_price import cost_usd  # noqa: E402 - sibling script, not a package

EFFORT_PATTERN = re.compile(r"--effort (\w+)")
LAUNCH_SCRIPTS = {"builder": "start-builder.ps1", "operator": "start-builder.ps1"}
OPERATOR_TITLE = "[mlc:operator]"
LEAD_EFFORT = "medium"
QUIET_SECONDS = 3600
ISSUE_PATTERN = re.compile(r"[Ii]ssue (Moonlight)?#(\d+)")
OTHER_REPO = "Mascotte33/Moonlight"


def utc_stamp(moment):
    return moment.astimezone(datetime.UTC).strftime("%Y-%m-%dT%H:%M:%SZ")


def ended_at(session):
    try:
        return utc_stamp(datetime.datetime.fromisoformat(session["ended"]))
    except (TypeError, ValueError):
        return utc_stamp(datetime.datetime.fromtimestamp(session["mtime"], datetime.UTC))


def is_finished(session, now):
    return now - session["mtime"] >= QUIET_SECONDS


def session_role(role, session):
    titles = (session.get("title") or "", session.get("prompt") or "")
    return "operator" if any(t.startswith(OPERATOR_TITLE) for t in titles) else role


def launch_effort(role):
    if role == "lead":
        return LEAD_EFFORT
    try:
        text = (Path(__file__).resolve().parent / LAUNCH_SCRIPTS[role]).read_text(encoding="utf-8")
    except (KeyError, OSError):
        return None
    found = EFFORT_PATTERN.search(text)
    return found.group(1) if found else None


def session_effort(role, session):
    found = EFFORT_PATTERN.search(session.get("prompt") or "")
    return found.group(1) if found else launch_effort(role)


def transcript_row(role, session):
    issue = None if role == "lead" else ISSUE_PATTERN.search(session["prompt"])
    stamp = ended_at(session)
    row = {
        "run_id": session["session_id"],
        "date": stamp[:10],
        "timestamp": stamp,
        "role": role,
        "issue": int(issue.group(2)) if issue else None,
        "pr": None,
        "model": session["model"],
        "effort": session_effort(role, session),
        "turns": session["turns"],
        "tokens": session["tokens"],
        "cache_read_tokens": session["cache_read_tokens"],
        "input_tokens": session["split"]["input"],
        "output_tokens": session["split"]["output"],
        "cache_write_tokens": session["split"]["cache_write"],
        "cost_usd": cost_usd(session["model"], session["split"]),
    }
    if issue and issue.group(1):
        row["repo"] = OTHER_REPO
    return row


def ci_row(role, run, facts):
    stamp = utc_stamp(datetime.datetime.fromisoformat(run["createdAt"]))
    return {
        "run_id": f"ci-{run['databaseId']}",
        "date": stamp[:10],
        "timestamp": stamp,
        "role": role,
        "issue": None,
        "pr": facts["pr"],
        "model": facts["model"],
        "effort": facts["effort"],
        "turns": facts["turns"],
        "tokens": None,
        "cache_read_tokens": None,
        "input_tokens": None,
        "output_tokens": None,
        "cache_write_tokens": None,
        "cost_usd": facts.get("cost_usd"),
    }


def known_run_ids(text):
    ids = set()
    for line in text.splitlines():
        try:
            ids.add(json.loads(line)["run_id"])
        except (ValueError, KeyError, TypeError):
            continue
    return ids


def new_lines(existing_text, rows):
    known = known_run_ids(existing_text)
    lines = []
    for row in rows:
        if row["run_id"] in known:
            continue
        known.add(row["run_id"])
        lines.append(json.dumps(row, sort_keys=True))
    return lines
