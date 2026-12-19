import json
import re
import subprocess
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "ci"))

from verdict import TRUSTED, read_comments, verdict_lines  # noqa: E402

HEADER = re.compile(r"^\s*(?:#+\s*)?\**NON-BLOCKING\b\**:?\**\s*$", re.I)
INLINE = re.compile(
    r"^\s*(?:(?:\d+\.|[-*])\s+)?\**NON-BLOCKING\**:\**\s*(?!\**none\b)(\S.*)$", re.I
)
ITEM = re.compile(r"^\s*(?:\d+\.|[-*])\s+(\S.*)$")
OTHER_SECTION = re.compile(r"^\s*(?:#+\s|\**BLOCKING\b)", re.I)


def non_blocking_items(body):
    items = []
    inside = False
    for line in body.splitlines():
        inline = INLINE.match(line)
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
    for c in sorted(comments, key=lambda c: c.get("created_at") or ""):
        user = c.get("user") or {}
        body = c.get("body") or ""
        if user.get("login") in TRUSTED and mark in body and verdict_lines("review", body):
            found = body
    return found


def gh(*argv):
    done = subprocess.run(  # noqa: S603 - fixed gh argv, no shell
        ["gh", *argv],  # noqa: S607
        capture_output=True,
        encoding="utf-8",
        check=True,
    )
    return done.stdout


def main(pr, head):
    comments = read_comments(
        gh("api", "--paginate", f"repos/{{owner}}/{{repo}}/issues/{pr}/comments")
    )
    body = review_body(comments, head)
    items = non_blocking_items(body) if body else []
    if not items:
        return
    marker = f"followup-of: PR #{pr}"
    found = json.loads(
        gh("issue", "list", "--state", "all", "--search", f'"{marker}" in:body', "--json", "number")
    )
    if found:
        return
    text = "\n".join(f"- {i}" for i in items)
    intro = f"Non-blocking review findings from PR #{pr}, merged without a fix round."
    body_text = f"{intro}\n\n{text}\n\n<!-- {marker} -->"
    gh(
        "issue",
        "create",
        "--title",
        f"Follow-up: non-blocking findings from PR #{pr}",
        "--label",
        "agent-ready",
        "--body",
        body_text,
    )


if __name__ == "__main__":
    main(sys.argv[1], sys.argv[2])
