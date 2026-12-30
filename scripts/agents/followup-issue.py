import json
import re
import subprocess
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT / "scripts" / "ci"))

from verdict import TRUSTED, read_comments, verdict_lines  # noqa: E402

REMARK = r"(?:(\([^()]*\))[*:.,;!\s]*)?"
HEADER = re.compile(rf"^\s*(?:#+\s*)?\**NON-BLOCKING\b\**:?\**\s*{REMARK}$", re.I)
NONE = re.compile(r"\W*none\W*", re.I)
INLINE = re.compile(
    r"^\s*(?:(?:\d+\.|[-*])\s+)?\**NON-BLOCKING\b\**\s*(?:[:\u2014\u2013-]\s*)?\**\s*(?!\**none\b)(\S.*)$",
    re.I,
)
SAFETY_PATH = re.compile(r"firmware|input|auth|network|contract|ansible|socket|estop", re.I)
CARRIED = re.compile(r"^REVIEW:.*\(carried over from ([0-9a-f]{40})\b", re.M)
ITEM = re.compile(r"^\s*(?:\d+\.|[-*])\s+(\S.*)$")
OTHER_SECTION = re.compile(r"^\s*(?:#+\s|\**BLOCKING\b)", re.I)
REPO = "repos/{owner}/{repo}"
NAMED = re.compile(
    r"(?<![\w./-])[\w./-]+\."
    r"(?:py|ps1|sh|md|ya?ml|json|jsonl|toml|j2|js|ts|html|css|ino|cpp|c|h|service|timer|cmd|bat|vbs"
    r"|txt|cfg|ini|rules|lock)(?![\w/-])"
)
UNTESTED = (".md", ".txt", ".lock")
MAX_FILES = 8


def section_header(line):
    header = HEADER.match(line)
    remark = header and header[1]
    if remark and (NONE.fullmatch(remark) or "`" in remark or NAMED.search(remark)):
        return None
    return header


def non_blocking_items(body):
    items = []
    inside = False
    remark_only = False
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
        if remark_only and (NONE.fullmatch(line) or (inside and ITEM.match(line))):
            items.pop()
            remark_only = False
        header = section_header(line)
        inline = None if header else INLINE.match(line)
        if inline:
            items.append(inline.group(1).strip())
            remark_only = False
        elif header:
            inside = True
            remark_only = bool(header[1])
            if remark_only:
                items.append(header[1])
        elif OTHER_SECTION.match(line) or verdict_lines("review", line.lstrip()):
            inside = False
        elif inside and ITEM.match(line):
            items.append(ITEM.match(line).group(1).strip())
        remark_only = remark_only and inside
    return [i for i in items if not NONE.fullmatch(i)]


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


def named_paths(items):
    paths = []
    for item in items:
        text = re.sub(r"\w+://\S+", " ", item).replace("\\", "/")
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
    boxes = "\n".join(f"- [ ] Fixed: {i}" for i in items)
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
    items = non_blocking_items(body) if body else []
    if not items:
        return
    marker = f"followup-of: PR #{pr} head {head}"
    bodies = existing_bodies()
    if any(marker in b for b in bodies):
        return
    earlier = re.compile(rf"followup-(?:part-)?of: PR #{pr} head ")
    filed = {line.strip() for b in bodies if earlier.search(b) for line in b.splitlines()}
    items = [i for i in items if f"- {i}" not in filed]
    if not items:
        return
    intro = f"Non-blocking review findings from PR #{pr} at {head[:7]}, left without a fix round."
    title = f"Follow-up: non-blocking findings from PR #{pr}"
    pr_is_safety = source_labelled_safety(pr)
    groups = split(items)
    for number, group in enumerate(groups, 1):
        tag = marker if number == len(groups) else marker.replace("-of:", "-part-of:")
        labels = ["agent-ready"]
        if pr_is_safety or any(SAFETY_PATH.search(i) for i in group):
            labels.append("safety-critical")
        create_issue(title, issue_body(intro, group, tag), labels)


if __name__ == "__main__":
    main(sys.argv[1], sys.argv[2])
