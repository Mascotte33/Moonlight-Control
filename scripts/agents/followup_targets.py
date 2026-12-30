import importlib.util
from pathlib import Path

from followup_body import MARKER

SPEC = importlib.util.spec_from_file_location(
    "issue_link", Path(__file__).resolve().parents[1] / "ci" / "issue-link.py"
)
issue_link = importlib.util.module_from_spec(SPEC)
SPEC.loader.exec_module(issue_link)
HELD = {"in-progress", "blocked", "needs-human", "split", "machine"}


def text_of(row):
    body = row.get("body")
    return body if isinstance(body, str) else ""


def label_names(labels):
    rows = labels if isinstance(labels, list) else []
    return {x["name"] for x in rows if isinstance(x, dict) and isinstance(x.get("name"), str)}


def is_followup(row):
    return bool(MARKER.search(text_of(row)))


def linked_issues(pull):
    head = pull.get("head")
    ref = head.get("ref") if isinstance(head, dict) else None
    branch = issue_link.ISSUE_IN_BRANCH.search(ref if isinstance(ref, str) else "")
    numbers = {int(n) for n in issue_link.ISSUE_IN_BODY.findall(text_of(pull))}
    return numbers | ({int(branch[1])} if branch else set())


def is_waiting(row, safety):
    labels = label_names(row.get("labels"))
    return (
        isinstance(row.get("number"), int)
        and row.get("state") == "open"
        and is_followup(row)
        and "agent-ready" in labels
        and not labels & HELD
        and ("safety-critical" in labels) == safety
    )


def waiting_issues(issues, started, safety):
    rows = [r for r in issues if is_waiting(r, safety) and r["number"] not in started]
    return sorted(rows, key=lambda r: r["number"])
