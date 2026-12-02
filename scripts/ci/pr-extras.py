import json
import re
from datetime import datetime

from verdict import verdict_lines

ISSUE_IN_BRANCH = re.compile(r"issue-(\d+)")
ISSUE_IN_BODY = re.compile(r"\b(?:close[sd]?|fix(?:e[sd])?|resolve[sd]?)\s+#(\d+)", re.I)
CRITERIA_HEADING = re.compile(r"^#+\s*acceptance criteria\s*$", re.I)
HEADING = re.compile(r"^#+\s")
LIST_ITEM = re.compile(r"^\s*(?:\d+\.|[-*])\s+\S")
TIME_FORMAT = "%Y-%m-%dT%H:%M:%SZ"
TOKEN_FIELDS = ("input_tokens", "output_tokens", "cache_read_tokens", "cache_write_tokens")


def issue_number(info):
    found = ISSUE_IN_BRANCH.search(
        (info.get("head") or {}).get("ref") or ""
    ) or ISSUE_IN_BODY.search(info.get("body") or "")
    return int(found.group(1)) if found else None


def seconds(start, end):
    if not start or not end:
        return None
    try:
        delta = datetime.strptime(end, TIME_FORMAT) - datetime.strptime(start, TIME_FORMAT)
    except ValueError:
        return None
    return max(0, int(delta.total_seconds()))


def count_criteria(body):
    lines, inside = [], False
    for line in (body or "").splitlines():
        if CRITERIA_HEADING.match(line.strip()):
            inside = True
        elif HEADING.match(line):
            inside = False
        elif inside and line.strip():
            lines.append(line)
    items = [x for x in lines if LIST_ITEM.match(x)]
    return len(items) or len(lines)


def escalation(info, fix_rounds):
    stuck = any(lb["name"] == "needs-human" for lb in info["labels"])
    rung = 3 if stuck else min(2, fix_rounds)
    return {"rung": rung, "outcome": "needs-human" if stuck else "merged"}


def timing(info, issue, ci_runs, comments):
    ends = [r.get("updated_at") or r.get("created_at") for r in ci_runs]
    ci_end = max((e for e in ends if e), default=None)
    verdicts = [
        c["created_at"]
        for c in comments
        if c.get("created_at")
        and (
            verdict_lines("review", c.get("body") or "")
            or verdict_lines("test", c.get("body") or "")
        )
    ]
    return {
        "issue_to_merge_s": seconds(issue and issue.get("created_at"), info["merged_at"]),
        "queue_s": seconds(issue and issue.get("created_at"), info.get("created_at")),
        "ci_wait_s": sum(
            seconds(r.get("created_at"), r.get("updated_at") or r.get("created_at")) or 0
            for r in ci_runs
        ),
        "verdict_wait_s": seconds(ci_end, max(verdicts, default=None)),
    }


def size(info, issue):
    return {
        "files_changed": info.get("changed_files"),
        "lines_changed": (info.get("additions") or 0) + (info.get("deletions") or 0),
        "acceptance_criteria": count_criteria(issue and issue.get("body")),
    }


def read_token_rows(text):
    rows = []
    for line in text.splitlines():
        try:
            rows.append(json.loads(line))
        except ValueError:
            continue
    return [r for r in rows if isinstance(r, dict)]


def agent_costs(token_rows, pr, issue):
    agents = {}
    for row in token_rows:
        if row.get("pr") != pr and not (issue is not None and row.get("issue") == issue):
            continue
        agent = agents.setdefault(
            row["role"],
            {
                "runs": 0,
                "cost_usd": 0.0,
                "models": [],
                "efforts": [],
                **dict.fromkeys(TOKEN_FIELDS, 0),
            },
        )
        agent["runs"] += 1
        agent["cost_usd"] = round(agent["cost_usd"] + (row.get("cost_usd") or 0), 4)
        for field in TOKEN_FIELDS:
            agent[field] += row.get(field) or 0
        for key, value in (("models", row.get("model")), ("efforts", row.get("effort"))):
            if value and value not in agent[key]:
                agent[key].append(value)
    return agents
