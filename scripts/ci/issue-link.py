import re

ISSUE_IN_BRANCH = re.compile(r"issue-(\d+)")
ISSUE_IN_BODY = re.compile(r"\b(?:close[sd]?|fix(?:e[sd])?|resolve[sd]?)\s+#(\d+)", re.I)


def issue_number(info):
    ref = (info.get("head") or {}).get("ref") or ""
    found = ISSUE_IN_BRANCH.search(ref) or ISSUE_IN_BODY.search(info.get("body") or "")
    return int(found.group(1)) if found else None
