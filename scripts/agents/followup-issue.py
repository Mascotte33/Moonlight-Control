import json
import re
import subprocess
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
sys.path[:0] = [str(ROOT / "scripts" / "ci"), str(ROOT / "scripts" / "agents")]

from followup_body import extended_body, filed_lines, intro_for, issue_body  # noqa: E402
from followup_findings import non_blocking_items, original_review, review_body  # noqa: E402, F401
from followup_scope import split  # noqa: E402
from followup_targets import (  # noqa: E402
    is_followup,
    is_waiting,
    label_names,
    linked_issues,
    text_of,
    waiting_issues,
)
from verdict import read_comments  # noqa: E402

SAFETY_PATH = re.compile(r"firmware|input|auth|network|contract|ansible|socket|estop", re.I)
REPO = "repos/{owner}/{repo}"
GH_ERRORS = (subprocess.SubprocessError, OSError, ValueError)


def gh(*argv):
    done = subprocess.run(  # noqa: S603 - fixed gh argv, no shell
        ["gh", *argv],  # noqa: S607
        stdout=subprocess.PIPE,
        encoding="utf-8",
        check=True,
        timeout=120,
    )
    return done.stdout


def read_object(path):
    value = json.loads(gh("api", path) or "null")
    return value if isinstance(value, dict) else {}


def source_labelled_safety(pr):
    return "safety-critical" in label_names(
        json.loads(gh("api", f"{REPO}/issues/{pr}/labels") or "[]")
    )


def create_issue(title, body, labels):
    fields = [f"title={title}", f"body={body}", *(f"labels[]={name}" for name in labels)]
    gh("api", f"{REPO}/issues", *(arg for field in fields for arg in ("-f", field)))


def assign(items, targets, intro, marker):
    groups = {}
    left = []
    for item in items:
        for target in targets:
            group = [*groups.get(target["number"], []), item]
            if extended_body(text_of(target), intro, group, marker):
                groups[target["number"]] = group
                break
        else:
            left.append(item)
    return list(groups.items()), left


def file_group(pr, number, group, safety, intro, tag):
    if number is not None:
        row = read_object(f"{REPO}/issues/{number}")
        if not row:
            raise ValueError(f"issue #{number} cannot be read")
        body = is_waiting(row, safety) and extended_body(text_of(row), intro, group, tag)
        if body:
            gh("api", f"{REPO}/issues/{number}", "-X", "PATCH", "-f", f"body={body}")
            return
    labels = ["agent-ready", *(["safety-critical"] if safety else [])]
    title = f"Follow-up: non-blocking findings from PR #{pr}"
    create_issue(title, issue_body(intro, group, tag), labels)


def main(pr, head):
    comments = read_comments(gh("api", "--paginate", f"{REPO}/issues/{pr}/comments"))
    review = original_review(comments, head)
    items = list(dict.fromkeys(non_blocking_items(review))) if review else []
    if not items:
        return
    marker = f"followup-of: PR #{pr} head {head}"
    listing = read_comments(gh("api", "--paginate", f"{REPO}/issues?state=all&per_page=100"))
    rows = [r for r in listing if isinstance(r, dict)]
    issues = [r for r in rows if "pull_request" not in r]
    if any(marker in text_of(r) for r in issues):
        return
    filed = set().union(*(filed_lines(text_of(r), pr) for r in issues))
    items = [i for i in items if f"- {i}" not in filed]
    if not items:
        return
    known = {r.get("number") for r in issues if is_followup(r)}
    own = linked_issues(read_object(f"{REPO}/pulls/{pr}")) if known else set()
    pr_is_safety = source_labelled_safety(pr)
    safe = {i for i in items if pr_is_safety or SAFETY_PATH.search(i)}
    if known & own:
        items = [i for i in items if i in safe]
    pulls = [r for r in rows if "pull_request" in r and r.get("state") == "open"]
    started = own.union(*(linked_issues(p) for p in pulls))
    intro = intro_for(pr, head)
    groups = []
    left = set()
    for safety in (False, True):
        found = [i for i in items if (i in safe) == safety]
        targets = waiting_issues(issues, started, safety)
        extended, rest = assign(found, targets, intro, marker)
        groups += [(safety, number, group) for number, group in extended]
        left.update(rest)
    fresh = split([i for i in items if i in left])
    groups += [(not safe.isdisjoint(group), None, group) for group in fresh]
    failed = None
    for place, (safety, number, group) in enumerate(groups, 1):
        whole = place == len(groups) and failed is None
        tag = marker if whole else marker.replace("-of:", "-part-of:")
        try:
            file_group(pr, number, group, safety, intro, tag)
        except GH_ERRORS as error:
            print(f"followup-issue: {len(group)} finding(s) not filed: {error}", file=sys.stderr)
            failed = error
    if failed:
        raise failed


if __name__ == "__main__":
    main(sys.argv[1], sys.argv[2])
