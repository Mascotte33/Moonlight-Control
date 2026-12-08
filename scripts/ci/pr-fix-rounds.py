import re
from datetime import datetime

from verdict import TRUSTED, verdict_lines

ANSWERABLE = {"review": ("APPROVE", "CHANGES-REQUESTED"), "test": ("PASS", "FAIL")}
CARRIED_FAIL = re.compile(r"^FUNCTIONAL-TEST:[ \t]*FAIL\W*\(carried over from ", re.MULTILINE)
TESTED_SHA = re.compile(r"(?<![\w-])tested-sha: ([0-9A-Za-z]+)")


def instant(text):
    try:
        at = datetime.fromisoformat(text)
    except (TypeError, ValueError):
        return None
    return at if at.tzinfo else None


def trusted(comments):
    return [c for c in comments if (c.get("user") or {}).get("login") in TRUSTED]


def verdict_times(comments):
    return [
        at
        for c in trusted(comments)
        if (at := instant(c.get("created_at")))
        and any(
            value in values
            for kind, values in ANSWERABLE.items()
            for value in verdict_lines(kind, c.get("body"))
        )
    ]


def written_at(commit):
    try:
        if len(commit["parents"]) > 1:
            return None
        author = commit["commit"]["author"]
        login = (commit.get("author") or {}).get("login") or author.get("name") or ""
        return None if login.endswith("[bot]") else instant(author["date"])
    except (AttributeError, KeyError, TypeError):
        return None


def fix_rounds(commits, comments):
    verdicts = verdict_times(comments)
    answered = {sum(v < at for v in verdicts) for at in map(written_at, commits) if at}
    return len(answered - {0})


def functional_fails(comments):
    heads = set()
    for index, c in enumerate(trusted(comments)):
        body = c.get("body") or ""
        if "FAIL" in verdict_lines("test", body) and not CARRIED_FAIL.search(body):
            sha = TESTED_SHA.search(body)
            heads.add(sha.group(1) if sha else index)
    return len(heads)
