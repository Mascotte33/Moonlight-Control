import datetime
import json
import re

ROLE_EFFORT = {"lead": "medium", "builder": "high"}
QUIET_SECONDS = 3600
ISSUE_PATTERN = re.compile(r"[Ii]ssue #(\d+)")


def day_of(session):
    if session["ended"]:
        return session["ended"][:10]
    return datetime.datetime.fromtimestamp(session["mtime"], datetime.UTC).date().isoformat()


def is_finished(session, now):
    return now - session["mtime"] >= QUIET_SECONDS


def transcript_row(role, session):
    issue = ISSUE_PATTERN.search(session["prompt"])
    return {
        "run_id": session["session_id"],
        "date": day_of(session),
        "role": role,
        "issue": int(issue.group(1)) if issue else None,
        "pr": None,
        "model": session["model"],
        "effort": ROLE_EFFORT[role],
        "turns": session["turns"],
        "tokens": session["tokens"],
        "cache_read_tokens": session["cache_read_tokens"],
    }


def ci_row(role, run, facts):
    return {
        "run_id": f"ci-{run['databaseId']}",
        "date": run["createdAt"][:10],
        "role": role,
        "issue": None,
        "pr": facts["pr"],
        "model": facts["model"],
        "effort": facts["effort"],
        "turns": facts["turns"],
        "tokens": None,
        "cache_read_tokens": None,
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
