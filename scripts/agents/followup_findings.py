import re
import sys
from pathlib import Path
from textwrap import dedent, indent

ROOT = Path(__file__).resolve().parents[2]
sys.path[:0] = [str(ROOT / "scripts" / "ci"), str(ROOT / "scripts" / "agents")]

from followup_fix_report import only_reports_a_fix  # noqa: E402
from verdict import TRUSTED, verdict_lines  # noqa: E402

NAMED = re.compile(
    r"(?<![\w./-])[\w./-]+\."
    r"(?:py|ps1|sh|md|ya?ml|json|jsonl|toml|j2|js|ts|html|css|ino|cpp|c|h|service|timer|cmd|bat|vbs"
    r"|txt|cfg|ini|rules|lock)(?![\w/-])"
)
REMARK = r"(?:(\([^()]*\))[*:.,;!\s]*)?"
HEADER = re.compile(rf"^\s*(?:#+\s*)?\**NON-BLOCKING\b\**:?\**\s*{REMARK}$", re.I)
INLINE = re.compile(
    r"^\s*(?:(?:\d+\.|[-*])\s+)?\**NON-BLOCKING\b\**\s*(?:[:\u2014\u2013-]\s*)?\**\s*(\S.*)$",
    re.I,
)
NONE_ONLY = re.compile(r"\W*none\W*", re.I)
NO_FINDINGS = re.compile(r"\W*no (?:(?:new|open|other|non-blocking) )?findings?\W*", re.I)
NONE = re.compile(
    r"\W*none\b(?:\W*(?:(?:(?:in|at) )?this (?:round|time|review)|new|found|left|remaining|open"
    r"|worth a fix))?(?:\W*$|\s*[.;,:]\W*(?P<rest>\w.*)$)",
    re.I,
)
ALL_FIXED = re.compile(
    r"(?:both|all|the)(?: (?:earlier|previous|two|three))* findings?"
    r"(?: from the (?:previous|last) (?:review|round))?"
    r" (?:is|are|were) (?:now )?(?:fixed|resolved)\W*",
    re.I,
)
CARRIED = re.compile(r"^REVIEW:.*\(carried over from ([0-9a-f]{40})\b", re.M)
ITEM = re.compile(r"^\s*(?:\d+\.|[-*])\s+(\S.*)$")
OTHER_SECTION = re.compile(r"^\s*(?:#+\s|\**BLOCKING\b|\*\*Blocking:?\*\*)")
CLOSING_HEADING = re.compile(
    r"\**(?:Checked(?:, no findings?)?|(?:Other )?checks|What I (?:ran|checked)|Scope"
    r"|Safety(?: and security)?|Security|Correctness|Tests|Feature map|Hard rules"
    r"|(?:Docs and )?code rules)(?:: pass)?[.:]?\**:?",
    re.I,
)


def is_none(text):
    if NO_FINDINGS.fullmatch(text):
        return True
    found = NONE.match(text)
    if not found:
        return False
    rest = found["rest"]
    return not rest or bool(ALL_FIXED.fullmatch(rest))


def is_indented(line):
    return line.startswith("\t") or line[:2].isspace()


def section_header(line):
    header = HEADER.match(line)
    remark = header and header[1]
    if remark and (NONE_ONLY.fullmatch(remark) or "`" in remark or NAMED.search(remark)):
        return None
    return header


def ends_findings(line):
    return bool(
        OTHER_SECTION.match(line)
        or verdict_lines("review", line.lstrip())
        or line.startswith("<!--")
    )


def list_kind(line):
    if not ITEM.match(line):
        return None
    return "numbered" if line.lstrip()[0].isdigit() else "bullet"


def opens_a_paragraph(line):
    return not is_indented(line) and not list_kind(line)


def belongs_to(lines, line, blank):
    if is_indented(line):
        return True
    report = only_reports_a_fix(finding_text(lines[0]))
    if list_kind(line):
        below_text = report and any(opens_a_paragraph(lower) for lower in lines[1:])
        return below_text or list_kind(line) != list_kind(lines[0])
    return not blank or (report and not CLOSING_HEADING.fullmatch(line.strip()))


def continues_finding(line):
    return is_indented(line) and not (
        "NON-BLOCKING" in line and (section_header(line) or INLINE.match(line))
    )


def finding_text(line):
    header = section_header(line)
    if header:
        return header[1]
    return (INLINE.match(line) or ITEM.match(line))[1].strip()


def read_blocks(body):
    blocks = []
    current = None
    inside = remark_only = blank = False
    for line in body.splitlines():
        if not line.strip():
            blank = True
            continue
        after_blank, blank = blank, False
        listed = bool(ITEM.match(line))
        if current and (continues_finding(line) or (inside and is_indented(line))):
            current.append(line)
            continue
        if inside and is_indented(line) and not listed:
            continue
        if after_blank and not listed:
            inside = False
        if remark_only and (is_none(line) or (inside and listed)):
            blocks.pop()
            current = None
            remark_only = False
        header = section_header(line)
        if header or INLINE.match(line) or (inside and listed):
            inside = inside or bool(header)
            remark_only = bool(header and header[1])
            current = None
            if remark_only or not header:
                current = [line]
                blocks.append(current)
        elif ends_findings(line):
            inside = False
            current = None
        elif current and belongs_to(current, line, after_blank):
            current.append(line)
        else:
            current = None
        remark_only = remark_only and inside
    return blocks


def whole_findings(body):
    findings = []
    for first, *below in read_blocks(body):
        text = finding_text(first)
        indented = any(is_indented(line) for line in below)
        if (is_none(text) and not indented) or (only_reports_a_fix(text) and not below):
            continue
        lower = indent(dedent("\n".join(line.rstrip() for line in below)), "  ")
        findings.append(f"{text}\n{lower}" if below else text)
    return findings


def first_line(finding):
    return finding.split("\n", 1)[0]


def non_blocking_items(body):
    return [first_line(finding) for finding in whole_findings(body)]


def filed_findings(issue_body):
    findings = []
    for line in issue_body.splitlines():
        if line.startswith("- "):
            findings.append([line[2:].strip()])
        elif findings and line[:1].isspace() and line.strip():
            findings[-1].append(line.strip())
        elif line.strip():
            findings.append([line.strip()])
    return findings


def already_filed(finding, filed):
    lines = [line.strip() for line in finding.split("\n")]
    return lines in filed or lines[:1] in filed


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
