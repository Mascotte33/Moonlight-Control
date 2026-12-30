import re

from followup_scope import MAX_FINDINGS, files_for, files_with

CRITERIA = re.compile(r"^## Acceptance criteria\b.*$", re.M)
FILES = re.compile(r"^## Files\b.*$", re.M)
SOURCE = re.compile(r"^Non-blocking review findings from PR #(\d+) at ", re.M)
MARKER = re.compile(r"^<!-- followup-(?:part-)?of: PR #\d+ head [0-9a-f]{40} -->\s*$", re.M)
BOX = re.compile(r"^\s*[-*] \[[ x]\] Fixed: ", re.M | re.I)
MAX_BODY = 20000


def intro_for(pr, head):
    return f"Non-blocking review findings from PR #{pr} at {head[:7]}, left without a fix round."


def issue_body(intro, items, marker):
    findings = "\n".join(f"- {i}" for i in items)
    boxes = "\n".join(f"- [ ] Fixed: {i}" for i in items)
    files = "\n".join(f"- {f}" for f in files_for(items))
    return (
        f"{intro}\n\n{findings}\n\n"
        f"## Acceptance criteria\n{boxes}\n- [ ] A regression test fails without the fix\n\n"
        f"## Files\n{files}\n\n<!-- {marker} -->"
    )


def listed_files(body):
    section = re.split(r"^## ", body[FILES.search(body).end() :], maxsplit=1, flags=re.M)[0]
    rows = re.findall(r"^\s*[-*]\s+(\S.*)$", section, re.M)
    return [r.strip("\t `").replace("\\", "/").removeprefix("./") for r in rows]


def insert_after(body, heading, lines):
    end = heading.search(body).end()
    return body[:end] + "".join(f"\n- {line}" for line in lines) + body[end:]


def extended_body(body, intro, items, marker):
    body = body.replace("\r\n", "\n")
    if not (CRITERIA.search(body) and FILES.search(body)):
        return None
    if len(BOX.findall(body)) + len(items) > MAX_FINDINGS:
        return None
    before = listed_files(body)
    files = before
    for item in items:
        files = files_with(files, item)
        if files is None:
            return None
    body = insert_after(body, FILES, [f for f in files if f not in before])
    body = insert_after(body, CRITERIA, [f"[ ] Fixed: {i}" for i in items])
    start = CRITERIA.search(body).start()
    findings = "\n".join(f"- {i}" for i in items)
    body = f"{body[:start]}{intro}\n\n{findings}\n\n{body[start:].rstrip()}\n<!-- {marker} -->"
    return body if len(body) <= MAX_BODY else None


def filed_lines(body, pr):
    if not re.search(rf"followup-(?:part-)?of: PR #{pr} head ", body):
        return set()
    sources = list(SOURCE.finditer(body))
    if len({s[1] for s in sources}) > 1:
        ends = [s.start() for s in sources[1:]] + [len(body)]
        parts = [body[s.end() : e] for s, e in zip(sources, ends, strict=True) if s[1] == str(pr)]
        body = "\n".join(re.split(r"^## ", part, maxsplit=1, flags=re.M)[0] for part in parts)
    return {line.strip() for line in body.splitlines()}
