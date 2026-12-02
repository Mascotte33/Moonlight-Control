import re

CRITERIA_HEADING = re.compile(r"^#+\s*acceptance criteria\s*$", re.I)
HEADING = re.compile(r"^#+\s")
LIST_ITEM = re.compile(r"^\s*(?:\d+\.|[-*])\s+\S")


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


def size(info, issue):
    return {
        "files_changed": info.get("changed_files"),
        "lines_changed": (info.get("additions") or 0) + (info.get("deletions") or 0),
        "acceptance_criteria": count_criteria(issue and issue.get("body")),
    }
