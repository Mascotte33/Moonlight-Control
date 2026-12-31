import json
import re
import subprocess
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
sys.path[:0] = [str(ROOT / "scripts" / "ci"), str(ROOT / "scripts" / "agents")]

from followup_findings import (  # noqa: E402, F401
    NAMED,
    already_filed,
    filed_findings,
    first_line,
    non_blocking_items,
    original_review,
    review_body,
    whole_findings,
)
from followup_safety import names_safety  # noqa: E402
from verdict import read_comments  # noqa: E402

REPO = "repos/{owner}/{repo}"
UNTESTED = (".md", ".txt", ".lock")
MAX_FILES = 8


def gh(*argv):
    done = subprocess.run(  # noqa: S603 - fixed gh argv, no shell
        ["gh", *argv],  # noqa: S607
        stdout=subprocess.PIPE,
        encoding="utf-8",
        check=True,
    )
    return done.stdout


def named_paths(items):
    paths = []
    for item in items:
        text = re.sub(r"\w+://\S+", " ", first_line(item)).replace("\\", "/")
        for found in NAMED.findall(text):
            path = found.removeprefix("./")
            if ".." not in path and ("/" in path or (ROOT / path).is_file()):
                paths.append(path)
    return list(dict.fromkeys(paths))


def test_path(path):
    if path.startswith("tests/") or path.endswith(UNTESTED):
        return None
    parts = Path(path).parts
    stem = parts[3] if path.startswith("infra/ansible/roles/") else Path(path).stem
    return f"tests/test_{stem.replace('-', '_')}.py"


def files_for(items):
    paths = named_paths(items)
    tests = [t for t in map(test_path, paths) if t]
    listed = list(dict.fromkeys(paths + tests))[:MAX_FILES]
    return listed or ["tests/test_followup_findings.py"]


def fits_one_issue(items):
    paths = named_paths(items)
    code = any(p.startswith(("scripts/", "src/")) for p in paths)
    role = any(p.startswith("infra/ansible/roles/") for p in paths)
    return len(paths) <= MAX_FILES and not (code and role)


def split(items):
    groups = []
    for item in items:
        group = next((g for g in groups if fits_one_issue([*g, item])), None)
        if group is None:
            groups.append([item])
        else:
            group.append(item)
    return groups


def issue_body(intro, items, marker):
    findings = "\n".join(f"- {i}" for i in items)
    boxes = "\n".join(f"- [ ] Fixed: {first_line(i)}" for i in items)
    files = "\n".join(f"- {f}" for f in files_for(items))
    return (
        f"{intro}\n\n{findings}\n\n"
        f"## Acceptance criteria\n{boxes}\n- [ ] A regression test fails without the fix\n\n"
        f"## Files\n{files}\n\n<!-- {marker} -->"
    )


def existing_bodies():
    rows = read_comments(gh("api", "--paginate", f"{REPO}/issues?state=all&per_page=100"))
    return [r.get("body") or "" for r in rows if isinstance(r, dict) and "pull_request" not in r]


def source_labelled_safety(pr):
    labels = json.loads(gh("api", f"{REPO}/issues/{pr}/labels") or "[]")
    return any(isinstance(x, dict) and x.get("name") == "safety-critical" for x in labels)


def create_issue(title, body, labels):
    fields = [f"title={title}", f"body={body}", *(f"labels[]={name}" for name in labels)]
    gh("api", f"{REPO}/issues", *(arg for field in fields for arg in ("-f", field)))


def main(pr, head):
    comments = read_comments(gh("api", "--paginate", f"{REPO}/issues/{pr}/comments"))
    body = original_review(comments, head)
    items = whole_findings(body) if body else []
    if not items:
        return
    marker = f"followup-of: PR #{pr} head {head}"
    bodies = existing_bodies()
    if any(marker in b for b in bodies):
        return
    earlier = re.compile(rf"followup-(?:part-)?of: PR #{pr} head ")
    filed = [f for b in bodies if earlier.search(b) for f in filed_findings(b)]
    items = [i for i in items if not already_filed(i, filed)]
    if not items:
        return
    intro = f"Non-blocking review findings from PR #{pr} at {head[:7]}, left without a fix round."
    title = f"Follow-up: non-blocking findings from PR #{pr}"
    pr_is_safety = source_labelled_safety(pr)
    groups = split(items)
    for number, group in enumerate(groups, 1):
        tag = marker if number == len(groups) else marker.replace("-of:", "-part-of:")
        labels = ["agent-ready"]
        if pr_is_safety or any(names_safety(i) for i in group):
            labels.append("safety-critical")
        create_issue(title, issue_body(intro, group, tag), labels)


if __name__ == "__main__":
    main(sys.argv[1], sys.argv[2])
