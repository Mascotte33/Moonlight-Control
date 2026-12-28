import json
import re
import subprocess
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "ci"))

from verdict import TRUSTED, read_comments, verdict_lines  # noqa: E402

HEADER = re.compile(r"^\s*(?:#+\s*)?\**NON-BLOCKING\b\**:?\**\s*$", re.I)
INLINE = re.compile(
    r"^\s*(?:(?:\d+\.|[-*])\s+)?\**NON-BLOCKING\b\**\s*(?:[:\u2014\u2013-]\s*)?\**\s*(?!\**none\b)(\S.*)$",
    re.I,
)
SAFETY_PATH = re.compile(r"firmware|input|auth|network|contract|ansible|socket|estop", re.I)
CARRIED = re.compile(r"^REVIEW:.*\(carried over from ([0-9a-f]{40})\b", re.M)
ITEM = re.compile(r"^\s*(?:\d+\.|[-*])\s+(\S.*)$")
OTHER_SECTION = re.compile(r"^\s*(?:#+\s|\**BLOCKING\b)", re.I)


def non_blocking_items(body):
    items = []
    inside = False
    blank = False
    for line in body.splitlines():
        if not line.strip():
            blank = True
            continue
        if inside and line[:2].isspace():
            blank = False
            continue
        if inside and blank and not ITEM.match(line):
            inside = False
        blank = False
        inline = None if HEADER.match(line) else INLINE.match(line)
        if inline:
            items.append(inline.group(1).strip())
        elif HEADER.match(line):
            inside = True
        elif OTHER_SECTION.match(line) or verdict_lines("review", line.lstrip()):
            inside = False
        elif inside and ITEM.match(line):
            items.append(ITEM.match(line).group(1).strip())
    return [i for i in items if not re.fullmatch(r"\W*none\W*", i, re.I)]


def review_body(comments, head):
    mark = f"reviewed-sha: {head}"
    found = None
    rows = [c for c in comments if isinstance(c, dict)]
    for c in sorted(rows, key=lambda c: c.get("created_at") or ""):
        user = c.get("user") or {}
        user = user if isinstance(user, dict) else {}
        body = c.get("body") or ""
        if user.get("login") in TRUSTED and mark in body and verdict_lines("review", body):
            found = body
    return found


def original_review(comments, head):
    seen = set()
    body = review_body(comments, head)
    while body and (carried := CARRIED.search(body)) and carried[1] not in seen:
        seen.add(carried[1])
        body = review_body(comments, carried[1])
    return body


def gh(*argv):
    done = subprocess.run(  # noqa: S603 - fixed gh argv, no shell
        ["gh", *argv],  # noqa: S607
        stdout=subprocess.PIPE,
        encoding="utf-8",
        check=True,
    )
    return done.stdout


def safety_critical(pr, items):
    if any(SAFETY_PATH.search(i) for i in items):
        return True
    data = json.loads(gh("pr", "view", str(pr), "--json", "labels") or "{}")
    labels = data.get("labels", []) if isinstance(data, dict) else []
    return any(isinstance(x, dict) and x.get("name") == "safety-critical" for x in labels)


def main(pr, head):
    comments = read_comments(
        gh("api", "--paginate", f"repos/{{owner}}/{{repo}}/issues/{pr}/comments")
    )
    body = original_review(comments, head)
    items = non_blocking_items(body) if body else []
    if not items:
        return
    marker = f"followup-of: PR #{pr} head {head}"
    issues = json.loads(gh("issue", "list", "--state", "all", "--limit", "5000", "--json", "body"))
    if any(marker in (i.get("body") or "") for i in issues):
        return
    text = "\n".join(f"- {i}" for i in items)
    intro = f"Non-blocking review findings from PR #{pr} at {head[:7]}, left without a fix round."
    body_text = f"{intro}\n\n{text}\n\n<!-- {marker} -->"
    labels = ["agent-ready"]
    if safety_critical(pr, items):
        labels.append("safety-critical")
    gh(
        "issue",
        "create",
        "--title",
        f"Follow-up: non-blocking findings from PR #{pr}",
        "--label",
        ",".join(labels),
        "--body",
        body_text,
    )


if __name__ == "__main__":
    main(sys.argv[1], sys.argv[2])
